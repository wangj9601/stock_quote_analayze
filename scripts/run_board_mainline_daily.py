#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""近期主线板块雷达（v2.0）单日增量计算 CLI 入口。"""

import argparse
import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.getcwd(), ROOT_DIR):
    if _p and _p not in sys.path:
        sys.path.insert(0, _p)

from sqlalchemy import text
from backend_api.database import engine
from backend_core.board_mainline import compute_and_save_daily_mainline


def main():
    parser = argparse.ArgumentParser(description="计算并落库指定交易日的近期主线板块雷达")
    parser.add_argument("--trade-date", default="", help="YYYY-MM-DD（默认取上证最新交易日）")
    args = parser.parse_args()

    with engine.connect() as conn:
        dt = (args.trade_date or "").strip()[:10]
        if not dt:
            row = conn.execute(text("SELECT MAX(trade_date)::text FROM index_historical_quotes WHERE code = '000001'")).fetchone()
            dt = row[0] if row and row[0] else ""
        if not dt:
            print("[跳过] 未找到交易日")
            return
        res = compute_and_save_daily_mainline(conn, dt, save=True)
        print(f"[主线雷达落库完成] {res}")


if __name__ == "__main__":
    main()
