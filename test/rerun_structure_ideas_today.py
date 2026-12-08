# -*- coding: utf-8 -*-
"""百度云/本机：只重算结构资金当日（或指定日）清单。

百度云 RDP 示例（在 current 目录）:
  python test\\rerun_structure_ideas_today.py
  python test\\rerun_structure_ideas_today.py --asof 2026-12-08
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    parser = argparse.ArgumentParser(description="重算结构资金清单")
    parser.add_argument("--asof", default="", help="截至日 YYYY-MM-DD，默认最近交易日")
    args = parser.parse_args()

    from backend_api.database import SessionLocal
    from backend_core.recommend.structure_ideas import generate_structure_ideas

    db = SessionLocal()
    try:
        asof = (args.asof or "").strip()[:10] or None
        result = generate_structure_ideas(db, asof_date=asof, persist=True)
        print(json.dumps(result, ensure_ascii=False, default=str, indent=2)[:4000])
        return 0
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        raise
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
