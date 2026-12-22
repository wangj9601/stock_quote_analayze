# -*- coding: utf-8 -*-
"""直连东方财富 K 线接口探测 BK0890，并与同花顺 886112 重叠区间对照。"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, "/opt/stock_quote/current")

import pandas as pd
import requests
from sqlalchemy import text

from backend_core.database.db import SessionLocal

URLS = [
    "https://push2his.eastmoney.com/api/qt/stock/kline/get",
    "https://91.push2his.eastmoney.com/api/qt/stock/kline/get",
]
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://quote.eastmoney.com/",
}


def fetch_em(secid: str = "90.BK0890") -> pd.DataFrame:
    params = {
        "secid": secid,
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "klt": "101",
        "fqt": "0",
        "beg": "20221222",
        "end": "20261222",
        "smplmt": "10000",
        "lmt": "1000000",
    }
    last_err = None
    for url in URLS:
        for attempt in range(1, 6):
            try:
                resp = requests.get(url, params=params, headers=HEADERS, timeout=20)
                print(
                    f"EM url={url} attempt={attempt} status={resp.status_code} bytes={len(resp.text or '')}",
                    flush=True,
                )
                data = resp.json()
                klines = ((data or {}).get("data") or {}).get("klines") or []
                print("EM_KLINES", len(klines), "name", ((data or {}).get("data") or {}).get("name"), flush=True)
                if not klines:
                    last_err = "empty"
                    time.sleep(1.2 * attempt)
                    continue
                rows = [item.split(",") for item in klines]
                df = pd.DataFrame(
                    rows,
                    columns=[
                        "日期",
                        "开盘",
                        "收盘",
                        "最高",
                        "最低",
                        "成交量",
                        "成交额",
                        "振幅",
                        "涨跌幅",
                        "涨跌额",
                        "换手率",
                    ],
                )
                for c in ("开盘", "收盘", "最高", "最低", "成交量", "成交额"):
                    df[c] = pd.to_numeric(df[c], errors="coerce")
                return df
            except Exception as exc:
                last_err = exc
                print(f"EM fail url={url} attempt={attempt} err={exc}", flush=True)
                time.sleep(1.2 * attempt)
    raise RuntimeError(f"eastmoney fetch failed: {last_err}")


df = fetch_em()
print("EM_ROWS", len(df), flush=True)
print("EM_HEAD", df.iloc[0].to_dict(), flush=True)
print("EM_TAIL", df.iloc[-1].to_dict(), flush=True)
df["_d"] = pd.to_datetime(df["日期"]).dt.strftime("%Y-%m-%d")
print("EM_YEARLY", df.groupby(df["_d"].str[:4]).size().to_dict(), flush=True)

db = SessionLocal()
try:
    ths = pd.read_sql(
        text(
            """
            SELECT trade_date, open, high, low, close, volume, amount, collected_source
            FROM concept_board_historical_quotes
            WHERE board_code = '886112'
            ORDER BY trade_date
            """
        ),
        db.bind,
    )
finally:
    db.close()

print("THS_ROWS", len(ths), flush=True)
ths = ths.copy()
ths["_d"] = pd.to_datetime(ths["trade_date"]).dt.strftime("%Y-%m-%d")
m = ths.merge(df, on="_d", how="inner")
print("OVERLAP", len(m), flush=True)
if len(m) >= 5:
    m["ths_ret"] = m["close"].pct_change()
    m["em_ret"] = m["收盘"].pct_change()
    corr = m["ths_ret"].corr(m["em_ret"])
    print("RET_CORR", None if pd.isna(corr) else round(float(corr), 4), flush=True)
    print(
        "LEVEL",
        {
            "ths_close_first": float(m.iloc[0]["close"]),
            "em_close_first": float(m.iloc[0]["收盘"]),
            "ths_close_last": float(m.iloc[-1]["close"]),
            "em_close_last": float(m.iloc[-1]["收盘"]),
            "ratio_first": float(m.iloc[0]["close"]) / float(m.iloc[0]["收盘"]),
            "ratio_last": float(m.iloc[-1]["close"]) / float(m.iloc[-1]["收盘"]),
        },
        flush=True,
    )
    print(
        "OVERLAP_HEAD",
        m[["_d", "close", "收盘", "volume", "成交量"]].head(3).to_dict("records"),
        flush=True,
    )
    print(
        "OVERLAP_TAIL",
        m[["_d", "close", "收盘", "volume", "成交量"]].tail(3).to_dict("records"),
        flush=True,
    )
