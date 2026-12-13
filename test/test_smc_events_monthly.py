# -*- coding: utf-8 -*-
"""SMC 月线事件：月末交易日标签、已收盘月、批算与节点注册。"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List

from backend_core.analysis.market_structure import aggregate_daily_to_monthly
from backend_core.analysis.smc_events.batch_engine import (
    compute_smc_events_for_date,
    evaluate_single_stock_smc_event,
)
from backend_core.analysis.smc_events.monthly_support import (
    daily_bars_to_monthly_for_smc,
    is_month_closed,
    list_closed_month_ends_in_range,
    resolve_smc_monthly_target_month_end,
)
from backend_core.analysis.smc_events.storage import query_smc_events, upsert_smc_events
from backend_core.data_collectors.workflow.node_registry import get_node
import importlib.util
from pathlib import Path

_batch_path = Path(__file__).resolve().with_name("test_smc_events_batch.py")
_batch_spec = importlib.util.spec_from_file_location("smc_events_batch_helpers", _batch_path)
_batch = importlib.util.module_from_spec(_batch_spec)
assert _batch_spec and _batch_spec.loader
_batch_spec.loader.exec_module(_batch)
_make_breakout_bars = _batch._make_breakout_bars
_make_sqlite_session = _batch._make_sqlite_session


def _seed_quotes(db, code: str, bars: List[Dict[str, Any]], name: str = "测试股") -> None:
    from sqlalchemy import text

    for b in bars:
        db.execute(
            text(
                """
                INSERT INTO historical_quotes(code, date, open, high, low, close, volume, name)
                VALUES (:code, :date, :open, :high, :low, :close, :volume, :name)
                """
            ),
            {
                "code": code,
                "date": b["date"],
                "open": b["open"],
                "high": b["high"],
                "low": b["low"],
                "close": b["close"],
                "volume": b.get("volume"),
                "name": name,
            },
        )
    db.commit()


def test_aggregate_daily_to_monthly_uses_last_trading_day():
    bars = [
        {"date": "2024-01-02", "open": 10, "high": 10.2, "low": 9.9, "close": 10.1, "volume": 100},
        {"date": "2024-01-15", "open": 10.1, "high": 10.5, "low": 10.0, "close": 10.4, "volume": 120},
        {"date": "2024-01-31", "open": 10.4, "high": 10.6, "low": 10.3, "close": 10.5, "volume": 130},
        {"date": "2024-02-01", "open": 10.5, "high": 10.7, "low": 10.4, "close": 10.6, "volume": 140},
    ]
    monthly = aggregate_daily_to_monthly(bars)
    assert len(monthly) == 2
    assert monthly[0]["date"] == "2024-01-31"
    assert monthly[0]["open"] == 10
    assert monthly[0]["close"] == 10.5
    assert monthly[0]["high"] == 10.6
    assert monthly[1]["date"] == "2024-02-01"


def test_list_closed_month_ends_skips_open_month():
    # 2024-03 交易日到 03-15；as_of 月中则三月未收盘
    trade_dates = [
        "2024-02-01",
        "2024-02-29",
        "2024-03-01",
        "2024-03-08",
        "2024-03-15",
        "2024-03-29",
    ]
    mid = list_closed_month_ends_in_range(
        "2024-02-01",
        "2024-03-29",
        trade_dates,
        as_of="2024-03-15",
    )
    assert "2024-02-29" in mid
    assert "2024-03-29" not in mid
    assert "2024-03-15" not in mid

    closed = list_closed_month_ends_in_range(
        "2024-02-01",
        "2024-03-29",
        trade_dates,
        as_of="2024-03-29",
    )
    assert "2024-03-29" in closed


def test_resolve_smc_monthly_target_month_end():
    trade_dates = [
        "2024-01-31",
        "2024-02-29",
        "2024-03-01",
        "2024-03-15",
        "2024-03-29",
    ]
    assert resolve_smc_monthly_target_month_end("2024-03-15", trade_dates) == "2024-02-29"
    assert resolve_smc_monthly_target_month_end("2024-03-29", trade_dates) == "2024-03-29"
    assert is_month_closed("2024-03-29", "2024-03-15", set(trade_dates)) is False


def test_monthly_month_end_holiday_closes_on_last_trading_day():
    """自然月末落在节假日：最后一个交易日收盘即判断该月。"""
    trade_dates = ["2024-12-31", "2025-01-02", "2025-01-24", "2025-01-27"]
    holidays = ["2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31"]
    assert is_month_closed("2025-01-27", "2025-01-27", set(trade_dates)) is False
    assert (
        is_month_closed("2025-01-27", "2025-01-27", set(trade_dates), holidays=holidays)
        is True
    )
    assert resolve_smc_monthly_target_month_end("2025-01-27", trade_dates) == "2024-12-31"
    assert (
        resolve_smc_monthly_target_month_end("2025-01-27", trade_dates, holidays=holidays)
        == "2025-01-27"
    )
    # 还没到该月最后一个交易日
    assert (
        resolve_smc_monthly_target_month_end("2025-01-24", trade_dates, holidays=holidays)
        == "2024-12-31"
    )
    closed = list_closed_month_ends_in_range(
        "2025-01-01",
        "2025-01-27",
        trade_dates,
        as_of="2025-01-27",
        holidays=holidays,
    )
    assert closed == ["2025-01-27"]


def test_monthly_nodes_registered():
    for key in (
        "smc_events_monthly_cn",
        "smc_events_monthly_cn_idx",
        "smc_events_monthly_cn_board",
    ):
        node = get_node(key)
        assert node is not None
        assert "月" in node.name


def test_monthly_batch_coexists_with_daily():
    db = _make_sqlite_session()
    start = date(2020, 1, 2)
    bars = _make_breakout_bars(start, n_days=800, break_on_last=True, direction="bullish")
    last_d = bars[-1]["date"]
    asof_me = resolve_smc_monthly_target_month_end(last_d, [b["date"] for b in bars])
    assert asof_me is not None

    _seed_quotes(db, "600000", bars)

    monthly_all = daily_bars_to_monthly_for_smc(bars, through_month_end=asof_me)
    assert monthly_all
    assert str(monthly_all[-1]["date"])[:10] == asof_me

    rec, status = evaluate_single_stock_smc_event(
        "600000",
        "测试股",
        bars,
        None,
        asof_me,
        market_type="CN",
        period="monthly",
    )
    # 可能 hit 或 none，但不应 skip（样本足够）
    assert status in ("hit", "none")

    out = compute_smc_events_for_date(
        db,
        trade_date=asof_me,
        market_type="CN",
        period="monthly",
        stock_codes=["600000"],
        workers=1,
        persist=True,
    )
    assert out["ok"] is True
    assert out["trade_date"] == asof_me
    assert out["period"] == "monthly"

    upsert_smc_events(
        db,
        [
            {
                "code": "600000",
                "name": "测试股",
                "market_type": "CN",
                "period": "daily",
                "trade_date": asof_me,
                "event_type": "bos",
                "direction": "bullish",
                "event_key": "bos_bullish",
                "event_key_label": "看涨结构延续",
                "level": 1.0,
                "level_date": asof_me,
                "close": 1.1,
                "excess_pct": 1.0,
                "buffer_mult": 1.005,
                "atr": 0.1,
                "trend": "uptrend",
                "trend_label": "上升趋势",
                "structure_bias": "bullish",
                "structure_bias_label": "多头",
                "price_adjust": "none",
                "active_ob_count": 0,
                "open_fvg_count": 0,
                "nearest_ob_direction": None,
                "nearest_ob_low": None,
                "nearest_ob_high": None,
                "nearest_fvg_direction": None,
                "nearest_fvg_low": None,
                "nearest_fvg_high": None,
                "smc_summary": "daily stub",
                "detail": {},
            }
        ],
    )
    db.commit()

    daily_q = query_smc_events(
        db, trade_date=asof_me, market_type="CN", period="daily", page=1, page_size=20
    )
    monthly_q = query_smc_events(
        db, trade_date=asof_me, market_type="CN", period="monthly", page=1, page_size=20
    )
    assert daily_q["total"] == 1
    assert all(i["period"] == "daily" for i in daily_q["items"])
    assert all(i["period"] == "monthly" for i in monthly_q["items"])


def test_reject_unknown_period():
    db = _make_sqlite_session()
    try:
        compute_smc_events_for_date(
            db, trade_date="2024-05-10", market_type="CN", period="yearly"
        )
        assert False, "should raise"
    except ValueError as e:
        assert "period" in str(e)
