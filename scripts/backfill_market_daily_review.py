# -*- coding: utf-8 -*-
"""按交易日区间重算每日复盘快照（market_daily_review）。

默认不重采涨停池（历史日东财接口常不可用），只按库内数据重算。
用法（生产机）::

    cd /opt/stock_quote/current
    /opt/stock_quote/run_prod.sh scripts/backfill_market_daily_review.py \\
        --start 2026-10-11 --end 2026-12-11

阿里云可先加载 shared/.env::

    /opt/stock_quote/run_prod.sh scripts/run_market_daily_review_backfill_aliyun.py
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import List, Optional

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("backfill_market_daily_review")


def _parse_day(text: str) -> str:
    return str(text or "").strip().replace("/", "-")[:10]


def _trading_dates_between(db, start: str, end: str) -> List[str]:
    from sqlalchemy import text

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
    return [str(row[0])[:10] for row in rows if row[0]]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill market_daily_review snapshots")
    parser.add_argument("--start", required=True, help="YYYY-MM-DD inclusive")
    parser.add_argument("--end", required=True, help="YYYY-MM-DD inclusive")
    parser.add_argument(
        "--collect-zt",
        action="store_true",
        help="每个交易日先采东财涨停池（仅近期日可靠）",
    )
    parser.add_argument(
        "--export-md",
        action="store_true",
        help="同时写出 exported_docs Markdown",
    )
    parser.add_argument(
        "--continue-on-error",
        action="store_true",
        default=True,
        help="单日失败继续（默认开启）",
    )
    parser.add_argument(
        "--stop-on-error",
        action="store_true",
        help="单日失败即停止",
    )
    args = parser.parse_args(argv)
    start = _parse_day(args.start)
    end = _parse_day(args.end)
    if start > end:
        logger.error("start > end: %s %s", start, end)
        return 2

    from backend_core.database.db import SessionLocal
    from backend_core.market_review.compute import build_review_snapshot, collect_and_build_review

    db = SessionLocal()
    try:
        dates = _trading_dates_between(db, start, end)
    finally:
        db.close()

    if not dates:
        logger.error("区间内无交易日（historical_quotes 无数据）: %s .. %s", start, end)
        return 3

    logger.info(
        "将重算 %s 个交易日 (%s .. %s); collect_zt=%s export_md=%s",
        len(dates),
        dates[0],
        dates[-1],
        bool(args.collect_zt),
        bool(args.export_md),
    )
    ok = 0
    failed = []
    stop_on_error = bool(args.stop_on_error)
    for i, day in enumerate(dates, 1):
        logger.info("[%s/%s] computing %s …", i, len(dates), day)
        try:
            if args.collect_zt:
                result = collect_and_build_review(
                    day, collect_zt=True, export_md=bool(args.export_md)
                )
            else:
                session = SessionLocal()
                try:
                    snap = build_review_snapshot(
                        session, day, export_md=bool(args.export_md)
                    )
                    result = {
                        "success": True,
                        "trade_date": day,
                        "limit_source": snap.get("limit_source"),
                        "season": snap.get("season"),
                        "hard_gates_rate": (snap.get("hard_gates") or {}).get("rate"),
                    }
                finally:
                    session.close()
            ok += 1
            logger.info(
                "[%s/%s] ok %s limit_source=%s season=%s gates=%s",
                i,
                len(dates),
                day,
                result.get("limit_source"),
                result.get("season"),
                result.get("hard_gates_rate"),
            )
        except Exception:
            logger.exception("[%s/%s] FAIL %s", i, len(dates), day)
            failed.append(day)
            if stop_on_error:
                break

    logger.info("done: ok=%s failed=%s / total=%s", ok, len(failed), len(dates))
    if failed:
        logger.error("failed dates: %s", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
