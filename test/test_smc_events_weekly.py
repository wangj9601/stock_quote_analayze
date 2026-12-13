# -*- coding: utf-8 -*-
"""SMC 周线事件：聚合周五标签、已收盘周、批算与日线共存。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List

from backend_core.analysis.market_structure import (
    aggregate_daily_to_weekly,
    analyze_market_structure,
)
from backend_core.analysis.smc_events.batch_engine import (
    compute_smc_events_for_date,
    evaluate_single_stock_smc_event,
)
from backend_core.analysis.smc_events.storage import query_smc_events, upsert_smc_events
from backend_core.analysis.smc_events.weekly_support import (
    WEEKLY_LOOKBACK_BARS,
    WEEKLY_MIN_SWING_BARS,
    daily_bars_to_weekly_for_smc,
    list_closed_week_fridays_in_range,
    resolve_smc_weekly_target_friday,
)
from backend_core.analysis.swing_zigzag import DEFAULT_FRACTAL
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


def test_aggregate_daily_to_weekly_friday_label():
    bars = []
    for i, c in enumerate([10, 10.2, 10.1, 10.3, 10.4]):
        bars.append(
            {
                "date": f"2024-01-{1 + i:02d}",
                "open": c,
                "high": c * 1.01,
                "low": c * 0.99,
                "close": c,
                "volume": 1000,
            }
        )
    weekly_m = aggregate_daily_to_weekly(bars, week_label="monday")
    weekly_f = aggregate_daily_to_weekly(bars, week_label="friday")
    assert len(weekly_m) == 1 and len(weekly_f) == 1
    assert weekly_m[0]["date"] == "2024-01-01"
    assert weekly_f[0]["date"] == "2024-01-05"
    assert weekly_f[0]["close"] == weekly_m[0]["close"] == 10.4


def test_list_closed_week_fridays_skips_open_week():
    # 2024-05-06 Mon .. 05-10 Fri；as_of=周三则当周未收盘
    trade_dates = [
        "2024-04-29",
        "2024-04-30",
        "2024-05-06",
        "2024-05-07",
        "2024-05-08",
        "2024-05-09",
        "2024-05-10",
    ]
    # as_of 周三：仅上一周周五 05-03 不在候选交易日推导里——用 04-30 所在周周五 05-03
    closed = list_closed_week_fridays_in_range(
        "2024-04-26",
        "2024-05-10",
        trade_dates,
        as_of="2024-05-08",
    )
    assert "2024-05-10" not in closed
    assert "2024-05-03" in closed

    closed2 = list_closed_week_fridays_in_range(
        "2024-04-26",
        "2024-05-10",
        trade_dates,
        as_of="2024-05-10",
    )
    assert "2024-05-10" in closed2


def test_resolve_smc_weekly_target_friday():
    trade_dates = [
        "2024-05-06",
        "2024-05-07",
        "2024-05-08",
        "2024-05-09",
        "2024-05-10",
    ]
    midweek = resolve_smc_weekly_target_friday("2024-05-08", trade_dates)
    assert midweek is None or midweek < "2024-05-10"
    assert resolve_smc_weekly_target_friday("2024-05-10", trade_dates) == "2024-05-10"
    # 不得把晚于 as_of 的周五当成已收盘
    assert resolve_smc_weekly_target_friday("2024-05-10", trade_dates) <= "2024-05-10"


def test_weekly_friday_holiday_closes_on_last_trading_day():
    """周五休市：周四收盘就判断本周；未登记节假日时仍不提前。"""
    trade_dates = [
        "2024-05-03",
        "2024-05-06",
        "2024-05-07",
        "2024-05-08",
        "2024-05-09",
    ]
    holidays = ["2024-05-10"]
    assert resolve_smc_weekly_target_friday("2024-05-09", trade_dates) == "2024-05-03"
    assert (
        resolve_smc_weekly_target_friday("2024-05-09", trade_dates, holidays=holidays)
        == "2024-05-10"
    )
    # 周四还要交易时，周三不能把本周当成已收盘
    assert (
        resolve_smc_weekly_target_friday("2024-05-08", trade_dates, holidays=holidays)
        == "2024-05-03"
    )

    both = ["2024-05-09", "2024-05-10"]
    through_wed = [d for d in trade_dates if d <= "2024-05-08"]
    assert (
        resolve_smc_weekly_target_friday("2024-05-08", through_wed, holidays=both)
        == "2024-05-10"
    )
    assert (
        resolve_smc_weekly_target_friday("2024-05-07", through_wed, holidays=both)
        == "2024-05-03"
    )

    # 跨年：2026-12-31 周四，2027-01-01 周五休市
    year_end = ["2026-12-25", "2026-12-30", "2026-12-31"]
    assert (
        resolve_smc_weekly_target_friday(
            "2026-12-31", year_end, holidays=["2027-01-01"]
        )
        == "2027-01-01"
    )
    assert (
        resolve_smc_weekly_target_friday(
            "2026-12-30", year_end, holidays=["2027-01-01"]
        )
        == "2026-12-25"
    )

    closed = list_closed_week_fridays_in_range(
        "2024-05-06",
        "2024-05-09",
        trade_dates,
        as_of="2024-05-09",
        holidays=holidays,
    )
    assert "2024-05-10" in closed

    bars = []
    for i, c in enumerate([10, 10.2, 10.1, 10.3]):
        bars.append(
            {
                "date": f"2024-05-{6 + i:02d}",
                "open": c,
                "high": c + 0.2,
                "low": c - 0.2,
                "close": c,
                "volume": 1000,
            }
        )
    weekly = daily_bars_to_weekly_for_smc(bars, through_friday="2024-05-10")
    assert weekly[-1]["date"] == "2024-05-10"
    assert weekly[-1]["close"] == 10.3


def test_weekly_nodes_registered():
    for key in (
        "smc_events_weekly_cn",
        "smc_events_weekly_cn_idx",
        "smc_events_weekly_cn_board",
    ):
        node = get_node(key)
        assert node is not None
        assert "周" in node.name


def test_weekly_batch_matches_live_analyze_and_coexists_with_daily():
    """周线批算与分析页周线现算金标一致；同 code 同周五可与日线共存。"""
    db = _make_sqlite_session()
    # 足够长的日线，末周制造破位
    start = date(2023, 1, 2)
    bars = _make_breakout_bars(start, n_days=260, break_on_last=True, direction="bullish")
    last_d = bars[-1]["date"]
    asof_fri = resolve_smc_weekly_target_friday(last_d, [b["date"] for b in bars])
    assert asof_fri is not None

    _seed_quotes(db, "600000", bars)

    # 现算：取最近一次事件所在周五作为金标周
    weekly_all = daily_bars_to_weekly_for_smc(bars, through_friday=asof_fri)
    ms = analyze_market_structure(
        weekly_all,
        max_bars=WEEKLY_LOOKBACK_BARS,
        fractal_left=DEFAULT_FRACTAL,
        fractal_right=DEFAULT_FRACTAL,
        min_swing_bars=WEEKLY_MIN_SWING_BARS,
        max_points=12,
        period="weekly",
    )
    assert ms.get("ok") is True
    le = (ms.get("smc") or {}).get("last_event")
    assert le is not None
    fri = str(le.get("bar_date") or "")[:10]
    assert fri

    # 单股 evaluate：与现算同周命中
    rec, status = evaluate_single_stock_smc_event(
        "600000",
        "测试股",
        bars,
        None,
        fri,
        market_type="CN",
        period="weekly",
    )
    assert status == "hit"
    assert rec is not None
    assert rec["period"] == "weekly"
    assert rec["trade_date"] == fri
    assert rec["event_key"] == le.get("event_key")

    # 指定该周五落库
    out = compute_smc_events_for_date(
        db,
        trade_date=fri,
        market_type="CN",
        period="weekly",
        stock_codes=["600000"],
        workers=1,
        persist=True,
    )
    assert out["ok"] is True
    assert out["trade_date"] == fri
    assert out["hit_count"] >= 1

    # 同周五写入一条日线假数据，验证 period 隔离查询
    upsert_smc_events(
        db,
        [
            {
                "code": "600000",
                "name": "测试股",
                "market_type": "CN",
                "period": "daily",
                "trade_date": fri,
                "event_type": "bos",
                "direction": "bullish",
                "event_key": "bos_bullish",
                "event_key_label": "看涨结构延续",
                "level": 1.0,
                "level_date": fri,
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
        db, trade_date=fri, market_type="CN", period="daily", page=1, page_size=20
    )
    weekly_q = query_smc_events(
        db, trade_date=fri, market_type="CN", period="weekly", page=1, page_size=20
    )
    assert daily_q["total"] == 1
    assert weekly_q["total"] >= 1
    assert all(i["period"] == "daily" for i in daily_q["items"])
    assert all(i["period"] == "weekly" for i in weekly_q["items"])


def test_reject_unknown_period():
    db = _make_sqlite_session()
    try:
        compute_smc_events_for_date(
            db, trade_date="2024-05-10", market_type="CN", period="yearly"
        )
        assert False, "should raise"
    except ValueError as e:
        assert "period" in str(e)
