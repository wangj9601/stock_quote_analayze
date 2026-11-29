# -*- coding: utf-8 -*-
"""SMC 结构事件历史区间回填脚本（内存切片重放，仅查一次行情与本地复权因子）。

示例：
  python scripts/backfill_smc_events.py --start-date 2026-10-01 --end-date 2026-11-20
  python scripts/backfill_smc_events.py --days 30
  python scripts/backfill_smc_events.py --start-date 2026-11-18 --end-date 2026-11-20 --codes 000001,600519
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
    compute_smc_events_for_range,
)
from backend_core.database.db import SessionLocal  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("backfill_smc_events")


def _resolve_recent_date_range(db, market: str, days: int) -> tuple[str, str]:
    table = "historical_quotes_hk" if market.upper() == "HK" else "historical_quotes"
    rows = db.execute(
        text(
            f"""
            SELECT DISTINCT date
            FROM {table}
            ORDER BY date DESC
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
    parser.add_argument("--market", default="CN", choices=["CN", "HK"], help="市场类型，默认 CN")
    parser.add_argument("--period", default="daily", choices=["daily"], help="周期，一期支持 daily")
    parser.add_argument("--codes", default=None, help="可选，逗号分隔股票代码（调试用）")
    parser.add_argument("--workers", type=int, default=None, help="并行进程数，默认自动（最多4）")
    parser.add_argument("--dry-run", action="store_true", help="仅试算不入库")
    args = parser.parse_args()

    codes = (
        [c.strip() for c in args.codes.split(",") if c.strip()]
        if args.codes
        else None
    )

    db = SessionLocal()
    try:
        start_d = args.start_date
        end_d = args.end_date
        if not start_d and not end_d:
            days = args.days if args.days is not None else 20
            start_d, end_d = _resolve_recent_date_range(db, args.market, days)
        elif start_d and not end_d:
            end_d = start_d
        elif end_d and not start_d:
            start_d = end_d

        logger.info(
            "开始回填 SMC 结构事件: market=%s period=%s range=%s~%s codes=%s workers=%s dry_run=%s",
            args.market,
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
            market_type=args.market,
            period=args.period,
            stock_codes=codes,
            workers=args.workers,
            persist=not args.dry_run,
        )
        logger.info(
            "回填完成: dates=%s screened=%s hits=%s saved=%s deleted=%s elapsed=%.2fs",
            len(res.get("dates") or []),
            res.get("screened"),
            res.get("hit_count"),
            res.get("saved"),
            res.get("deleted_stale"),
            res.get("elapsed_sec") or 0.0,
        )
        return 0 if res.get("ok") else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
