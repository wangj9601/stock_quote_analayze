# -*- coding: utf-8 -*-
"""SMC v2 双云（阿里云 / 百度云）2 年历史数据分段回填与一致性校验脚本。

特性：
1. 按自然月切片分段回填，天然支持 --resume-from YYYY-MM 断点续跑；
2. 内置双云资源预设（aliyun: workers=1, code_batch=200，专为 3.5GB 无 swap 防 OOM；
   baidu/local: workers=4, code_batch=300），也可通过参数显式覆盖；
3. 每月使用独立短连接 + gc.collect()，避免长跑时 PG 空闲断连与内存累积；
4. 回填前自动导出基线汇总快照，回填后自动输出核验报告（含按月总数、事件分布及 688291 标杆核对），
   便于阿里云与百度云双云逐项对账。

用法示例：
  # 阿里云（低内存防 OOM）
  python scripts/backfill_smc_v2_2y.py --cloud aliyun --start-date 2024-12-25 --end-date 2026-12-25

  # 百度云
  python scripts/backfill_smc_v2_2y.py --cloud baidu --start-date 2024-12-25 --end-date 2026-12-25

  # 断点续跑（从 2026-01 起）
  python scripts/backfill_smc_v2_2y.py --cloud aliyun --start-date 2024-12-25 --end-date 2026-12-25 --resume-from 2026-01

  # 仅做双云对账核验（不写库）
  python scripts/backfill_smc_v2_2y.py --cloud aliyun --start-date 2024-12-25 --end-date 2026-12-25 --verify-only
"""

from __future__ import annotations

import argparse
import calendar
import gc
import json
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("backfill_smc_v2_2y")

CLOUD_PRESETS: Dict[str, Dict[str, int]] = {
    "aliyun": {"workers": 1, "code_batch": 100},
    "baidu": {"workers": 2, "code_batch": 200},
    "local": {"workers": 4, "code_batch": 300},
}


def _load_prod_env() -> None:
    """兼容阿里云 /opt/stock_quote/shared/.env 与本地/百度云 .env。"""
    try:
        from dotenv import load_dotenv
    except Exception:
        return
    for env_path in (Path("/opt/stock_quote/shared/.env"), ROOT / ".env"):
        if env_path.is_file():
            load_dotenv(env_path, override=False)


def _norm_date(v: Any) -> str:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v or "").strip()[:10]


def _month_slices(start_date: str, end_date: str) -> List[Tuple[str, str, str]]:
    """把 [start_date, end_date] 切成自然月片段 [(ym, seg_start, seg_end), ...]。"""
    s = date.fromisoformat(start_date)
    e = date.fromisoformat(end_date)
    if s > e:
        s, e = e, s
    out: List[Tuple[str, str, str]] = []
    cur = date(s.year, s.month, 1)
    while cur <= e:
        last_dom = calendar.monthrange(cur.year, cur.month)[1]
        m_end = date(cur.year, cur.month, last_dom)
        seg_s = max(s, cur)
        seg_e = min(e, m_end)
        out.append((f"{cur.year:04d}-{cur.month:02d}", seg_s.isoformat(), seg_e.isoformat()))
        if cur.month == 12:
            cur = date(cur.year + 1, 1, 1)
        else:
            cur = date(cur.year, cur.month + 1, 1)
    return out


_BENCHMARK_IDX_CODES = ("000001.SH", "000300.SH", "399006.SZ", "000688.SH")

_QUOTE_TABLE_META: Dict[str, Tuple[str, str, str]] = {
    "CN": ("historical_quotes", "code", "date"),
    "HK": ("historical_quotes_hk", "code", "date"),
    "CN_IDX": ("index_historical_quotes", "ts_code", "trade_date"),
    "CN_IND": ("industry_board_historical_quotes", "board_code", "trade_date"),
    "CN_CON": ("concept_board_historical_quotes", "board_code", "trade_date"),
}


