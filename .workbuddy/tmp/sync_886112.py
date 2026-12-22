# -*- coding: utf-8 -*-
"""阿里云：同步 886112 MLCC 概念可得历史日 K，并核对覆盖。"""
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

CODE = "886112"
NAME = "MLCC概念"
CONTROL = "886048"
YEARS = (2023, 2024, 2025, 2026)


def fetch_year(code: str, year: int, retries: int = 8) -> tuple[str, pd.DataFrame]:
    last_status = None
    empty_404 = 0
    for attempt in range(1, retries + 1):
        headers = {
            "User-Agent": _UA,
            "Referer": "http://q.10jqka.com.cn",
            "Host": "d.10jqka.com.cn",
            "Cookie": f"v={_ths_cookie_v()}",
        }
        url = f"https://d.10jqka.com.cn/v4/line/bk_{code}/01/{year}.js"
        try:
            resp = requests.get(url, headers=headers, timeout=20)
        except requests.RequestException as exc:
            print(f"code={code} year={year} attempt={attempt} error={exc}", flush=True)
            time.sleep(1.2 * attempt)
            continue
        last_status = resp.status_code
        parsed = (
            _parse_ths_line_payload(resp.text)
            if resp.status_code == 200
            else pd.DataFrame()
        )
        n = 0 if parsed is None or parsed.empty else len(parsed)
        first = last = None
        if n:
            first = str(parsed.iloc[0]["日期"])
            last = str(parsed.iloc[-1]["日期"])
        print(
            f"code={code} year={year} attempt={attempt} status={resp.status_code} "
            f"parsed={n} first={first} last={last}",
            flush=True,
        )
        if n > 0:
            return "ok", normalize_ths_index_df(parsed)
        if resp.status_code == 404 and not (resp.text or "").strip():
            empty_404 += 1
            if empty_404 >= 3:
                return "missing", pd.DataFrame()
        time.sleep(1.2 * attempt)
    if last_status == 404:
        return "missing", pd.DataFrame()
    return "failed", pd.DataFrame()


def inspect(db) -> None:
    basic = db.execute(
        text(
            """
            SELECT board_code, board_name, board_code_source
            FROM concept_board_basic_info
            WHERE board_code = :code
               OR board_name LIKE '%MLCC%'
            """
        ),
        {"code": CODE},
    ).fetchall()
    print("BASIC", [(r[0], r[1], r[2]) for r in basic], flush=True)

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
    print("QUOTES", dict(total) if total else None, flush=True)

    if total and total["min_d"] and total["max_d"]:
        missing = db.execute(
            text(
                """
                SELECT COUNT(*) AS n
                FROM (
                  SELECT DISTINCT CAST(date AS date) AS d
                  FROM historical_quotes
                  WHERE CAST(date AS date) >= :min_d
                    AND CAST(date AS date) <= :max_d
                ) t
                LEFT JOIN concept_board_historical_quotes q
                  ON q.board_code = :code AND q.trade_date = t.d
                WHERE q.trade_date IS NULL
                """
            ),
            {"code": CODE, "min_d": total["min_d"], "max_d": total["max_d"]},
        ).scalar()
        print("MISSING_VS_CN", missing, flush=True)

    tail = db.execute(
        text(
            """
            SELECT trade_date, open, high, low, close
            FROM concept_board_historical_quotes
            WHERE board_code = :code
            ORDER BY trade_date DESC
            LIMIT 2
            """
        ),
        {"code": CODE},
    ).mappings().all()
    print("QUOTE_TAIL", [dict(r) for r in tail], flush=True)


def main() -> int:
    db = SessionLocal()
    try:
        print("=== BEFORE ===", flush=True)
        inspect(db)
    finally:
        db.close()

    print("=== CONTROL 886048 2024 ===", flush=True)
    fetch_year(CONTROL, 2024, retries=3)

    frames = []
    status_map = {}
    for year in YEARS:
        st, df = fetch_year(CODE, year)
        status_map[year] = st
        if st == "ok":
            frames.append(df)
        time.sleep(0.8)
    print("YEAR_STATUS", status_map, flush=True)

    if frames:
        df = pd.concat(frames, ignore_index=True)
        df = df.drop_duplicates(subset=["_trade_date"], keep="last")
        df = df.sort_values("_trade_date").reset_index(drop=True)
        rows = BoardHistoricalThsCollector().upsert_rows("concept", CODE, NAME, df)
        print(
            f"UPSERT rows={rows} min={df['_trade_date'].min()} max={df['_trade_date'].max()}",
            flush=True,
        )
    else:
        print("NO_DATA", flush=True)

    db = SessionLocal()
    try:
        print("=== AFTER ===", flush=True)
        inspect(db)
        start = db.execute(
            text(
                """
                SELECT MIN(trade_date)
                FROM concept_board_historical_quotes
                WHERE board_code = :code
                """
            ),
            {"code": CODE},
        ).scalar()
        print("SMC_START", start, flush=True)
    finally:
        db.close()

    if any(v == "failed" for v in status_map.values()):
        return 1
    return 0 if frames else 1


if __name__ == "__main__":
    raise SystemExit(main())
