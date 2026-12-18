# -*- coding: utf-8 -*-
"""修正军工装备 BK1705 的 board_code_source（对应 Alembic 0021_rpe_bk1705_src）。

BK1705 为东财风格编码，却被标成 tonghuashun，与同花顺 881166 同名且成分重合。
RPE 行业扫描按 board_code_source=tonghuashun 取板，误标会导致同名行业重复扫描。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text

from backend_api.database import SessionLocal


def main() -> None:
    db = SessionLocal()
    try:
        before = db.execute(
            text(
                """
                SELECT board_code, board_name, board_code_source
                FROM industry_board_basic_info
                WHERE board_code IN ('BK1705', '881166')
                ORDER BY board_code
                """
            )
        ).fetchall()
        print("before:", [tuple(r) for r in before])
        result = db.execute(
            text(
                """
                UPDATE industry_board_basic_info
                SET board_code_source = 'eastmoney'
                WHERE board_code = 'BK1705'
                  AND COALESCE(NULLIF(TRIM(board_code_source), ''), 'eastmoney') = 'tonghuashun'
                """
            )
        )
        db.commit()
        print(f"updated rows: {result.rowcount}")
        after = db.execute(
            text(
                """
                SELECT board_code, board_name, board_code_source
                FROM industry_board_basic_info
                WHERE board_code IN ('BK1705', '881166')
                ORDER BY board_code
                """
            )
        ).fetchall()
        print("after:", [tuple(r) for r in after])
    finally:
        db.close()


if __name__ == "__main__":
    main()