def _resolve_complete_latest_date(market_types: Sequence[str]) -> str:
    """按目标 market_types 各自的行情表取三类都完整的最近交易日（单日标的数 >= 近 10 日峰值的 80%）。"""
    from sqlalchemy import text

    from backend_api.database import SessionLocal

    db = SessionLocal()
    try:
        candidates: List[str] = []
        for mkt in market_types:
            meta = _QUOTE_TABLE_META.get(mkt)
            if not meta:
                continue
            tbl, ccol, dcol = meta
            rows = db.execute(
                text(
                    f"""
                    SELECT {dcol}, COUNT(DISTINCT {ccol}) AS cnt
                    FROM {tbl}
                    WHERE high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
                    GROUP BY {dcol}
                    ORDER BY {dcol} DESC
                    LIMIT 10
                    """
                )
            ).fetchall()
            if not rows:
                continue
            peak = max(int(r[1] or 0) for r in rows)
            thr = max(1, int(peak * 0.8))
            picked = next((_norm_date(r[0]) for r in rows if int(r[1] or 0) >= thr), _norm_date(rows[0][0]))
            candidates.append(picked)
        if candidates:
            return min(candidates)
        latest = db.execute(text("SELECT MAX(date) FROM historical_quotes")).scalar()
        return _norm_date(latest)
    finally:
        try:
            db.close()
        except Exception:
            pass


