# -*- coding: utf-8 -*-
"""按交易日重算结构资金四条清单。

不跑策略买点简报，也不走尾盘 late。同一截至日按思路覆盖写入。

示例：
  python scripts/backfill_structure_ideas.py --start 2025-12-07 --end 2026-12-07
  python scripts/backfill_structure_ideas.py --start 2025-12-07 --end 2026-12-07 --env-file /opt/stock_quote/shared/.env --app-root /opt/stock_quote/current
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="重算结构资金历史清单")
    parser.add_argument("--start", required=True, help="起始交易日 YYYY-MM-DD，含当天")
    parser.add_argument("--end", required=True, help="结束交易日 YYYY-MM-DD，含当天")
    parser.add_argument("--env-file", default="", help="先加载的环境文件，生产用 shared/.env")
    parser.add_argument("--app-root", default="", help="代码根目录，默认脚本所在仓库根")
    parser.add_argument("--progress", default="", help="已完成日期清单，重跑时跳过")
    return parser.parse_args()


def _bootstrap(args: argparse.Namespace) -> None:
    root = Path(args.app_root).resolve() if args.app_root else Path(__file__).resolve().parent.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    if args.env_file:
        try:
            from dotenv import load_dotenv
        except ImportError:
            print("缺少 python-dotenv，无法加载 --env-file", file=sys.stderr)
            raise SystemExit(1)
        load_dotenv(args.env_file, override=True)


def _load_done(path: str) -> set:
    if not path:
        return set()
    file = Path(path)
    if not file.exists():
        return set()
    return {line.strip() for line in file.read_text(encoding="utf-8").splitlines() if line.strip()}


def _mark_done(path: str, day: str) -> None:
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.write(day + "\n")


def main() -> int:
    args = _parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    log = logging.getLogger("structure_backfill")
    _bootstrap(args)

    from sqlalchemy import text

    from backend_api.database import SessionLocal
    from backend_core.recommend.structure_ideas import generate_structure_ideas

    start = args.start.strip()[:10]
    end = args.end.strip()[:10]
    done = _load_done(args.progress)
    db = SessionLocal()
    try:
        rows = db.execute(
            text(
                """
                SELECT DISTINCT CAST(date AS TEXT)
                FROM historical_quotes
                WHERE CAST(date AS TEXT) >= :start
                  AND CAST(date AS TEXT) <= :end
                ORDER BY 1
                """
            ),
            {"start": start, "end": end},
        ).fetchall()
    finally:
        db.close()

    days = [str(row[0])[:10] for row in rows]
    pending = [day for day in days if day not in done]
    log.info("交易日 %s 个，已完成 %s 个，待算 %s 个", len(days), len(days) - len(pending), len(pending))
    failed = []
    for index, day in enumerate(pending, 1):
        started = time.time()
        session = SessionLocal()
        try:
            result = generate_structure_ideas(session, asof_date=day, persist=True)
            bits = []
            for idea in result.get("ideas") or []:
                counts = (idea.get("summary") or {}).get("counts") or {}
                bits.append(
                    f"{idea.get('idea_key')} {counts.get('executable', 0)}/{counts.get('watch', 0)}"
                )
            log.info("%s/%s %s %s %.1fs", index, len(pending), day, " ".join(bits), time.time() - started)
            _mark_done(args.progress, day)
        except Exception:
            log.exception("失败 %s", day)
            failed.append(day)
            try:
                session.rollback()
            except Exception:
                pass
        finally:
            session.close()
    log.info("结束，成功 %s，失败 %s", len(pending) - len(failed), failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
