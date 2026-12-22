# -*- coding: utf-8 -*-
"""重试拉取 886111 各年 THS 日 K，补齐约 3 年历史（含 2024 易 502 年份）。"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, "/opt/stock_quote/current")

import pandas as pd
import requests
from sqlalchemy import text

from backend_core.data_collectors.akshare.board_historical_ths import (
    BoardHistoricalThsCollector,
    _UA,
    _parse_ths_line_payload,
    _ths_cookie_v,
    normalize_ths_index_df,
)
from backend_core.database.db import SessionLocal

CODE = "886111"
NAME = "玻璃基板"
YEARS = (2022, 2023, 2024, 2025, 2026)
MAX_RETRY = 8


def fetch_year(year: int) -> pd.DataFrame:
    last_err = ""
    saw_ok_empty = False
    for attempt in range(1, MAX_RETRY + 1):
        v_code = _ths_cookie_v()
        headers = {
            "User-Agent": _UA,
            "Referer": "http://q.10jqka.com.cn",
            "Host": "d.10jqka.com.cn",
            "Cookie": f"v={v_code}",
        }
        url = f"https://d.10jqka.com.cn/v4/line/bk_{CODE}/01/{year}.js"
        try:
            resp = requests.get(url, headers=headers, timeout=20)
        except requests.RequestException as exc:
            last_err = str(exc)
            print(f"year={year} attempt={attempt} error={exc}", flush=True)
            time.sleep(1.2 * attempt)
            continue
        parsed = (
            _parse_ths_line_payload(resp.text)
            if resp.status_code == 200
            else pd.DataFrame()
        )
        n = 0 if parsed is None or parsed.empty else len(parsed)
        last = None if n == 0 else str(parsed.iloc[-1]["日期"])
        print(
            f"year={year} attempt={attempt} status={resp.status_code} parsed={n} last={last}",
            flush=True,
        )
        if n > 0:
            return normalize_ths_index_df(parsed)
        if resp.status_code == 200:
            # 该年源站无数据（概念尚未发布），不视为失败
            saw_ok_empty = True
            last_err = "empty"
            break
        last_err = f"status={resp.status_code} parsed={n}"
        time.sleep(1.2 * attempt)
    if saw_ok_empty:
        return pd.DataFrame()
    raise RuntimeError(f"year={year} failed after retries: {last_err}")


def main() -> int:
    frames = []
    failed = []
    empty_years = []
    for year in YEARS:
        try:
            df_y = fetch_year(year)
            if df_y is None or df_y.empty:
                empty_years.append(year)
            else:
                frames.append(df_y)
        except Exception as exc:
            failed.append(f"{year}:{exc}")
            print(f"FAIL {exc}", flush=True)

    if not frames:
        print("NO_DATA")
        return 1

    df = pd.concat(frames, ignore_index=True)
    df = df.drop_duplicates(subset=["_trade_date"], keep="last")
    df = df.sort_values("_trade_date").reset_index(drop=True)
    rows = BoardHistoricalThsCollector().upsert_rows("concept", CODE, NAME, df)
    print(
        f"UPSERT rows={rows} min={df['_trade_date'].min()} max={df['_trade_date'].max()}",
        flush=True,
    )
    print("EMPTY_YEARS", empty_years, flush=True)

    db = SessionLocal()
    try:
        yearly = db.execute(
            text(
                """
                SELECT EXTRACT(YEAR FROM trade_date)::int AS y, COUNT(*) AS n,
                       MIN(trade_date) AS min_d, MAX(trade_date) AS max_d
                FROM concept_board_historical_quotes
                WHERE board_code = :code
                GROUP BY 1
                ORDER BY 1
                """
            ),
            {"code": CODE},
        ).mappings().all()
        print("YEARLY", [dict(r) for r in yearly], flush=True)
        total = db.execute(
            text(
                """
                SELECT COUNT(*) AS n, MIN(trade_date) AS min_d, MAX(trade_date) AS max_d,
                       COUNT(*) FILTER (
                         WHERE close IS NULL OR high IS NULL OR low IS NULL
                       ) AS bad_ohlc
                FROM concept_board_historical_quotes
                WHERE board_code = :code
                """
            ),
            {"code": CODE},
        ).mappings().first()
        print("TOTAL", dict(total) if total else None, flush=True)

        missing = db.execute(
            text(
                """
                SELECT COUNT(*) AS n
                FROM (
                  SELECT DISTINCT CAST(date AS date) AS d
                  FROM historical_quotes
                  WHERE CAST(date AS date) >= (
                          SELECT MIN(trade_date)
                          FROM concept_board_historical_quotes
                          WHERE board_code = :code
                        )
                    AND CAST(date AS date) <= (
                          SELECT MAX(trade_date)
                          FROM concept_board_historical_quotes
                          WHERE board_code = :code
                        )
                ) t
                LEFT JOIN concept_board_historical_quotes q
                  ON q.board_code = :code AND q.trade_date = t.d
                WHERE q.trade_date IS NULL
                """
            ),
            {"code": CODE},
        ).scalar()
        print("MISSING_VS_CN", missing, flush=True)
    finally:
        db.close()

    if failed:
        print("FAILED_YEARS", failed, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
