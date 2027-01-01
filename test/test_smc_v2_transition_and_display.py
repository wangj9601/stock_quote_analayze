# -*- coding: utf-8 -*-
"""阶段 1（管理端结构依据透出）与阶段 2（v2 趋势转换 / 受保护位 / 相对 ZigZag 可选开关）单测。"""

from __future__ import annotations

from datetime import date, timedelta

from backend_core.analysis.market_structure import _trend_from_labels
from backend_core.analysis.smc_engine import _break_context_bias, detect_structure_events
from backend_core.analysis.smc_events.storage import _extract_structure_context
from backend_core.analysis.swing_zigzag import zigzag_from_fractals


def test_storage_extract_structure_context_filters_unconfirmed_tail():
    ctx = _extract_structure_context(
        trend_meta={"reason": "bull_pair_after_bear"},
        points=[
            {"index": 10, "date": "2026-05-01", "kind": "high", "structure": "LH"},
            {"index": 20, "date": "2026-05-11", "kind": "low", "structure": "LL"},
            {"index": 30, "date": "2026-05-21", "kind": "high", "structure": "HH"},
            {"index": 40, "date": "2026-06-03", "kind": "low", "structure": "HL"},
            # 末端当日极值：index=50，bar_index=50，未完成右侧 2 根确认，应被过滤
            {"index": 50, "date": "2026-06-23", "kind": "high", "structure": "HH"},
        ],
        last_event={"bar_index": 50, "structure_bias": "bearish", "is_internal": False},
        params={"confirm_right": 2},
        trade_date="2026-06-23",
    )
    assert ctx["trend_reason"] == "bull_pair_after_bear"
    assert ctx["trend_reason_label"] == "空转多转换"
    assert ctx["confirmed_structure_chain"] == "LH→LL→HH→HL"
    assert ctx["break_context_bias"] == "bearish"
    assert ctx["break_context_bias_label"] == "看跌"
    assert ctx["is_internal"] is False


def test_forbid_count_override_latest_ll_blocks_uptrend():
    # 近 8 点中 HH/HL 计数占优，但最新低点已是 LL
    pts = [
        {"kind": "high", "structure": "HH"},
        {"kind": "low", "structure": "HL"},
        {"kind": "high", "structure": "HH"},
        {"kind": "low", "structure": "HL"},
        {"kind": "high", "structure": "HH"},
        {"kind": "low", "structure": "LL"},
    ]
    t_old, m_old = _trend_from_labels(pts, forbid_count_override_latest=False)
    assert t_old == "uptrend"
    assert m_old["reason"] == "hh_hl_count"

    t_new, m_new = _trend_from_labels(
        pts, forbid_count_override_latest=True, split_mixed_legs=True
    )
    assert t_new != "uptrend"
    assert m_new["reason"] == "expanding_range"


def test_split_mixed_legs_expanding_range_is_neutral_bias():
    pts = [
        {"kind": "high", "structure": "LH"},
        {"kind": "low", "structure": "LL"},
        {"kind": "high", "structure": "HH"},
        {"kind": "low", "structure": "LL"},
        {"kind": "high", "structure": "HH"},
        {"kind": "low", "structure": "LL"},
    ]
    trend, meta = _trend_from_labels(
        pts, forbid_count_override_latest=True, split_mixed_legs=True
    )
    assert trend == "transition"
    assert meta["reason"] == "expanding_range"
    # 旧口径会因 bear_cnt > bull_cnt 判成 bearish；新口径严格为 neutral
    assert _break_context_bias(trend, meta, split_mixed_legs=False) == "bearish"
    assert _break_context_bias(trend, meta, split_mixed_legs=True) == "neutral"


