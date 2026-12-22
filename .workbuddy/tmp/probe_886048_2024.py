# -*- coding: utf-8 -*-
import sys

sys.path.insert(0, "/opt/stock_quote/current")

import requests
from backend_core.data_collectors.akshare.board_historical_ths import (
    _UA,
    _parse_ths_line_payload,
    _ths_cookie_v,
    fetch_ths_board_index_by_code,
)
from sqlalchemy import text
from backend_core.database.db import SessionLocal

v_code = _ths_cookie_v()
headers = {
    "User-Agent": _UA,
    "Referer": "http://q.10jqka.com.cn",
    "Host": "d.10jqka.com.cn",
    "Cookie": f"v={v_code}",
}
for year in (2022, 2023, 2024, 2025, 2026):
    url = f"https://d.10jqka.com.cn/v4/line/bk_886048/01/{year}.js"
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        parsed = _parse_ths_line_payload(resp.text) if resp.status_code == 200 else None
        n = 0 if parsed is None or parsed.empty else len(parsed)
        print(
            f"YEAR {year} status={resp.status_code} bytes={len(resp.text or '')} parsed={n}"
        )
        if n:
            print("  first", parsed.iloc[0].to_dict())
            print("  last", parsed.iloc[-1].to_dict())
        elif resp.text:
            print("  head", resp.text[:180].replace("\n", " "))
    except Exception as exc:
        print(f"YEAR {year} error={exc}")

df = fetch_ths_board_index_by_code("886048", "20240101", "20241231")
print("FETCH_2024", 0 if df is None or df.empty else len(df))

db = SessionLocal()
try:
    peer = db.execute(
        text(
            """
            SELECT EXTRACT(YEAR FROM trade_date)::int AS y, COUNT(*) AS n
            FROM concept_board_historical_quotes
            WHERE board_code = '886064'
            GROUP BY 1
            ORDER BY 1
            """
        )
    ).mappings().all()
    print("PEER_886064", [dict(r) for r in peer])
finally:
    db.close()
