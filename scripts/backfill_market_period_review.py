# -*- coding: utf-8 -*-
"""按日历区间重算周报 / 月报（market_period_review）。

只汇总已有 market_daily_review，不重跑行情。用法::

    cd /opt/stock_quote/current
    /opt/stock_quote/run_prod.sh scripts/backfill_market_period_review.py \\
        --start 2026-11-12 --end 2026-12-12
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional, Sequence, Set, Tuple

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("backfill_market_period_review")


def _parse_day(text: str) -> date:
    return date.fromisoformat(str(text or "").strip().replace("/", "-")[:10])


def _period_jobs(
    start: date, end: date, kinds: Sequence[str]
) -> List[Tuple[str, str, date]]:
    """返回 (kind, period_key, anchor_date) 列表，按 kind/key 去重。"""
    from backend_core.market_review.period import period_bounds

    seen: Set[Tuple[str, str]] = set()
    jobs: List[Tuple[str, str, date]] = []
    for kind in kinds:
        horizon = "month" if kind == "month" else "week"
        d = start
        while d <= end:
            _s, _e, key = period_bounds(horizon, d)
            slot = (horizon, key)
            if slot not in seen:
                seen.add(slot)
                # 锚点取区间末日与请求末日的较早者，保证落在区间内
                anchor = min(_e, end)
                if anchor < _s:
                    anchor = _s
                jobs.append((horizon, key, anchor))
            d += timedelta(days=1)
    return jobs


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill market_period_review snapshots")
    parser.add_argument("--start", required=True, help="YYYY-MM-DD inclusive")
    parser.add_argument("--end", required=True, help="YYYY-MM-DD inclusive")
    parser.add_argument(
        "--types",
        default="week,month",
        help="comma: week,month (default both)",
    )
    parser.add_argument(
        "--continue-on-error",
        action="store_true",
        default=True,
    )
    parser.add_argument(
        "--stop-on-error",
        action="store_true",
    )
    args = parser.parse_args(argv)
    start = _parse_day(args.start)
    end = _parse_day(args.end)
    if start > end:
        logger.error("start > end: %s %s", start, end)
        return 2

    kinds = []
    for part in str(args.types or "").split(","):
        p = part.strip().lower()
        if p in ("week", "month") and p not in kinds:
            kinds.append(p)
    if not kinds:
        logger.error("no valid --types")
        return 2

    jobs = _period_jobs(start, end, kinds)
    logger.info(
        "将重算 %s 个周期快照 (%s .. %s); types=%s",
        len(jobs),
        start.isoformat(),
        end.isoformat(),
        ",".join(kinds),
    )
    for kind, key, anchor in jobs:
        logger.info("  - %s %s (anchor %s)", kind, key, anchor.isoformat())

    from backend_core.database.db import SessionLocal
    from backend_core.market_review.period import build_period_snapshot

    ok = 0
    failed: List[str] = []
    stop_on_error = bool(args.stop_on_error)
    for i, (kind, key, anchor) in enumerate(jobs, 1):
        label = f"{kind}:{key}"
        logger.info("[%s/%s] computing %s …", i, len(jobs), label)
        db = SessionLocal()
        try:
            snap = build_period_snapshot(
                db, kind, anchor.isoformat(), keep_overrides=True
            )
            day_count = snap.get("day_count")
            fgi_ok = bool((snap.get("fgi") or {}).get("available"))
            crowd_ok = bool((snap.get("crowding") or {}).get("available"))
            ok += 1
            logger.info(
                "[%s/%s] ok %s day_count=%s fgi=%s crowding=%s",
                i,
                len(jobs),
                label,
                day_count,
                fgi_ok,
                crowd_ok,
            )
        except Exception:
            logger.exception("[%s/%s] FAIL %s", i, len(jobs), label)
            failed.append(label)
            if stop_on_error:
                db.close()
                break
        finally:
            try:
                db.close()
            except Exception:
                pass

    logger.info("done: ok=%s failed=%s / total=%s", ok, len(failed), len(jobs))
    if failed:
        logger.error("failed periods: %s", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
