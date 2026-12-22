# -*- coding: utf-8 -*-
import sys
import time

sys.path.insert(0, "/opt/stock_quote/current")

import pandas as pd
import requests

from backend_core.data_collectors.akshare.board_historical_ths import (
    BoardHistoricalThsCollector,
    _UA,
    _parse_ths_line_payload,
    _ths_cookie_v,
    normalize_ths_index_df,
)

for attempt in range(1, 9):
    headers = {
        "User-Agent": _UA,
        "Referer": "http://q.10jqka.com.cn",
        "Host": "d.10jqka.com.cn",
        "Cookie": f"v={_ths_cookie_v()}",
    }
    url = "https://d.10jqka.com.cn/v4/line/bk_886048/01/2026.js"
    resp = requests.get(url, headers=headers, timeout=20)
    parsed = _parse_ths_line_payload(resp.text) if resp.status_code == 200 else pd.DataFrame()
    n = 0 if parsed is None or parsed.empty else len(parsed)
    last = None if n == 0 else str(parsed.iloc[-1]["日期"])
    print(f"attempt={attempt} status={resp.status_code} parsed={n} last={last}", flush=True)
    if n and last and last >= "20261222":
        df = normalize_ths_index_df(parsed)
        rows = BoardHistoricalThsCollector().upsert_rows(
            "concept", "886048", "英伟达概念", df
        )
        print(f"UPSERT_2026 rows={rows}", flush=True)
        raise SystemExit(0)
    time.sleep(1.2 * attempt)

print("TODAY_BAR_NOT_READY")
raise SystemExit(0)
