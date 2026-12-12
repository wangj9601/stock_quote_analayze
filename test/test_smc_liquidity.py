# -*- coding: utf-8 -*-
"""扫荡池状态与扫单入库。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import text

from backend_core.analysis.smc_engine import analyze_smc
from backend_core.analysis.smc_events.liquidity_board import list_liquidity_boards
from backend_core.analysis.smc_events.liquidity_storage import (
    query_liquidity_sweeps,
    upsert_liquidity_sweeps,
)
from backend_core.analysis.smc_price_action import sweep_on_date
from test.test_smc_events_batch import _make_sqlite_session


def _bar(d, o, h, l, c):
    return {"date": d.isoformat(), "open": o, "high": h, "low": l, "close": c, "volume": 1000.0}


def test_pools_mark_swept_open_and_broken():
    """等低被扫后仍标已扫；上方没被碰到的高点是未扫；收盘跌破的低点是已穿越。"""
    base = date(2024, 1, 1)
    bars = []
    for i in range(40):
        bars.append(_bar(base + timedelta(days=i), 16.0, 16.15, 15.85, 16.0))
    bars.extend(
        [
            _bar(base + timedelta(days=40), 14.4, 14.8, 13.4, 14.5),
            _bar(base + timedelta(days=41), 14.6, 15.3, 14.5, 15.1),
            _bar(base + timedelta(days=42), 15.4, 17.2, 15.7, 17.0),
            _bar(base + timedelta(days=43), 16.4, 16.8, 16.2, 16.6),
            _bar(base + timedelta(days=44), 16.5, 16.7, 16.3, 16.5),
            _bar(base + timedelta(days=45), 16.2, 16.3, 15.2, 15.9),
        ]
    )
    labeled = [
        {"index": 6, "kind": "high", "price": 19.0, "date": "2024-01-07", "structure": "—"},
        {"index": 12, "kind": "low", "price": 15.2, "date": "2024-01-13", "structure": "—"},
        {"index": 18, "kind": "high", "price": 17.5, "date": "2024-01-19", "structure": "LH"},
        {"index": 24, "kind": "low", "price": 14.05, "date": "2024-01-25", "structure": "LL"},
        {"index": 30, "kind": "high", "price": 16.4, "date": "2024-01-31", "structure": "LH"},
        {"index": 36, "kind": "low", "price": 14.0, "date": "2024-02-06", "structure": "LL"},
    ]
    smc = analyze_smc(bars, labeled, confirm_right=2, atr=0.5)
    pools = smc["price_action"]["pools"]
    by_price = {p["price"]: p for p in pools}
    assert by_price[14.0]["status"] == "swept"
    assert by_price[14.0]["kind"] == "equal_lows"
    assert by_price[17.5]["status"] == "open"
    assert by_price[19.0]["status"] == "open"
    assert by_price[16.4]["status"] == "broken"

    from backend_core.analysis.smc_engine import parse_ohlc_bars

    sweep = sweep_on_date(parse_ohlc_bars(bars), labeled, bars[40]["date"], confirm_right=2, atr=0.5)
    assert sweep is not None
    assert sweep["pool_price"] == 14.0
    assert sweep["direction"] == "bullish"


def test_sweep_rows_can_be_queried():
    db = _make_sqlite_session()
    saved = upsert_liquidity_sweeps(
        db,
        [
            {
                "code": "600001",
                "name": "测试",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2024-02-10",
                "direction": "bullish",
                "direction_label": "看涨扫单",
                "pool_side": "sell_side",
                "pool_kind": "equal_lows",
                "pool_price": 14.0,
                "pool_date": "2024-02-06",
                "wick": 13.4,
                "close": 14.5,
                "penetration_pct": 4.2,
                "price_adjust": "qfq",
                "detail": {"sweep": {"pool_price": 14.0}},
            }
        ],
    )
    db.commit()
    assert saved == 1
    data = query_liquidity_sweeps(db, trade_date="2024-02-10", market_type="CN", period="daily")
    assert data["total"] == 1
    assert data["items"][0]["code"] == "600001"
    assert data["items"][0]["pool_kind"] == "equal_lows"
    assert data["summary"]["bullish"] == 1


def test_pool_list_defaults_to_all_symbols_and_pages():
    """不填代码时按代码顺序分页，缺省覆盖当日全部标的。"""
    db = _make_sqlite_session()
    start = date(2024, 6, 1)
    asof = (start + timedelta(days=39)).isoformat()
    for code, name, bump in (("000001", "平安", 0.0), ("000002", "万科", 1.0), ("600519", "茅台", 2.0)):
        for i in range(40):
            px = 10.0 + bump + (i % 5) * 0.4
            db.execute(
                text(
                    """
                    INSERT INTO historical_quotes
                    (code, date, open, high, low, close, volume, name)
                    VALUES (:code, :date, :px, :high, :low, :px, 1000, :name)
                    """
                ),
                {
                    "code": code,
                    "date": (start + timedelta(days=i)).isoformat(),
                    "px": px,
                    "high": px + 0.3,
                    "low": px - 0.3,
                    "name": name,
                },
            )
    db.commit()

    page1 = list_liquidity_boards(
        db, asof=asof, market_type="CN", period="daily", page=1, page_size=2
    )
    assert page1["ok"] is True
    assert page1["mode"] == "list"
    assert page1["total"] == 3
    assert [item["code"] for item in page1["items"]] == ["000001", "000002"]
    assert page1["items"][0]["name"] == "平安"
    assert "answers" not in page1["items"][0]
    assert isinstance(page1["items"][0]["pools"], list)

    page2 = list_liquidity_boards(
        db, asof=asof, market_type="CN", period="daily", page=2, page_size=2
    )
    assert [item["code"] for item in page2["items"]] == ["600519"]
    assert page2["total"] == 3
