#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阿里云：补齐板块启动观察依赖的历史资金流，并重算复盘。

步骤（按交易日）:
1) Tushare moneyflow 全市场 → stock_fund_flow_em_daily（个股行不足时）
2) 从 EM 提升到 stock_fund_flow_daily（供成分上卷）
3) 成分上卷 → board_fund_flow_daily（aggregate，仅补缺）
4) 用板块日 K 补 change_percent
5) 区间结束后重算 market_daily_review

示例:
  /opt/stock_quote/run_prod.sh _tmp_aliyun_board_startup_backfill.py \\
      --start 2026-05-01 --end 2026-06-30
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from backend_core.database.db import SessionLocal

logger = logging.getLogger("aliyun_board_startup_backfill")

STOCK_MIN_CODES = 2000
PROMOTE_SOURCE = "from_em"


def _parse_day(raw: str) -> str:
    return str(raw or "").strip().replace("/", "-")[:10]


def _trading_dates(db, start: str, end: str) -> List[str]:
    rows = db.execute(
        text(
            """
            SELECT DISTINCT CAST(date AS TEXT) AS d
            FROM historical_quotes
            WHERE CAST(date AS TEXT) >= :start
              AND CAST(date AS TEXT) <= :end
            ORDER BY d
            """
        ),
        {"start": start, "end": end},
    ).fetchall()
    return [str(r[0])[:10] for r in rows if r[0]]


def _stock_code_count(db, td: str) -> int:
    return int(
        db.execute(
            text(
                """
                SELECT COUNT(DISTINCT code)
                FROM stock_fund_flow_daily
                WHERE trade_date = :td
                """
            ),
            {"td": td},
        ).scalar()
        or 0
    )


def _em_code_count(db, td: str) -> int:
    return int(
        db.execute(
            text(
                """
                SELECT COUNT(DISTINCT code)
                FROM stock_fund_flow_em_daily
                WHERE trade_date::text = :td
                """
            ),
            {"td": td},
        ).scalar()
        or 0
    )


def _board_day_count(db, td: str, kind: str) -> int:
    return int(
        db.execute(
            text(
                """
                SELECT COUNT(*)
                FROM board_fund_flow_daily
                WHERE board_code_source = 'tonghuashun'
                  AND board_kind = :kind
                  AND trade_date = CAST(:td AS date)
                """
            ),
            {"kind": kind, "td": td},
        ).scalar()
        or 0
    )


def collect_tushare_day(td: str) -> Dict[str, Any]:
    from backend_core.data_collectors.tushare.moneyflow import (
        collect_tushare_moneyflow_for_date,
    )

    return collect_tushare_moneyflow_for_date(td)


def promote_em_to_stock_flow(db, td: str) -> int:
    """把 EM 主力净额提升到 stock_fund_flow_daily，供上卷使用。不覆盖 ths。"""
    result = db.execute(
        text(
            """
            INSERT INTO stock_fund_flow_daily AS t (
                code, trade_date, name,
                inflow_amount, outflow_amount, net_amount,
                turnover_amount, change_percent, turnover_rate, current_price,
                source, created_at, updated_at
            )
            SELECT
                e.code,
                :td,
                NULL,
                CASE WHEN e.main_net_inflow IS NULL THEN NULL
                     WHEN e.main_net_inflow >= 0 THEN e.main_net_inflow
                     ELSE 0 END,
                CASE WHEN e.main_net_inflow IS NULL THEN NULL
                     WHEN e.main_net_inflow < 0 THEN -e.main_net_inflow
                     ELSE 0 END,
                e.main_net_inflow,
                NULL,
                e.change_percent,
                NULL,
                e.close_price,
                :src,
                NOW(),
                NOW()
            FROM stock_fund_flow_em_daily e
            WHERE e.trade_date::text = :td
            ON CONFLICT (code, trade_date) DO UPDATE SET
                inflow_amount = COALESCE(EXCLUDED.inflow_amount, t.inflow_amount),
                outflow_amount = COALESCE(EXCLUDED.outflow_amount, t.outflow_amount),
                net_amount = COALESCE(EXCLUDED.net_amount, t.net_amount),
                change_percent = COALESCE(EXCLUDED.change_percent, t.change_percent),
                current_price = COALESCE(EXCLUDED.current_price, t.current_price),
                source = CASE
                    WHEN t.source IN ('ths', 'sina') THEN t.source
                    ELSE EXCLUDED.source
                END,
                updated_at = NOW()
            WHERE t.source IS NULL
               OR t.source NOT IN ('ths', 'sina')
               OR t.net_amount IS NULL
            """
        ),
        {"td": td, "src": PROMOTE_SOURCE},
    )
    return int(result.rowcount or 0)