def test_zigzag_relative_depth_preserves_early_low_price_swings():
    # 模拟半年翻倍股：早期 10 元附近波动 8%（0.8 元），期末 50 元时绝对 depth=2.0
    pivots = [
        {"index": 0, "kind": "low", "price": 10.0, "date": "2026-01-01"},
        {"index": 5, "kind": "high", "price": 10.8, "date": "2026-01-08"},
        {"index": 10, "kind": "low", "price": 10.1, "date": "2026-01-15"},
        {"index": 20, "kind": "high", "price": 50.0, "date": "2026-02-01"},
    ]
    zz_abs = zigzag_from_fractals(pivots, depth=2.0)
    assert len(zz_abs) == 2  # 10.8 和 10.1 全部被期末绝对价差 2.0 吃掉

    atr_series = [0.2] * 15 + [1.5] * 10
    zz_rel = zigzag_from_fractals(
        pivots, depth=2.0, min_depth_pct=0.025, atr_series=atr_series
    )
    assert len(zz_rel) == 4  # 早期 8% 正常波段被保留


def test_protected_swing_internal_vs_major_choch_and_bos_sequence():
    """验证合成顺序：内部高点 -> is_internal=True；首次越过受保护位 -> CHOCH；兑现后再破新高 -> BOS。"""
    base_d = date(2026, 5, 1)
    # 构造结构：
    # idx=2 high=55.0 (受保护高点，制造 idx=6 LL=35.0)
    # idx=6 low=35.0 (LL)
    # idx=10 high=50.0 (LH，内部小高点 < 55.0)
    # idx=14 low=42.0 (HL)
    # idx=18 high=57.0 (HH，但收盘未过 55.0)
    # idx=22 low=46.0 (HL -> 形成 bull_pair_after_bear)
    # idx=28 high=66.0 (HH)
    labeled = [
        {"index": 0, "kind": "low", "price": 45.0, "date": (base_d + timedelta(days=0)).isoformat(), "structure": "—"},
        {"index": 2, "kind": "high", "price": 55.0, "date": (base_d + timedelta(days=2)).isoformat(), "structure": "LH"},
        {"index": 6, "kind": "low", "price": 35.0, "date": (base_d + timedelta(days=6)).isoformat(), "structure": "LL"},
        {"index": 10, "kind": "high", "price": 50.0, "date": (base_d + timedelta(days=10)).isoformat(), "structure": "LH"},
        {"index": 14, "kind": "low", "price": 42.0, "date": (base_d + timedelta(days=14)).isoformat(), "structure": "HL"},
        {"index": 18, "kind": "high", "price": 57.0, "date": (base_d + timedelta(days=18)).isoformat(), "structure": "HH"},
        {"index": 22, "kind": "low", "price": 46.0, "date": (base_d + timedelta(days=22)).isoformat(), "structure": "HL"},
        {"index": 28, "kind": "high", "price": 66.0, "date": (base_d + timedelta(days=28)).isoformat(), "structure": "HH"},
    ]
    ohlc = [
        {
            "index": i,
            "date": (base_d + timedelta(days=i)).isoformat(),
            "open": 48.0,
            "high": 49.0,
            "low": 47.0,
            "close": 48.0,
        }
        for i in range(34)
    ]
    # idx=13：收盘 52.0 破内部高点 50.0，但未过受保护高点 55.0 -> is_internal=True
    ohlc[13]["close"] = 52.0
    ohlc[13]["high"] = 52.5
    # idx=25：HL(22)已确认，结构为 bull_pair_after_bear，首次收盘 62.0 同时越过 55.0 与 57.0 -> is_internal=False, choch_bullish
    ohlc[25]["close"] = 62.0
    ohlc[25]["high"] = 63.0
    # idx=31：HH(28)=66.0 已确认，主结构看涨已兑现，收盘 70.0 再破 66.0 -> is_internal=False, bos_bullish
    ohlc[31]["close"] = 70.0
    ohlc[31]["high"] = 71.0

    events = detect_structure_events(
        ohlc,
        labeled,
        confirm_right=2,
        atr=None,
        forbid_count_override_latest=True,
        split_mixed_legs=True,
        protected_swing_mode=True,
    )
    by_idx = {e["bar_index"]: e for e in events}
    assert 13 in by_idx
    assert by_idx[13]["is_internal"] is True
    assert by_idx[13]["protected_level"] == 55.0

    assert 25 in by_idx
    assert by_idx[25]["is_internal"] is False
    assert by_idx[25]["event_key"] == "choch_bullish"

    assert 31 in by_idx
    assert by_idx[31]["is_internal"] is False
    assert by_idx[31]["event_key"] == "bos_bullish"
