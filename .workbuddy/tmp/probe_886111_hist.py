# -*- coding: utf-8 -*-
"""核对 886111 同花顺年线是否真实存在，并用对照代码排除限流误判。"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, "/opt/stock_quote/current")

import pandas as pd
import requests

from backend_core.data_collectors.akshare.board_historical_ths import (
    _UA,
    _parse_ths_line_payload,
    _ths_cookie_v,
    fetch_ths_board_index,
)

CODES = ("886111", "886048")
YEARS = (2023, 2024, 2025, 2026)


def fetch_raw(code: str, year: int):
    headers = {
        "User-Agent": _UA,
        "Referer": "http://q.10jqka.com.cn",
        "Host": "d.10jqka.com.cn",
        "Cookie": f"v={_ths_cookie_v()}",
    }
    url = f"https://d.10jqka.com.cn/v4/line/bk_{code}/01/{year}.js"
    resp = requests.get(url, headers=headers, timeout=20)
    parsed = (
        _parse_ths_line_payload(resp.text) if resp.status_code == 200 else pd.DataFrame()
    )
    n = 0 if parsed is None or parsed.empty else len(parsed)
    first = last = None
    if n:
        first = str(parsed.iloc[0]["日期"])
        last = str(parsed.iloc[-1]["日期"])
    snippet = (resp.text or "")[:80].replace("\n", " ")
    print(
        f"code={code} year={year} status={resp.status_code} parsed={n} first={first} last={last} head={snippet}",
        flush=True,
    )
    return resp.status_code, n


def main() -> int:
    time.sleep(3)
    for year in YEARS:
        fetch_raw("886048", year)
        time.sleep(1.5)
        fetch_raw("886111", year)
        time.sleep(1.5)

    print("--- name fallback ---", flush=True)
    try:
        df = fetch_ths_board_index(
            "concept",
            "玻璃基板",
            "20231222",
            "20261222",
            board_code="886111",
        )
        n = 0 if df is None or df.empty else len(df)
        print("FALLBACK_ROWS", n, flush=True)
        if n:
            print("FALLBACK_MIN", df["_trade_date"].min(), "MAX", df["_trade_date"].max(), flush=True)
    except Exception as exc:
        print("FALLBACK_ERR", exc, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
