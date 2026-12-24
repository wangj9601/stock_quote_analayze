"""WeStock 港股资金流小池子补充与按需兜底单元测试。"""

from unittest.mock import MagicMock, patch

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend_core.data_collectors.westock.hk_fund_flow import (
    ensure_hk_fund_flow_for_code,
    list_watchlist_hk_codes,
    map_hkfund_df_to_rows,
    normalize_hk_code,
    upsert_hk_fund_flow_rows,
)


def _make_sqlite_session():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE stock_fund_flow_daily_hk (
                    code TEXT NOT NULL,
                    trade_date VARCHAR(10) NOT NULL,
                    name TEXT,
                    inflow_amount REAL,
                    outflow_amount REAL,
                    net_amount REAL,
                    turnover_amount REAL,
                    change_percent REAL,
                    turnover_rate REAL,
                    current_price REAL,
                    outer_volume REAL,
                    inner_volume REAL,
                    source VARCHAR(20) NOT NULL DEFAULT 'file',
                    created_at TIMESTAMP,
                    updated_at TIMESTAMP,
                    PRIMARY KEY (code, trade_date)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE stock_basic_info_hk (
                    code TEXT PRIMARY KEY,
                    name TEXT
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE watchlist (
                    stock_code TEXT
                )
                """
            )
        )
    return sessionmaker(bind=engine)()


def test_normalize_hk_code():
    assert normalize_hk_code("00700") == "00700"
    assert normalize_hk_code("700") == "00700"
    assert normalize_hk_code("HK00700") == "00700"
    assert normalize_hk_code("hk01810.HK") == "01810"
    assert normalize_hk_code("abc") is None


def test_map_hkfund_df_to_rows():
    df = pd.DataFrame(
        [
            {
                "trade_date": "2026-12-24",
                "main_in": 100.0,
                "main_out": 40.0,
                "main_net_flow": 60.0,
                "retail_in": 20.0,
                "retail_out": 30.0,
                "retail_net_flow": -10.0,
                "total_net_flow": 50.0,
                "close_price": 356.8,
            }
        ]
    )
    rows = map_hkfund_df_to_rows("700", df, name="腾讯控股")
    assert len(rows) == 1
    assert rows[0]["code"] == "00700"
    assert rows[0]["inflow_amount"] == 120.0
    assert rows[0]["outflow_amount"] == 70.0
    assert rows[0]["net_amount"] == 50.0
    assert rows[0]["current_price"] == 356.8
    assert rows[0]["source"] == "westock"


def test_upsert_does_not_overwrite_file_source():
    db = _make_sqlite_session()
    try:
        db.execute(
            text(
                """
                INSERT INTO stock_fund_flow_daily_hk
                (code, trade_date, name, inflow_amount, outflow_amount, net_amount, source)
                VALUES ('00700', '2026-12-24', '腾讯控股', 999.0, 111.0, 888.0, 'file')
                """
            )
        )
        db.commit()

        rows = [
            {
                "code": "00700",
                "trade_date": "2026-12-24",
                "name": "腾讯控股",
                "inflow_amount": 10.0,
                "outflow_amount": 5.0,
                "net_amount": 5.0,
                "turnover_amount": None,
                "change_percent": None,
                "turnover_rate": None,
                "current_price": 356.8,
                "outer_volume": None,
                "inner_volume": None,
                "source": "westock",
                "created_at": None,
                "updated_at": None,
            },
            {
                "code": "01810",
                "trade_date": "2026-12-24",
                "name": "小米集团-W",
                "inflow_amount": 20.0,
                "outflow_amount": 10.0,
                "net_amount": 10.0,
                "turnover_amount": None,
                "change_percent": None,
                "turnover_rate": None,
                "current_price": 32.5,
                "outer_volume": None,
                "inner_volume": None,
                "source": "westock",
                "created_at": None,
                "updated_at": None,
            },
        ]
        written = upsert_hk_fund_flow_rows(db, rows)
        db.commit()

        assert written == 1
        r_700 = db.execute(
            text("SELECT net_amount, source FROM stock_fund_flow_daily_hk WHERE code='00700'")
        ).fetchone()
        assert r_700 == (888.0, "file")
        r_1810 = db.execute(
            text("SELECT net_amount, source FROM stock_fund_flow_daily_hk WHERE code='01810'")
        ).fetchone()
        assert r_1810 == (10.0, "westock")
    finally:
        db.close()


def test_list_watchlist_hk_codes_with_limit():
    db = _make_sqlite_session()
    try:
        db.execute(
            text(
                "INSERT INTO stock_basic_info_hk (code, name) VALUES ('00700', '腾讯'), ('01810', '小米'), ('09988', '阿里')"
            )
        )
        db.execute(
            text(
                "INSERT INTO watchlist (stock_code) VALUES ('600519'), ('00700'), ('00700'), ('01810'), ('09988')"
            )
        )
        db.commit()
        assert list_watchlist_hk_codes(db, limit=2) == ["00700", "01810"]
    finally:
        db.close()


def test_ensure_hk_fund_flow_skips_when_exists_and_fetches_when_missing():
    db = _make_sqlite_session()
    try:
        db.execute(
            text(
                """
                INSERT INTO stock_fund_flow_daily_hk (code, trade_date, net_amount, source)
                VALUES ('00700', '2026-12-24', 100.0, 'file')
                """
            )
        )
        db.commit()

        mock_client = MagicMock()
        mock_client.enabled = True
        mock_client.fetch_hkfund_df.return_value = pd.DataFrame(
            [
                {
                    "trade_date": "2026-12-24",
                    "main_in": 50.0,
                    "main_out": 20.0,
                    "main_net_flow": 30.0,
                    "retail_in": 0.0,
                    "retail_out": 0.0,
                    "retail_net_flow": 0.0,
                    "total_net_flow": 30.0,
                    "close_price": 32.5,
                }
            ]
        )

        with patch(
            "backend_core.data_collectors.westock.hk_fund_flow.get_default_westock_client",
            return_value=mock_client,
        ):
            res_skip = ensure_hk_fund_flow_for_code(db, "00700", trade_date="2026-12-24")
            assert res_skip["skipped"] is True
            assert mock_client.fetch_hkfund_df.call_count == 0

            res_fetch = ensure_hk_fund_flow_for_code(db, "01810", trade_date="2026-12-24")
            assert res_fetch["success"] is True
            assert res_fetch["upserted"] == 1
            assert mock_client.fetch_hkfund_df.call_count == 1
    finally:
        db.close()