def fill_board_change_percent(db, td: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for kind, table in (
        ("industry", "industry_board_historical_quotes"),
        ("concept", "concept_board_historical_quotes"),
    ):
        result = db.execute(
            text(
                f"""
                UPDATE board_fund_flow_daily b
                SET change_percent = sub.pct,
                    updated_at = NOW()
                FROM (
                    SELECT
                        h.board_code,
                        CASE
                            WHEN prev.close IS NOT NULL AND prev.close <> 0
                            THEN (h.close - prev.close) / prev.close * 100.0
                            ELSE NULL
                        END AS pct
                    FROM {table} h
                    LEFT JOIN LATERAL (
                        SELECT p.close
                        FROM {table} p
                        WHERE p.board_code = h.board_code
                          AND p.trade_date::date < h.trade_date::date
                        ORDER BY p.trade_date::date DESC
                        LIMIT 1
                    ) prev ON TRUE
                    WHERE h.trade_date::date = CAST(:td AS date)
                ) sub
                WHERE b.board_kind = :kind
                  AND b.board_code_source = 'tonghuashun'
                  AND b.trade_date = CAST(:td AS date)
                  AND b.board_code = sub.board_code
                  AND b.change_percent IS NULL
                  AND sub.pct IS NOT NULL
                """
            ),
            {"td": td, "kind": kind},
        )
        out[kind] = int(result.rowcount or 0)
    return out


def aggregate_day(td: str) -> Dict[str, Any]:
    from backend_core.data_collectors.akshare.board_fund_flow_aggregate_backfill import (
        backfill_board_fund_flow_from_stocks,
    )

    return backfill_board_fund_flow_from_stocks(
        trade_date=td,
        board_kinds=["industry", "concept"],
        force=False,
        force_all=False,
        dry_run=False,
    )


def recompute_reviews(start: str, end: str) -> int:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parent / "scripts" / "backfill_market_daily_review.py"
    if not path.exists():
        path = Path("/opt/stock_quote/current/scripts/backfill_market_daily_review.py")
    spec = importlib.util.spec_from_file_location("backfill_market_daily_review", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return int(mod.main(["--start", start, "--end", end, "--continue-on-error"]))


def process_day(
    td: str,
    *,
    skip_tushare: bool,
    skip_promote: bool,
    skip_aggregate: bool,
    sleep_s: float,
) -> Dict[str, Any]:
    info: Dict[str, Any] = {"trade_date": td}
    db = SessionLocal()
    try:
        stock_n = _stock_code_count(db, td)
        em_n = _em_code_count(db, td)
        ind_n = _board_day_count(db, td, "industry")
        con_n = _board_day_count(db, td, "concept")
        info.update(
            {
                "stock_before": stock_n,
                "em_before": em_n,
                "industry_before": ind_n,
                "concept_before": con_n,
            }
        )

        need_collect = (stock_n < STOCK_MIN_CODES) and (em_n < STOCK_MIN_CODES)
        if need_collect and not skip_tushare:
            logger.info("%s tushare moneyflow ...", td)
            ts_res = collect_tushare_day(td)
            info["tushare"] = {
                "success": bool(ts_res.get("success")),
                "upserted": ts_res.get("upserted"),
                "error": ts_res.get("error"),
            }
            if sleep_s > 0:
                time.sleep(sleep_s)
            # refresh em count
            em_n = _em_code_count(db, td)
            info["em_after_tushare"] = em_n
        elif need_collect and skip_tushare:
            info["tushare"] = {"skipped": True}
        else:
            info["tushare"] = {"skipped": True, "reason": "enough_codes"}

        if not skip_promote:
            promoted = promote_em_to_stock_flow(db, td)
            db.commit()
            info["promoted"] = promoted
            info["stock_after"] = _stock_code_count(db, td)
        else:
            info["promoted"] = 0
    except Exception as e:
        try:
            db.rollback()
        except Exception:
            pass
        info["error"] = f"prep:{e}"
        logger.exception("%s prep failed", td)
        return info
    finally:
        db.close()

    if not skip_aggregate:
        try:
            # 任一侧不足则上卷（默认只补缺）
            if info.get("industry_before", 0) < 50 or info.get("concept_before", 0) < 50:
                agg = aggregate_day(td)
                info["aggregate"] = {
                    "success": bool(agg.get("success")),
                    "stats": agg.get("stats") or agg,
                }
            else:
                info["aggregate"] = {"skipped": True, "reason": "board_rows_present"}
        except Exception as e:
            info["aggregate"] = {"error": str(e)}
            logger.exception("%s aggregate failed", td)

    db2 = SessionLocal()
    try:
        chg = fill_board_change_percent(db2, td)
        db2.commit()
        info["change_percent_filled"] = chg
        info["industry_after"] = _board_day_count(db2, td, "industry")
        info["concept_after"] = _board_day_count(db2, td, "concept")
    except Exception as e:
        try:
            db2.rollback()
        except Exception:
            pass
        info["change_percent_error"] = str(e)
        logger.exception("%s change_percent fill failed", td)
    finally:
        db2.close()

    return info


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Aliyun board startup coverage backfill")
    parser.add_argument("--start", required=True, help="YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="YYYY-MM-DD")
    parser.add_argument("--skip-tushare", action="store_true")
    parser.add_argument("--skip-promote", action="store_true")
    parser.add_argument("--skip-aggregate", action="store_true")
    parser.add_argument("--skip-review", action="store_true")
    parser.add_argument("--sleep", type=float, default=0.4, help="Tushare 间隔秒")
    parser.add_argument("--dry-run", action="store_true", help="只列交易日，不写库")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    start, end = _parse_day(args.start), _parse_day(args.end)
    db = SessionLocal()
    try:
        days = _trading_dates(db, start, end)
    finally:
        db.close()

    logger.info("range %s..%s trading_days=%s", start, end, len(days))
    if args.dry_run:
        print(json.dumps({"start": start, "end": end, "days": days}, ensure_ascii=False, indent=2))
        return 0

    results: List[Dict[str, Any]] = []
    for i, td in enumerate(days, 1):
        logger.info("[%s/%s] %s", i, len(days), td)
        info = process_day(
            td,
            skip_tushare=args.skip_tushare,
            skip_promote=args.skip_promote,
            skip_aggregate=args.skip_aggregate,
            sleep_s=float(args.sleep),
        )
        results.append(info)
        print(json.dumps(info, ensure_ascii=False))

    review_rc = None
    if not args.skip_review:
        logger.info("recompute market_daily_review %s..%s", start, end)
        review_rc = recompute_reviews(start, end)

    summary = {
        "start": start,
        "end": end,
        "days": len(days),
        "review_rc": review_rc,
        "ok_days": sum(1 for r in results if not r.get("error")),
        "fail_days": sum(1 for r in results if r.get("error")),
    }
    print("SUMMARY", json.dumps(summary, ensure_ascii=False))
    return 0 if summary["fail_days"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
