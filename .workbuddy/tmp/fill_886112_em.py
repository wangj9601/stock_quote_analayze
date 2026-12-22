# -*- coding: utf-8 -*-
"""同花顺 886112 历史不足 3 年时，用东方财富 BK0890 按拼接日点位回补更早日 K。

规则：
- 已有同花顺 bars 一律保留，不覆盖
- 仅写入同花顺起始日之前的交易日
- OHLC 按拼接日收盘比缩放到同花顺点位，避免指数基期跳空污染 SMC
- 成交量/成交额按重叠区间中位数比例缩放
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, "/opt/stock_quote/current")

import pandas as pd
import requests
from sqlalchemy import text

from backend_core.database.db import SessionLocal

CODE = "886112"
NAME = "MLCC概念"
EM_SECID = "90.BK0890"
START = "20221222"
END = "20261222"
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


def fetch_em() -> pd.DataFrame:
    params = {
        "secid": EM_SECID,
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "klt": "101",
        "fqt": "0",
        "beg": START,
        "end": END,
        "smplmt": "10000",
        "lmt": "1000000",
    }
    last_err = None
    for url in URLS:
        for attempt in range(1, 6):
            try:
                resp = requests.get(url, params=params, headers=HEADERS, timeout=20)
                data = resp.json()
                klines = ((data or {}).get("data") or {}).get("klines") or []
                print(
                    f"EM url={url} attempt={attempt} status={resp.status_code} klines={len(klines)}",
                    flush=True,
                )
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
                df["_trade_date"] = pd.to_datetime(df["日期"], errors="coerce")
                df = df[df["_trade_date"].notna()].copy()
                return df
            except Exception as exc:
                last_err = exc
                print(f"EM fail url={url} attempt={attempt} err={exc}", flush=True)
                time.sleep(1.2 * attempt)
    raise RuntimeError(f"eastmoney fetch failed: {last_err}")


def main() -> int:
    em = fetch_em()
    db = SessionLocal()
    try:
        ths = pd.read_sql(
            text(
                """
                SELECT trade_date, open, high, low, close, volume, amount, collected_source
                FROM concept_board_historical_quotes
                WHERE board_code = :code
                ORDER BY trade_date
                """
            ),
            db.bind,
            params={"code": CODE},
        )
        if ths.empty:
            print("NO_THS_ANCHOR")
            return 1

        ths = ths.copy()
        ths["_d"] = pd.to_datetime(ths["trade_date"]).dt.strftime("%Y-%m-%d")
        em = em.copy()
        em["_d"] = em["_trade_date"].dt.strftime("%Y-%m-%d")
        overlap = ths.merge(em, on="_d", how="inner")
        if overlap.empty:
            print("NO_OVERLAP")
            return 1

        splice_day = str(ths["_d"].iloc[0])
        anchor = overlap[overlap["_d"] == splice_day]
        if anchor.empty:
            anchor = overlap.iloc[[0]]
            splice_day = str(anchor.iloc[0]["_d"])
        ths_close = float(anchor.iloc[0]["close"])
        em_close = float(anchor.iloc[0]["收盘"])
        if em_close <= 0 or ths_close <= 0:
            print("BAD_ANCHOR", splice_day, ths_close, em_close)
            return 1
        px_scale = ths_close / em_close

        vol_ratio = None
        amt_ratio = None
        ov = overlap[(overlap["成交量"] > 0) & (overlap["volume"] > 0)]
        if not ov.empty:
            vol_ratio = float((ov["volume"] / ov["成交量"]).median())
        oa = overlap[(overlap["成交额"] > 0) & (overlap["amount"] > 0)]
        if not oa.empty:
            amt_ratio = float((oa["amount"] / oa["成交额"]).median())

        print(
            "SPLICE",
            {
                "splice_day": splice_day,
                "ths_close": ths_close,
                "em_close": em_close,
                "px_scale": round(px_scale, 8),
                "vol_ratio": None if vol_ratio is None else round(vol_ratio, 6),
                "amt_ratio": None if amt_ratio is None else round(amt_ratio, 6),
                "overlap": len(overlap),
                "em_rows": len(em),
            },
            flush=True,
        )

        existing = set(ths["_d"].tolist())
        fill = em[(em["_d"] < splice_day) & (~em["_d"].isin(existing))].copy()
        print("FILL_CANDIDATES", len(fill), flush=True)
        if fill.empty:
            print("NOTHING_TO_FILL")
            return 0

        insert_sql = text(
            """
            INSERT INTO concept_board_historical_quotes (
                board_code, trade_date, board_name,
                open, high, low, close, volume, amount,
                collected_source, update_time
            ) VALUES (
                :board_code, CAST(:trade_date AS DATE), :board_name,
                :open, :high, :low, :close, :volume, :amount,
                :collected_source, CURRENT_TIMESTAMP
            )
            ON CONFLICT (board_code, trade_date) DO NOTHING
            """
        )
        n = 0
        for _, row in fill.iterrows():
            vol = float(row["成交量"]) if pd.notna(row["成交量"]) else None
            amt = float(row["成交额"]) if pd.notna(row["成交额"]) else None
            db.execute(
                insert_sql,
                {
                    "board_code": CODE,
                    "trade_date": row["_d"],
                    "board_name": NAME,
                    "open": float(row["开盘"]) * px_scale,
                    "high": float(row["最高"]) * px_scale,
                    "low": float(row["最低"]) * px_scale,
                    "close": float(row["收盘"]) * px_scale,
                    "volume": None if vol is None or vol_ratio is None else vol * vol_ratio,
                    "amount": None if amt is None or amt_ratio is None else amt * amt_ratio,
                    "collected_source": "eastmoney",
                },
            )
            n += 1
        db.commit()
        print("INSERTED", n, flush=True)

        yearly = db.execute(
            text(
                """
                SELECT EXTRACT(YEAR FROM trade_date)::int AS y, COUNT(*) AS n,
                       MIN(trade_date) AS min_d, MAX(trade_date) AS max_d,
                       COUNT(*) FILTER (WHERE collected_source = 'tonghuashun') AS ths_n,
                       COUNT(*) FILTER (WHERE collected_source = 'eastmoney') AS em_n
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

        splice_chk = db.execute(
            text(
                """
                SELECT trade_date, close, collected_source
                FROM concept_board_historical_quotes
                WHERE board_code = :code
                  AND trade_date BETWEEN CAST(:d1 AS DATE) AND CAST(:d2 AS DATE)
                ORDER BY trade_date
                """
            ),
            {"code": CODE, "d1": "2026-07-30", "d2": "2026-08-05"},
        ).mappings().all()
        print("SPLICE_WINDOW", [dict(r) for r in splice_chk], flush=True)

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
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