def _collect_db_snapshot(
    *,
    start_date: str,
    end_date: str,
    market_types: Sequence[str],
    periods: Sequence[str],
) -> Dict[str, Any]:
    """收集数据库汇总快照（总条数、按事件类型分布、688291 标杆核对），供双云对账。"""
    from sqlalchemy import text

    from backend_api.database import SessionLocal

    db = SessionLocal()
    try:
        summary: Dict[str, Any] = {
            "range": {"start_date": start_date, "end_date": end_date},
            "captured_at": datetime.now().isoformat(timespec="seconds"),
            "by_scope": {},
            "sweeps_total": {},
            "benchmark_688291": [],
            "benchmark_indices": {},
            "benchmark_industry_sample": [],
        }
        for mkt in market_types:
            for prd in periods:
                rows = db.execute(
                    text(
                        """
                        SELECT event_key, COUNT(*) AS cnt
                        FROM smc_structure_events
                        WHERE market_type = :mkt AND period = :prd
                          AND trade_date >= :d0 AND trade_date <= :d1
                        GROUP BY event_key
                        ORDER BY event_key
                        """
                    ),
                    {"mkt": mkt, "prd": prd, "d0": start_date, "d1": end_date},
                ).fetchall()
                dist = {str(r[0]): int(r[1]) for r in rows}
                summary["by_scope"][f"{mkt}:{prd}"] = {
                    "total": sum(dist.values()),
                    "by_event_key": dist,
                }
            try:
                sw_cnt = db.execute(
                    text(
                        """
                        SELECT COUNT(*)
                        FROM smc_liquidity_sweeps
                        WHERE market_type = :mkt AND period = 'daily'
                          AND trade_date >= :d0 AND trade_date <= :d1
                        """
                    ),
                    {"mkt": mkt, "d0": start_date, "d1": end_date},
                ).scalar()
                summary["sweeps_total"][mkt] = int(sw_cnt or 0)
            except Exception:
                summary["sweeps_total"][mkt] = None

        bm_rows = db.execute(
            text(
                """
                SELECT trade_date, event_key, trend, level, close
                FROM smc_structure_events
                WHERE market_type = 'CN' AND period = 'daily' AND code = '688291'
                  AND trade_date >= :d0 AND trade_date <= :d1
                ORDER BY trade_date DESC
                LIMIT 15
                """
            ),
            {"d0": start_date, "d1": end_date},
        ).fetchall()
        summary["benchmark_688291"] = [
            {
                "trade_date": _norm_date(r[0]),
                "event_key": str(r[1] or ""),
                "trend": str(r[2] or ""),
                "level": float(r[3]) if r[3] is not None else None,
                "close": float(r[4]) if r[4] is not None else None,
            }
            for r in bm_rows
        ]
        if "CN_IDX" in market_types:
            for idx_code in _BENCHMARK_IDX_CODES:
                idx_rows = db.execute(
                    text(
                        """
                        SELECT trade_date, event_key, trend, level, close
                        FROM smc_structure_events
                        WHERE market_type = 'CN_IDX' AND period = 'daily' AND code = :c
                          AND trade_date >= :d0 AND trade_date <= :d1
                        ORDER BY trade_date DESC
                        LIMIT 10
                        """
                    ),
                    {"c": idx_code, "d0": start_date, "d1": end_date},
                ).fetchall()
                summary["benchmark_indices"][idx_code] = [
                    {
                        "trade_date": _norm_date(r[0]),
                        "event_key": str(r[1] or ""),
                        "trend": str(r[2] or ""),
                        "level": float(r[3]) if r[3] is not None else None,
                        "close": float(r[4]) if r[4] is not None else None,
                    }
                    for r in idx_rows
                ]
        if "CN_IND" in market_types:
            ind_rows = db.execute(
                text(
                    """
                    SELECT code, name, trade_date, event_key, trend
                    FROM smc_structure_events
                    WHERE market_type = 'CN_IND' AND period = 'daily' AND code LIKE '88%'
                      AND trade_date >= :d0 AND trade_date <= :d1
                    ORDER BY trade_date DESC, code ASC
                    LIMIT 15
                    """
                ),
                {"d0": start_date, "d1": end_date},
            ).fetchall()
            summary["benchmark_industry_sample"] = [
                {
                    "code": str(r[0] or ""),
                    "name": str(r[1] or ""),
                    "trade_date": _norm_date(r[2]),
                    "event_key": str(r[3] or ""),
                    "trend": str(r[4] or ""),
                }
                for r in ind_rows
            ]
        return summary
    finally:
        try:
            db.close()
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="SMC v2 双云 2 年历史数据分段回填与核验")
    parser.add_argument(
        "--cloud",
        choices=("aliyun", "baidu", "local"),
        default="local",
        help="目标云环境（自动设置防 OOM 并发与批次预设）",
    )
    parser.add_argument("--start-date", type=str, default=None, help="开始日 YYYY-MM-DD（默认近 2 年）")
    parser.add_argument("--end-date", type=str, default=None, help="结束日 YYYY-MM-DD（默认库内最新日）")
    parser.add_argument("--market-types", type=str, default="CN", help="逗号分隔市场类型，如 CN 或 CN,CN_IDX,CN_IND,CN_CON")
    parser.add_argument("--periods", type=str, default="daily,weekly,monthly", help="逗号分隔周期")
    parser.add_argument("--workers", type=int, default=None, help="覆盖并发进程数")
    parser.add_argument("--code-batch", type=int, default=None, help="覆盖单批股票数（SMC_EVENTS_CODE_BATCH）")
    parser.add_argument("--resume-from", type=str, default=None, help="断点续跑起始月份 YYYY-MM（仅对 daily 生效）")
    parser.add_argument("--dry-run", action="store_true", help="仅导出基线快照并打印分段计划，不写库")
    parser.add_argument("--verify-only", action="store_true", help="仅采集当前数据库核验快照，不执行回填")
    parser.add_argument("--out-dir", type=str, default=str(ROOT / "reports"), help="快照输出目录")
    args = parser.parse_args()
    _load_prod_env()

    preset = CLOUD_PRESETS[args.cloud]
    workers = args.workers if args.workers is not None else preset["workers"]
    code_batch = args.code_batch if args.code_batch is not None else preset["code_batch"]
    os.environ["SMC_EVENTS_WORKERS"] = str(max(1, int(workers)))
    os.environ["SMC_EVENTS_CODE_BATCH"] = str(max(20, int(code_batch)))

    from sqlalchemy import text

    from backend_api.database import SessionLocal
    from backend_core.analysis.smc_events.batch_engine import compute_smc_events_for_range

    market_types = [m.strip().upper() for m in args.market_types.split(",") if m.strip()]
    periods = [p.strip().lower() for p in args.periods.split(",") if p.strip()]
    end_date = args.end_date or _resolve_complete_latest_date(market_types)
    start_date = args.start_date or (date.fromisoformat(end_date) - timedelta(days=730)).isoformat()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")

    logger.info(
        "[backfill-v2] cloud=%s range=%s~%s markets=%s periods=%s workers=%s code_batch=%s",
        args.cloud,
        start_date,
        end_date,
        market_types,
        periods,
        workers,
        code_batch,
    )

    if args.verify_only:
        snap = _collect_db_snapshot(
            start_date=start_date,
            end_date=end_date,
            market_types=market_types,
            periods=periods,
        )
        vp = out_dir / f"smc_v2_backfill_verify_{args.cloud}_{ts_tag}.json"
        vp.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("[backfill-v2] 核验快照已保存: %s", vp)
        logger.info("[backfill-v2] 汇总: %s", json.dumps(snap["by_scope"], ensure_ascii=False))
        return

    # 1. 回填前导出基线快照
    base_snap = _collect_db_snapshot(
        start_date=start_date,
        end_date=end_date,
        market_types=market_types,
        periods=periods,
    )
    bp = out_dir / f"smc_v2_backfill_baseline_{args.cloud}_{ts_tag}.json"
    bp.write_text(json.dumps(base_snap, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("[backfill-v2] 回填前基线快照已保存: %s", bp)

    slices = _month_slices(start_date, end_date)
    if args.dry_run:
        logger.info("[backfill-v2] DRY-RUN 分月计划共 %d 段: %s", len(slices), slices)
        return

    t_all = time.perf_counter()
    for mkt in market_types:
        for prd in periods:
            if prd == "daily":
                # 日线按自然月切片，严格控制峰值内存并支持断点续跑
                for ym, seg_s, seg_e in slices:
                    if args.resume_from and ym < args.resume_from.strip():
                        logger.info("[backfill-v2] 跳过 %s:%s %s (< resume-from)", mkt, prd, ym)
                        continue
                    t_seg = time.perf_counter()
                    db = SessionLocal()
                    try:
                        res = compute_smc_events_for_range(
                            db,
                            start_date=seg_s,
                            end_date=seg_e,
                            market_type=mkt,
                            period="daily",
                            workers=workers,
                            persist=True,
                        )
                        written_cnt = (
                            res.get("events_written")
                            or res.get("persisted_events")
                            or res.get("total_events")
                            or res.get("persisted")
                            or res.get("events_count")
                            or 0
                        )
                        logger.info(
                            "[backfill-v2] 完成 %s:daily %s (%s~%s) | 写入=%s 耗时=%.1fs",
                            mkt,
                            ym,
                            seg_s,
                            seg_e,
                            written_cnt,
                            time.perf_counter() - t_seg,
                        )
                    finally:
                        try:
                            db.close()
                        except Exception:
                            pass
                        gc.collect()
            else:
                # 周线 / 月线 K 线密度低，整区间一次执行即可
                t_seg = time.perf_counter()
                db = SessionLocal()
                try:
                    res = compute_smc_events_for_range(
                        db,
                        start_date=start_date,
                        end_date=end_date,
                        market_type=mkt,
                        period=prd,
                        workers=workers,
                        persist=True,
                    )
                    written_cnt = (
                        res.get("events_written")
                        or res.get("persisted_events")
                        or res.get("total_events")
                        or res.get("persisted")
                        or res.get("events_count")
                        or 0
                    )
                    logger.info(
                        "[backfill-v2] 完成 %s:%s (%s~%s) | 写入=%s 耗时=%.1fs",
                        mkt,
                        prd,
                        start_date,
                        end_date,
                        written_cnt,
                        time.perf_counter() - t_seg,
                    )
                finally:
                    try:
                        db.close()
                    except Exception:
                        pass
                    gc.collect()

    # 2. 回填后导出核验快照
    verify_snap = _collect_db_snapshot(
        start_date=start_date,
        end_date=end_date,
        market_types=market_types,
        periods=periods,
    )
    vp = out_dir / f"smc_v2_backfill_verify_{args.cloud}_{ts_tag}.json"
    vp.write_text(json.dumps(verify_snap, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info(
        "[backfill-v2] 全部回填完成！总耗时=%.1fs | 核验快照: %s",
        time.perf_counter() - t_all,
        vp,
    )


if __name__ == "__main__":
    main()
