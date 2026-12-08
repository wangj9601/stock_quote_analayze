# -*- coding: utf-8 -*-
"""SMC 结构事件历史区间回填脚本（内存切片重放）。

示例：
  python scripts/backfill_smc_events.py --days 60 --market-type CN
  python scripts/backfill_smc_events.py --days 60 --market-type CN_IDX --market-type CN_IND --market-type CN_CON
  python scripts/backfill_smc_events.py --start-date 2026-10-01 --end-date 2026-11-20 --market-type CN_IDX
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(_PROJECT_ROOT / ".env", override=True)
except ImportError:
    pass

from sqlalchemy import text  # noqa: E402

from backend_core.analysis.smc_events.batch_engine import (  # noqa: E402
    _quote_source_for_market,
    compute_smc_events_for_range,
)
from backend_core.database.db import SessionLocal  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("backfill_smc_events")

_ALLOWED = ("CN", "HK", "CN_IDX", "CN_IND", "CN_CON")


def _resolve_recent_date_range(db, market: str, days: int) -> tuple[str, str]:
    src = _quote_source_for_market(market)
    table = src["table"]
    date_col = src["date_col"]
    rows = db.execute(
        text(
            f"""
            SELECT DISTINCT {date_col}
            FROM {table}
            ORDER BY {date_col} DESC
            LIMIT :lim
            """
        ),
        {"lim": max(1, int(days))},
    ).fetchall()
    dates = sorted(
        r[0].isoformat() if hasattr(r[0], "isoformat") else str(r[0])[:10]
        for r in rows
        if r and r[0] is not None
    )
    if not dates:
        today = date.today()
        return (today - timedelta(days=days)).isoformat(), today.isoformat()
    return dates[0], dates[-1]


def main() -> int:
    parser = argparse.ArgumentParser(description="SMC 结构事件历史区间回填")
    parser.add_argument("--start-date", dest="start_date", default=None, help="开始日期 YYYY-MM-DD")
    parser.add_argument("--end-date", dest="end_date", default=None, help="结束日期 YYYY-MM-DD")
    parser.add_argument("--days", type=int, default=None, help="回填最近 N 个交易日（与 start/end 二选一）")
    parser.add_argument(
        "--market-type",
        action="append",
        dest="market_types",
        default=None,
        help="可重复：CN / HK / CN_IDX / CN_IND / CN_CON；默认 CN",
    )
    parser.add_argument(
        "--market",
        default=None,
        help="兼容旧参数，等价于单个 --market-type",
    )
    parser.add_argument(
        "--period",
        default="daily",
        choices=["daily", "weekly", "monthly"],
        help="周期：daily 按交易日；weekly 按已收盘周五；monthly 按已收盘月末交易日",
    )
    parser.add_argument("--codes", default=None, help="可选，逗号分隔代码（调试用）")
    parser.add_argument("--workers", type=int, default=None, help="并行进程数，默认自动（最多4）")
    parser.add_argument("--dry-run", action="store_true", help="仅试算不入库")
    args = parser.parse_args()

    market_types = []
    if args.market_types:
        market_types.extend(args.market_types)
    if args.market:
        market_types.append(args.market)
    if not market_types:
        market_types = ["CN"]
    market_types = [str(m).strip().upper() for m in market_types if str(m).strip()]
    for m in market_types:
        if m not in _ALLOWED:
            logger.error("不支持的 market_type: %s", m)
            return 2

    codes = (
        [c.strip() for c in args.codes.split(",") if c.strip()]
        if args.codes
        else None
    )

    db = SessionLocal()
    try:
        for mkt in market_types:
            start_d = args.start_date
            end_d = args.end_date
            if not start_d and not end_d:
                days = args.days if args.days is not None else 20
                start_d, end_d = _resolve_recent_date_range(db, mkt, days)
            elif start_d and not end_d:
                end_d = start_d
            elif end_d and not start_d:
                start_d = end_d

            logger.info(
                "开始回填 SMC: market_type=%s period=%s range=%s~%s codes=%s workers=%s dry_run=%s",
                mkt,
                args.period,
                start_d,
                end_d,
                len(codes) if codes else "ALL",
                args.workers or "AUTO",
                args.dry_run,
            )
            res = compute_smc_events_for_range(
                db,
                start_date=start_d,
                end_date=end_d,
                market_type=mkt,
                period=args.period,
                stock_codes=codes,
                workers=args.workers,
                persist=not args.dry_run,
            )
            logger.info(
                "回填完成[%s]: dates=%s screened=%s hits=%s saved=%s deleted=%s elapsed=%.2fs",
                mkt,
                len(res.get("dates") or []),
                res.get("screened"),
                res.get("hit_count"),
                res.get("saved"),
                res.get("deleted_stale"),
                float(res.get("elapsed_sec") or 0),
            )
            if not res.get("ok", True):
                logger.error("回填失败[%s]: %s", mkt, res.get("error"))
                return 1
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
