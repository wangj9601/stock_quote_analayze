# -*- coding: utf-8 -*-
"""SMC 引擎单测：CHOCH/BOS、OB、FVG。"""

from __future__ import annotations

from datetime import date, timedelta

from backend_core.analysis.smc_engine import (
    REMOTE_DISTANCE_PCT,
    analyze_smc,
    break_buffer_pct,
    detect_fvgs,
    detect_order_blocks,
    detect_structure_events,
    event_key_zh,
    merge_fvgs,
    merge_order_blocks,
    parse_ohlc_bars,
    structure_bias_meta,
    trend_to_structure_bias,
)


def _bar(d: date, o: float, h: float, l: float, c: float) -> dict:
    return {
        "date": d.isoformat(),
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": 1000.0,
    }


def test_trend_to_structure_bias():
    assert trend_to_structure_bias("uptrend") == "bullish"
    assert trend_to_structure_bias("downtrend") == "bearish"
    assert trend_to_structure_bias("range") == "neutral"


def test_structure_bias_meta_clarifies_hh_hl_basis():
    meta = structure_bias_meta("bearish")
    assert meta["structure_bias"] == "bearish"
    assert meta["structure_bias_label"] == "看跌"
    assert meta["structure_bias_basis"] == "hh_hl_trend"
    assert "HH/HL" in meta["structure_bias_note"]
    assert "CHOCH" in meta["structure_bias_note"]


def test_choch_bullish_after_downtrend_labels():
    """空头语境（LH/LL）下收盘上破摆动高 → CHOCH bullish。"""
    base = date(2024, 1, 2)
    bars = []
    # 先构造下行：从 20 降到 10
    price = 20.0
    for i in range(60):
        price -= 0.12
        d = base + timedelta(days=i)
        bars.append(_bar(d, price + 0.05, price + 0.15, price - 0.15, price))
    # 脉冲上破
    for i in range(60, 80):
        price += 0.35
        d = base + timedelta(days=i)
        # 中间插阴线供 OB
        if i == 70:
            bars.append(_bar(d, price + 0.2, price + 0.25, price - 0.3, price - 0.25))
        else:
            bars.append(_bar(d, price - 0.1, price + 0.2, price - 0.2, price))

    labeled = [
        {"index": 10, "kind": "high", "price": 18.0, "date": "2024-01-12", "structure": "—"},
        {"index": 20, "kind": "low", "price": 16.0, "date": "2024-01-22", "structure": "—"},
        {"index": 30, "kind": "high", "price": 17.0, "date": "2024-02-01", "structure": "LH"},
        {"index": 40, "kind": "low", "price": 14.0, "date": "2024-02-11", "structure": "LL"},
        {"index": 50, "kind": "high", "price": 15.5, "date": "2024-02-21", "structure": "LH"},
        {"index": 55, "kind": "low", "price": 12.0, "date": "2024-02-26", "structure": "LL"},
    ]
    # 强制末价远高于最近摆动高 15.5
    bars[-1]["close"] = 16.0
    bars[-1]["high"] = 16.2
    bars[-1]["open"] = 15.8
    bars[-1]["low"] = 15.7

    ohlc = parse_ohlc_bars(bars)
    events = detect_structure_events(ohlc, labeled, confirm_right=2)
    assert events, "应检出结构事件"
    last = events[-1]
    assert last["direction"] == "bullish"
    assert last["type"] == "choch"
    assert last["event_key"] == "choch_bullish"

    obs = detect_order_blocks(ohlc, events)
    assert obs, "CHOCH 后应有看涨 OB"
    assert any(b["direction"] == "bullish" for b in obs)


def test_bos_bullish_in_uptrend():
    """多头语境上破前高 → BOS bullish。"""
    labeled = [
        {"index": 5, "kind": "low", "price": 10.0, "date": "2024-01-06", "structure": "—"},
        {"index": 15, "kind": "high", "price": 12.0, "date": "2024-01-16", "structure": "—"},
        {"index": 25, "kind": "low", "price": 10.5, "date": "2024-01-26", "structure": "HL"},
        {"index": 35, "kind": "high", "price": 13.0, "date": "2024-02-05", "structure": "HH"},
        {"index": 45, "kind": "low", "price": 11.0, "date": "2024-02-15", "structure": "HL"},
        {"index": 55, "kind": "high", "price": 14.0, "date": "2024-02-25", "structure": "HH"},
    ]
    base = date(2024, 1, 2)
    bars = []
    for i in range(70):
        lvl = 10.0 + i * 0.08
        d = base + timedelta(days=i)
        bars.append(_bar(d, lvl - 0.05, lvl + 0.1, lvl - 0.1, lvl))
    bars[-1]["close"] = 14.2
    bars[-1]["high"] = 14.3
    bars[-1]["open"] = 14.0
    bars[-1]["low"] = 13.9

    ohlc = parse_ohlc_bars(bars)
    events = detect_structure_events(ohlc, labeled, confirm_right=2)
    assert events
    last = events[-1]
    assert last["direction"] == "bullish"
    assert last["type"] == "bos"
    assert last["event_key"] == "bos_bullish"


def test_fvg_open_then_filled():
    base = date(2024, 1, 2)
    bars = [
        _bar(base, 10, 10.2, 9.8, 10.0),
        _bar(base + timedelta(days=1), 10.1, 10.3, 10.0, 10.2),
        # 看涨 FVG：bar0.high=10.2 < bar2.low=11.0
        _bar(base + timedelta(days=2), 11.0, 11.5, 11.0, 11.4),
        _bar(base + timedelta(days=3), 11.3, 11.6, 11.2, 11.5),
        # 回填并向下穿越
        _bar(base + timedelta(days=4), 11.0, 11.1, 9.5, 9.6),
    ]
    ohlc = parse_ohlc_bars(bars)
    # 只用前 4 根 → open/partial
    fvgs_open = detect_fvgs(ohlc[:4], atr=1.0, min_pct=0.001, atr_mult=0.01)
    bull = [f for f in fvgs_open if f["direction"] == "bullish"]
    assert bull
    assert bull[0]["status"] in ("open", "partial")

    fvgs_all = detect_fvgs(ohlc, atr=1.0, min_pct=0.001, atr_mult=0.01)
    bull2 = [f for f in fvgs_all if f["direction"] == "bullish"]
    assert bull2
    assert bull2[0]["status"] == "filled"


def test_fvg_small_gap_filtered():
    base = date(2024, 1, 2)
    bars = [
        _bar(base, 10, 10.10, 9.9, 10.0),
        _bar(base + timedelta(days=1), 10.0, 10.12, 9.95, 10.05),
        # 极小缺口 10.10 → 10.12
        _bar(base + timedelta(days=2), 10.12, 10.2, 10.12, 10.18),
    ]
    ohlc = parse_ohlc_bars(bars)
    fvgs = detect_fvgs(ohlc, atr=1.0, atr_mult=0.15, min_pct=0.003)
    assert fvgs == []


def test_analyze_smc_keys():
    base = date(2024, 1, 2)
    bars = []
    price = 10.0
    for i in range(100):
        wave = i % 20
        if wave < 8:
            price -= 0.05
        else:
            price += 0.12
        level = price + i * 0.01
        bars.append(
            _bar(base + timedelta(days=i), level - 0.05, level + 0.1, level - 0.1, level)
        )
    labeled = [
        {"index": 10, "kind": "low", "price": 10.0, "date": "2024-01-12", "structure": "—"},
        {"index": 20, "kind": "high", "price": 12.0, "date": "2024-01-22", "structure": "—"},
        {"index": 30, "kind": "low", "price": 10.5, "date": "2024-02-01", "structure": "HL"},
        {"index": 40, "kind": "high", "price": 13.0, "date": "2024-02-11", "structure": "HH"},
        {"index": 50, "kind": "low", "price": 11.0, "date": "2024-02-21", "structure": "HL"},
        {"index": 60, "kind": "high", "price": 14.0, "date": "2024-03-02", "structure": "HH"},
    ]
    smc = analyze_smc(bars, labeled)
    assert smc["ok"] is True
    assert "events" in smc
    assert "order_blocks" in smc
    assert "fvgs" in smc
    assert "summary" in smc
    assert "price_action" in smc
    assert "answers" in smc["price_action"]
    assert smc["structure_bias"] in ("bullish", "bearish", "neutral")
    assert smc["structure_bias_basis"] == "hh_hl_trend"
    assert smc["structure_bias_label"] in ("看涨", "看跌", "中性")
    assert smc["params"]["zone_merge_ratio"] > 0
    assert smc["params"]["remote_distance_pct"] == REMOTE_DISTANCE_PCT
    for z in (smc["order_blocks"] or []) + (smc["fvgs"] or []):
        assert z.get("relevance") in ("near", "remote")


def test_merge_order_blocks_overlapping_same_direction():
    """同向且重叠比例达标的 OB 合并为一条带（真实面板口径：11.69–12.06 与 11.81–12.14）。"""
    blocks = [
        {
            "direction": "bearish",
            "low": 11.69,
            "high": 12.06,
            "mid": 11.875,
            "status": "active",
            "source_event": "bos_bearish",
            "bar_date": "2026-08-19",
            "bar_index": 30,
        },
        {
            "direction": "bearish",
            "low": 11.81,
            "high": 12.14,
            "mid": 11.975,
            "status": "active",
            "source_event": "structure_shift_unconfirmed",
            "bar_date": "2026-06-03",
            "bar_index": 10,
        },
        {
            "direction": "bearish",
            "low": 13.50,
            "high": 14.07,
            "mid": 13.785,
            "status": "active",
            "source_event": "bos_bearish",
            "bar_date": "2026-06-01",
            "bar_index": 8,
        },
        {
            "direction": "bullish",
            "low": 11.90,
            "high": 12.20,
            "mid": 12.05,
            "status": "active",
            "source_event": "choch_bullish",
            "bar_date": "2026-05-20",
            "bar_index": 5,
        },
    ]
    out = merge_order_blocks(blocks, last_close=10.35)
    assert len(out) == 3, "两条重叠看跌 OB 应并成一条；反向与不重叠者保留"
    merged = [b for b in out if b["direction"] == "bearish" and b.get("merged_count")]
    assert len(merged) == 1
    m = merged[0]
    assert (m["low"], m["high"]) == (11.69, 12.14)
    assert m["merged_count"] == 2
    assert m["status"] == "active", "任一 active 则合并结果为 active"
    assert m["bar_date"] == "2026-08-19", "保留最近一条的描述字段"
    assert m["source_event"] == "bos_bearish", "choch > bos > unconfirmed"
    assert m["merged_from"] == [[11.69, 12.06], [11.81, 12.14]]
    assert m["mid"] == 11.91
    assert m["distance_pct"] is not None


def test_merge_order_blocks_low_overlap_kept_separate():
    """轻触但不重叠（34.54–36.27 与 36.00–37.36，重叠比例约 0.20）不应合并。"""
    blocks = [
        {"direction": "bearish", "low": 34.54, "high": 36.27, "status": "active", "bar_date": "2026-10-12"},
        {"direction": "bearish", "low": 36.00, "high": 37.36, "status": "active", "bar_date": "2026-08-27"},
    ]
    out = merge_order_blocks(blocks)
    assert len(out) == 2
    assert all(not b.get("merged_count") for b in out)


def test_merge_fvgs_prefers_open_status():
    """看跌 FVG 30.10–30.86 / 30.15–31.51 合并成 30.10–31.51，状态取 open。"""
    fvgs = [
        {
            "direction": "bearish",
            "low": 30.10,
            "high": 30.86,
            "height": 0.76,
            "status": "open",
            "start_date": "2026-10-16",
            "end_date": "2026-10-18",
            "bar_index": 60,
        },
        {
            "direction": "bearish",
            "low": 30.15,
            "high": 31.51,
            "height": 1.36,
            "status": "partial",
            "start_date": "2026-10-13",
            "end_date": "2026-10-15",
            "bar_index": 57,
        },
        {
            "direction": "bullish",
            "low": 27.58,
            "high": 28.13,
            "height": 0.55,
            "status": "open",
            "start_date": "2026-11-04",
            "end_date": "2026-11-06",
            "bar_index": 88,
        },
    ]
    out = merge_fvgs(fvgs)
    assert len(out) == 2
    merged = [f for f in out if f.get("merged_count")]
    assert len(merged) == 1
    m = merged[0]
    assert (m["low"], m["high"]) == (30.10, 31.51)
    assert m["status"] == "open"
    assert m["start_date"] == "2026-10-13"
    assert m["end_date"] == "2026-10-18"
    assert m["height"] == 1.41


def test_merge_can_be_disabled():
    """zone_merge_ratio > 1.0 时不合并。"""
    blocks = [
        {"direction": "bearish", "low": 11.69, "high": 12.06, "status": "active", "bar_date": "2026-08-19"},
        {"direction": "bearish", "low": 11.81, "high": 12.14, "status": "active", "bar_date": "2026-06-03"},
    ]
    assert len(merge_order_blocks(blocks, min_overlap_ratio=1.01)) == 2


def test_analyze_smc_marks_remote_relevance():
    """远离现价的 OB 标 remote，且排序上 near 优先。"""
    from backend_core.analysis.smc_engine import _apply_zone_relevance, _sort_zones_near_first

    zones = [
        {"low": 50.0, "high": 52.0, "mid": 51.0, "bar_date": "2026-06-01", "bar_index": 1},
        {"low": 27.0, "high": 28.0, "mid": 27.5, "bar_date": "2026-11-01", "bar_index": 2},
    ]
    _apply_zone_relevance(zones, last_close=28.64, remote_pct=20.0)
    assert zones[0]["relevance"] == "remote"
    assert zones[1]["relevance"] == "near"
    ordered = _sort_zones_near_first(zones)
    assert ordered[0]["relevance"] == "near"
    assert ordered[1]["relevance"] == "remote"


def test_order_blocks_and_fvgs_sorted_by_date_desc():
    """OB/FVG 对外列表按日期新→旧。"""
    from backend_core.analysis.smc_engine import detect_fvgs, detect_order_blocks, parse_ohlc_bars

    base = date(2024, 1, 2)
    bars = []
    for i in range(80):
        lvl = 10.0 + (i % 7) * 0.3
        bars.append(_bar(base + timedelta(days=i), lvl, lvl + 0.5, lvl - 0.4, lvl + 0.1))
    # 人为放大缺口便于检出 FVG
    bars[20] = _bar(base + timedelta(days=20), 10, 10.1, 9.9, 10.0)
    bars[21] = _bar(base + timedelta(days=21), 10.2, 10.3, 10.1, 10.2)
    bars[22] = _bar(base + timedelta(days=22), 11.5, 11.8, 11.4, 11.6)
    bars[40] = _bar(base + timedelta(days=40), 12, 12.1, 11.9, 12.0)
    bars[41] = _bar(base + timedelta(days=41), 12.0, 12.2, 11.95, 12.1)
    bars[42] = _bar(base + timedelta(days=42), 13.5, 13.8, 13.4, 13.6)

    ohlc = parse_ohlc_bars(bars)
    events = [
        {
            "type": "bos",
            "direction": "bullish",
            "event_key": "bos_bullish",
            "bar_index": 30,
            "bar_date": "2024-02-01",
            "leg_start_index": 10,
        },
        {
            "type": "bos",
            "direction": "bullish",
            "event_key": "bos_bullish",
            "bar_index": 55,
            "bar_date": "2024-02-26",
            "leg_start_index": 40,
        },
        {
            "type": "choch",
            "direction": "bearish",
            "event_key": "choch_bearish",
            "bar_index": 70,
            "bar_date": "2024-03-12",
            "leg_start_index": 60,
        },
    ]
    obs = detect_order_blocks(ohlc, events, max_blocks=6)
    assert obs
    dates = [str(b.get("bar_date") or "") for b in obs]
    assert dates == sorted(dates, reverse=True)

    fvgs = detect_fvgs(ohlc, atr=1.0, min_pct=0.001, atr_mult=0.01, max_fvgs=8)
    assert fvgs
    fvg_dates = [str(f.get("end_date") or "") for f in fvgs]
    assert fvg_dates == sorted(fvg_dates, reverse=True)


def test_atr_buffer_filters_noise_break():
    """ATR 约 5.2% 时，只高出摆动高 0.65% 不算有效上破。"""
    pct = break_buffer_pct(27.76, 27.76 * 0.052)
    assert abs(pct - max(0.005, 0.3 * 0.052)) < 1e-9
    assert event_key_zh("structure_shift_unconfirmed") == "结构位移未确认"

    base = date(2024, 6, 1)
    bars = []
    for i in range(10):
        px = 28.0
        bars.append(_bar(base + timedelta(days=i), px, px + 0.2, px - 0.2, px))
    bars[-1]["close"] = 27.94
    bars[-1]["high"] = 28.0
    labeled = [
        {"index": 1, "kind": "low", "price": 26.0, "date": "2024-06-02", "structure": "LL"},
        {"index": 3, "kind": "high", "price": 27.76, "date": "2024-06-04", "structure": "LH"},
        {"index": 5, "kind": "low", "price": 26.5, "date": "2024-06-06", "structure": "LL"},
    ]
    ohlc = parse_ohlc_bars(bars)
    atr = 27.76 * 0.052
    noisy = detect_structure_events(ohlc, labeled, confirm_right=0, atr=atr)
    assert not any(e.get("direction") == "bullish" for e in noisy)
    plain = detect_structure_events(ohlc, labeled, confirm_right=0)
    assert any(e.get("direction") == "bullish" for e in plain)


def _chain_bars(last_leg):
    """空头摆动后，在 index 40 扫等低，其后走势由 last_leg 决定。"""
    base = date(2024, 1, 1)
    bars = []
    for i in range(40):
        bars.append(_bar(base + timedelta(days=i), 16.0, 16.15, 15.85, 16.0))
    for i, leg in enumerate(last_leg):
        o, h, l, c = leg
        bars.append(_bar(base + timedelta(days=40 + i), o, h, l, c))
    labeled = [
        {"index": 6, "kind": "high", "price": 19.0, "date": "2024-01-07", "structure": "—"},
        {"index": 12, "kind": "low", "price": 15.2, "date": "2024-01-13", "structure": "—"},
        {"index": 18, "kind": "high", "price": 17.5, "date": "2024-01-19", "structure": "LH"},
        {"index": 24, "kind": "low", "price": 14.05, "date": "2024-01-25", "structure": "LL"},
        {"index": 30, "kind": "high", "price": 16.4, "date": "2024-01-31", "structure": "LH"},
        {"index": 36, "kind": "low", "price": 14.0, "date": "2024-02-06", "structure": "LL"},
    ]
    return bars, labeled


def _answers(last_leg):
    bars, labeled = _chain_bars(last_leg)
    smc = analyze_smc(bars, labeled, confirm_right=2, atr=0.5)
    assert smc["ok"] is True
    return smc["price_action"]["answers"]


def test_sweep_chain_answers_imbalance_choch_retest_and_target():
    """扫等低 → 看涨 FVG → CHOCH → 离开后再回踩守住 → 上方未扫高点。"""
    answers = _answers(
        [
            (14.4, 14.8, 13.4, 14.5),  # 40 扫 14.00
            (14.6, 15.3, 14.5, 15.1),  # 41
            (15.4, 17.2, 15.7, 17.0),  # 42 缺口 + CHOCH
            (16.4, 16.8, 16.2, 16.6),  # 43 离开缺口
            (16.5, 16.7, 16.3, 16.5),  # 44
            (16.2, 16.3, 15.2, 15.9),  # 45 回到缺口且守住
        ]
    )
    assert answers["imbalance_after_sweep"]["value"] == "yes"
    assert "等低点" in answers["imbalance_after_sweep"]["text"]
    assert answers["structure_shift"]["value"] == "choch"
    assert answers["structure_shift"]["event_key"] == "choch_bullish"
    assert answers["retest"]["value"] == "held"
    assert answers["next_liquidity"]["value"] == "found"
    assert answers["next_liquidity"]["price"] == 17.5
    assert answers["next_liquidity"]["side"] == "buy_side"
    assert "进场目标" not in answers["next_liquidity"]["text"]


def test_structure_without_imbalance_is_not_caused_by_the_sweep():
    """扫单后仅靠碎步小阳线慢爬（既无 FVG 也无强位移实体 K）破位，不算这次扫单造成的转换。"""
    answers = _answers(
        [
            (14.4, 16.2, 13.4, 14.5),  # 40 扫低
            (14.6, 15.6, 14.5, 14.9),  # 41 小阳，实体 0.3 < 0.6
            (15.0, 16.0, 14.9, 15.3),  # 42 小阳
            (15.4, 16.3, 15.2, 15.8),  # 43 小阳
            (15.9, 16.6, 15.7, 16.2),  # 44 小阳
            (16.2, 16.9, 16.1, 16.6),  # 45 慢爬收盘越过 16.4
        ]
    )
    assert answers["imbalance_after_sweep"]["value"] == "no"
    assert answers["structure_shift"]["value"] == "no"
    assert "不能算这次扫单造成的" in answers["structure_shift"]["text"]
    assert answers["retest"]["value"] == "not_ready"


def test_strong_impulse_replaces_fvg_when_no_three_bar_gap():
    """无三连 K 缺口但出现强势实体大阳线推动 CHOCH 时，走强位移轨道确认结构并使用 OB 回踩区。"""
    bars, labeled = _chain_bars(
        [
            (14.4, 16.2, 13.4, 14.5),  # 40 扫低（上影线盖住 42 低点，不留 FVG）
            (14.7, 15.2, 14.5, 14.6),  # 41 阴线（看涨 OB [14.5, 15.2]）
            (15.1, 17.2, 15.1, 17.0),  # 42 强实体阳线（实体 1.9 >= 0.6，占比 90.5%）+ CHOCH
            (16.8, 17.2, 15.2, 16.9),  # 43 低点触及 41 高点，不留 41-43 FVG
            (16.8, 17.1, 16.5, 16.8),  # 44 离开 OB [14.5, 15.2]，且低点低于 42 高点不留 FVG
            (16.5, 16.6, 14.9, 15.5),  # 45 回踩 OB [14.5, 15.2] 且收盘守住
        ]
    )
    smc = analyze_smc(bars, labeled, confirm_right=2, atr=0.5)
    pa = smc["price_action"]
    answers = pa["answers"]
    assert answers["imbalance_after_sweep"]["value"] == "impulse"
    assert answers["imbalance_after_sweep"]["displacement_kind"] == "strong_impulse"
    assert answers["structure_shift"]["value"] == "choch"
    assert answers["structure_shift"]["event_key"] == "choch_bullish"
    assert pa["active"]["fvg"] is None
    assert pa["active"]["ob"] is not None
    assert answers["retest"]["value"] == "held"
    assert answers["retest"]["zone_kind"] == "ob"


def test_retest_zone_priority_overlap_then_ob_then_fvg():
    """回踩区优先级：OB∩FVG 重叠区 > 活跃 OB > 未补 FVG；OB 失效时回退未补 FVG。"""
    from backend_core.analysis.smc_price_action import _pick_retest_zone

    ob_active = {"direction": "bullish", "low": 10.0, "high": 10.6, "status": "active", "bar_index": 10}
    fvg_overlap = {"direction": "bullish", "low": 10.3, "high": 11.0, "status": "open", "bar_index": 12}
    z_ov = _pick_retest_zone(ob_active, fvg_overlap)
    assert z_ov["kind"] == "ob_fvg_overlap"
    assert z_ov["low"] == 10.3 and z_ov["high"] == 10.6

    fvg_disjoint = {"direction": "bullish", "low": 11.0, "high": 11.5, "status": "open", "bar_index": 12}
    z_ob = _pick_retest_zone(ob_active, fvg_disjoint)
    assert z_ob["kind"] == "ob"

    ob_mitigated = {"direction": "bullish", "low": 10.0, "high": 10.6, "status": "mitigated", "bar_index": 10}
    z_fvg = _pick_retest_zone(ob_mitigated, fvg_disjoint)
    assert z_fvg["kind"] == "fvg"


def test_trade_plan_generated_for_valid_retest_and_handles_edge_cases():
    """有效回踩输出 SL/TP1/TP2/R:R；回踩失败或风险超 15% 标 valid=False；看跌对称。"""
    from backend_core.analysis.smc_price_action import _build_trade_plan

    bars, labeled = _chain_bars(
        [
            (14.4, 14.8, 13.85, 14.5),  # 40 扫 14.00（正常刺破 ~1.1%）
            (14.6, 15.3, 14.5, 15.1),   # 41
            (15.4, 17.2, 15.7, 17.0),   # 42 缺口 + CHOCH
            (16.4, 16.8, 16.2, 16.6),   # 43 离开
            (16.5, 16.7, 16.3, 16.5),   # 44
            (16.2, 16.3, 15.2, 15.9),   # 45 回踩守住
        ]
    )
    smc = analyze_smc(bars, labeled, confirm_right=2, atr=0.5)
    plan = smc["price_action"]["trade_plan"]
    assert plan is not None
    assert plan["valid"] is True
    assert plan["direction"] == "bullish"
    assert plan["stop_loss"] < plan["entry_ref"] < plan["tp1"] < plan["tp2"]
    assert plan["tp2"] == 17.5
    assert plan["tp2_source"] == "next_liquidity_buy_side"
    assert plan["rr_tp2"] > plan["rr_tp1"] > 0
    assert plan["rr_grade"] in ("excellent", "acceptable", "tight")

    # 回踩失败 -> valid=False
    failed = _build_trade_plan(
        direction="bullish",
        sweep={"wick": 13.4},
        event={"bar_index": 42},
        retest_zone={"low": 14.8, "high": 15.7},
        retest_value="failed",
        target={"price": 17.5},
        ohlc=[],
        close=14.0,
        atr=0.5,
    )
    assert failed is not None and failed["valid"] is False
    assert failed["invalid_reason"] == "retest_failed"

    # 风险超 15% -> valid=False (risk_too_large)
    too_wide = _build_trade_plan(
        direction="bullish",
        sweep={"wick": 10.0},
        event={"bar_index": 42},
        retest_zone={"low": 14.8, "high": 15.7},
        retest_value="held",
        target={"price": 17.5},
        ohlc=[],
        close=15.9,
        atr=0.5,
    )
    assert too_wide is not None and too_wide["valid"] is False
    assert too_wide["invalid_reason"] == "risk_too_large"

    # 看跌对称
    bear = _build_trade_plan(
        direction="bearish",
        sweep={"wick": 20.5},
        event={"bar_index": 10},
        retest_zone={"low": 19.8, "high": 20.2},
        retest_value="held",
        target={"price": 16.0},
        ohlc=[{"index": 10, "high": 20.2, "low": 18.0}],
        close=19.9,
        atr=0.4,
    )
    assert bear is not None and bear["valid"] is True
    assert bear["tp2"] < bear["tp1"] < bear["entry_ref"] < bear["stop_loss"]
    assert bear["rr_tp2"] >= 2.5
    assert bear["rr_grade"] == "excellent"


def test_retest_confirmation_patterns_pin_bar_engulfing_and_shrink_hold():
    """回踩成立后识别看涨长下影（Pin Bar）、看涨吞没、缩量止跌阳线。"""
    from backend_core.analysis.smc_price_action import _detect_retest_confirmation

    zone = {"low": 10.0, "high": 10.5}
    # 1) 看涨 Pin Bar：离开后回踩触及 10.1，长下影收在 10.75
    ohlc_pin = [
        {"index": 0, "date": "2026-12-01", "open": 10.6, "high": 11.2, "low": 10.6, "close": 11.0},  # 离开
        {"index": 1, "date": "2026-12-02", "open": 10.7, "high": 10.85, "low": 10.05, "close": 10.78},  # Pin Bar
    ]
    c_pin = _detect_retest_confirmation("bullish", zone, ohlc_pin, after_index=-1)
    assert c_pin["confirmed"] is True
    assert c_pin["pattern"] == "pin_bar_bull"

    # 2) 看涨吞没：先阴线触及回踩区，次日阳线实体吞没
    ohlc_eng = [
        {"index": 0, "date": "2026-12-01", "open": 10.6, "high": 11.2, "low": 10.6, "close": 11.0},  # 离开
        {"index": 1, "date": "2026-12-02", "open": 10.7, "high": 10.75, "low": 10.2, "close": 10.3},  # 阴线回踩
        {"index": 2, "date": "2026-12-03", "open": 10.28, "high": 11.0, "low": 10.25, "close": 10.9},  # 吞没阳线
    ]
    c_eng = _detect_retest_confirmation("bullish", zone, ohlc_eng, after_index=-1)
    assert c_eng["confirmed"] is True
    assert c_eng["pattern"] == "engulfing_bull"

    # 3) 缩量止跌阳线：前 5 根大振幅高量，触及回踩区当日缩量窄幅收阳
    ohlc_shr = [
        {"index": 0, "date": "2026-12-01", "open": 10.8, "high": 11.8, "low": 10.7, "close": 11.2, "volume": 2000.0},
        {"index": 1, "date": "2026-12-02", "open": 11.2, "high": 12.1, "low": 11.0, "close": 11.5, "volume": 2200.0},
        {"index": 2, "date": "2026-12-03", "open": 11.5, "high": 12.2, "low": 11.1, "close": 11.3, "volume": 2100.0},
        {"index": 3, "date": "2026-12-04", "open": 11.3, "high": 11.9, "low": 10.8, "close": 11.0, "volume": 1900.0},
        {"index": 4, "date": "2026-12-05", "open": 11.0, "high": 11.6, "low": 10.6, "close": 10.7, "volume": 1800.0},
        {"index": 5, "date": "2026-12-06", "open": 10.25, "high": 10.55, "low": 10.2, "close": 10.5, "volume": 900.0},
    ]
    c_shr = _detect_retest_confirmation("bullish", zone, ohlc_shr, after_index=-1)
    assert c_shr["confirmed"] is True
    assert c_shr["pattern"] == "shrink_hold_bull"


def test_idm_hint_detects_post_sweep_only_without_blocking_chain():
    """轻量级 idm_hint 仅保留高价值 post_sweep_idm（忽略噪声 pre_sweep_idm），且绝不阻断事件链。"""
    from backend_core.analysis.smc_price_action import (
        _detect_idm_hint,
        _extract_internal_pivots,
    )

    # 1) 仅有扫单前内部小低点（pre_sweep_idm 已收紧剔除）-> 不误报
    ohlc_pre = [
        {"index": 0, "date": "2026-12-01", "open": 11.0, "high": 11.2, "low": 10.8, "close": 10.9},
        {"index": 1, "date": "2026-12-02", "open": 10.9, "high": 11.0, "low": 10.3, "close": 10.4},
        {"index": 2, "date": "2026-12-03", "open": 10.4, "high": 10.6, "low": 10.0, "close": 10.5},
        {"index": 3, "date": "2026-12-04", "open": 10.5, "high": 11.1, "low": 10.4, "close": 11.0},
        {"index": 4, "date": "2026-12-05", "open": 11.0, "high": 11.3, "low": 10.8, "close": 10.9},
        {"index": 5, "date": "2026-12-06", "open": 10.9, "high": 10.9, "low": 10.5, "close": 10.7},
        {"index": 6, "date": "2026-12-07", "open": 10.7, "high": 11.2, "low": 10.65, "close": 11.1},
        {"index": 7, "date": "2026-12-08", "open": 11.0, "high": 11.0, "low": 10.35, "close": 10.4},
        {"index": 8, "date": "2026-12-09", "open": 10.4, "high": 10.6, "low": 9.85, "close": 10.2},
        {"index": 9, "date": "2026-12-10", "open": 10.2, "high": 11.5, "low": 10.2, "close": 11.4},
    ]
    ext_labeled = [{"index": 2, "kind": "low", "price": 10.0, "date": "2026-12-03"}]
    internal = _extract_internal_pivots(ohlc_pre, ext_labeled)
    hint_pre = _detect_idm_hint(
        direction="bullish",
        sweep={"bar_index": 8, "pool_index": 2, "pool_price": 10.0, "wick": 9.85},
        event={"bar_index": 9},
        ohlc=ohlc_pre,
        internal_pivots=internal,
        atr=0.3,
    )
    assert hint_pre["detected"] is False
    assert hint_pre["mode"] is None

    # 2) post_sweep_idm：扫单后 index=5 内部反弹小高点，index=6 二次回探至扫单极值附近，index=7 CHOCH
    ohlc_post = [
        {"index": 0, "date": "2026-12-01", "open": 11.0, "high": 11.2, "low": 10.8, "close": 10.9},
        {"index": 1, "date": "2026-12-02", "open": 10.8, "high": 10.9, "low": 10.0, "close": 10.5},
        {"index": 2, "date": "2026-12-03", "open": 10.5, "high": 10.8, "low": 10.4, "close": 10.7},
        {"index": 3, "date": "2026-12-04", "open": 10.6, "high": 10.7, "low": 9.85, "close": 10.2},
        {"index": 4, "date": "2026-12-05", "open": 10.2, "high": 10.6, "low": 10.1, "close": 10.5},
        {"index": 5, "date": "2026-12-06", "open": 10.5, "high": 10.95, "low": 10.4, "close": 10.8},
        {"index": 6, "date": "2026-12-07", "open": 10.7, "high": 10.75, "low": 9.92, "close": 10.3},
        {"index": 7, "date": "2026-12-08", "open": 10.3, "high": 11.6, "low": 10.3, "close": 11.5},
    ]
    internal_post = _extract_internal_pivots(ohlc_post, [{"index": 1, "kind": "low", "price": 10.0}])
    hint_post = _detect_idm_hint(
        direction="bullish",
        sweep={"bar_index": 3, "pool_index": 1, "pool_price": 10.0, "wick": 9.85},
        event={"bar_index": 7},
        ohlc=ohlc_post,
        internal_pivots=internal_post,
        atr=0.3,
    )
    assert hint_post["detected"] is True
    assert hint_post["mode"] == "post_sweep_idm"

    # 3) 端到端验证：标准扫单链在无 IDM 时照常输出 choch + held（不阻断）
    bars, labeled = _chain_bars(
        [
            (14.4, 14.8, 13.85, 14.5),
            (14.6, 15.3, 14.5, 15.1),
            (15.4, 17.2, 15.7, 17.0),
            (16.4, 16.8, 16.2, 16.6),
            (16.5, 16.7, 16.3, 16.5),
            (16.2, 16.3, 15.2, 15.9),
        ]
    )
    smc = analyze_smc(bars, labeled, confirm_right=2, atr=0.5)
    assert "idm_hint" in smc["price_action"]
    assert smc["price_action"]["answers"]["structure_shift"]["value"] == "choch"
    assert smc["price_action"]["answers"]["retest"]["value"] == "held"


def test_retest_fails_when_close_breaks_the_gap():
    answers = _answers(
        [
            (14.4, 14.8, 13.4, 14.5),
            (14.6, 15.3, 14.5, 15.1),
            (15.4, 17.2, 15.7, 17.0),
            (16.0, 16.2, 13.8, 14.0),
        ]
    )
    assert answers["imbalance_after_sweep"]["value"] == "yes"
    assert answers["structure_shift"]["value"] == "choch"
    assert answers["retest"]["value"] == "failed"
    assert "不再作为这笔扫单的进场目标" in answers["next_liquidity"]["text"]


def test_merge_order_blocks_does_not_resurrect_mitigated():
    """活跃 OB 不与已缓解 OB 合并，避免失效区间复活。"""
    blocks = [
        {"direction": "bullish", "low": 10.0, "high": 10.5, "status": "active", "bar_date": "2026-12-10", "bar_index": 20},
        {"direction": "bullish", "low": 10.1, "high": 10.6, "status": "mitigated", "bar_date": "2026-12-01", "bar_index": 10},
    ]
    out = merge_order_blocks(blocks, last_close=10.3)
    assert len(out) == 2
    assert {b["status"] for b in out} == {"active", "mitigated"}


def test_merge_fvgs_does_not_resurrect_filled():
    """未回补 FVG 不与已回补 FVG 合并。"""
    fvgs = [
        {"direction": "bullish", "low": 10.0, "high": 10.5, "status": "open", "end_date": "2026-12-10", "bar_index": 20},
        {"direction": "bullish", "low": 10.1, "high": 10.6, "status": "filled", "end_date": "2026-12-01", "bar_index": 10},
    ]
    out = merge_fvgs(fvgs)
    assert len(out) == 2
    assert {f["status"] for f in out} == {"open", "filled"}


def test_ob_stays_mitigated_after_mid_path_breakdown_and_rebound():
    """看涨 OB 形成后若中间被收盘跌穿，即使末日反弹站回区间上方也应保持 mitigated。"""
    from backend_core.analysis.smc_engine import detect_order_blocks

    ohlc = [
        {"index": 0, "date": "2026-12-01", "open": 10.5, "high": 10.6, "low": 10.0, "close": 10.1},  # OB 阴线 [10.0, 10.6]
        {"index": 1, "date": "2026-12-02", "open": 10.1, "high": 11.2, "low": 10.1, "close": 11.0},  # 向上破位
        {"index": 2, "date": "2026-12-03", "open": 10.8, "high": 10.8, "low": 9.4, "close": 9.5},   # 收盘跌穿 10.0
        {"index": 3, "date": "2026-12-04", "open": 9.6, "high": 10.8, "low": 9.6, "close": 10.7},   # 反弹站回上方
    ]
    events = [
        {
            "direction": "bullish",
            "type": "bos",
            "event_key": "bos_bullish",
            "bar_index": 1,
            "bar_date": "2026-12-02",
            "leg_start_index": 0,
        }
    ]
    obs = detect_order_blocks(ohlc, events)
    assert len(obs) == 1
    assert obs[0]["status"] == "mitigated"


def test_sweep_ignored_after_pool_already_closed_through_and_tiny_wick_filtered():
    """流动性池被收盘击穿后不再触发假扫单；极微小毛刺（<0.2%）不触发扫单。"""
    from backend_core.analysis.smc_price_action import _detect_sweeps

    pools = [{"side": "sell_side", "kind": "swing_low", "price": 10.0, "date": "2026-12-01", "index": 0}]
    # 场景1：index=3 先收盘跌破 10.0（9.8），index=4 再下影线刺破并收回 -> 不算扫单
    ohlc_broken = [
        {"index": 0, "date": "2026-12-01", "open": 10.2, "high": 10.3, "low": 10.0, "close": 10.1},
        {"index": 1, "date": "2026-12-02", "open": 10.1, "high": 10.4, "low": 10.1, "close": 10.3},
        {"index": 2, "date": "2026-12-03", "open": 10.3, "high": 10.5, "low": 10.2, "close": 10.4},
        {"index": 3, "date": "2026-12-04", "open": 10.2, "high": 10.2, "low": 9.7, "close": 9.8},
        {"index": 4, "date": "2026-12-05", "open": 9.9, "high": 10.2, "low": 9.6, "close": 10.15},
    ]
    assert _detect_sweeps(ohlc_broken, pools, confirm_right=2) == []

    # 场景2：index=3 仅刺破 0.01（0.1% < 0.2%），过滤掉；index=4 刺破 0.5% 触发
    ohlc_tiny = [
        {"index": 0, "date": "2026-12-01", "open": 10.2, "high": 10.3, "low": 10.0, "close": 10.1},
        {"index": 1, "date": "2026-12-02", "open": 10.1, "high": 10.4, "low": 10.1, "close": 10.3},
        {"index": 2, "date": "2026-12-03", "open": 10.3, "high": 10.5, "low": 10.2, "close": 10.4},
        {"index": 3, "date": "2026-12-04", "open": 10.2, "high": 10.3, "low": 9.99, "close": 10.15},
        {"index": 4, "date": "2026-12-05", "open": 10.1, "high": 10.3, "low": 9.95, "close": 10.2},
    ]
    sweeps = _detect_sweeps(ohlc_tiny, pools, confirm_right=2)
    assert len(sweeps) == 1
    assert sweeps[0]["bar_index"] == 4


def test_batch_engine_single_source_factors_and_nearest_zone():
    """批算复权因子按单源隔离；nearest_ob / nearest_fvg 按真实价距选取而非仅取最新。"""
    from datetime import date as _date
    from backend_core.analysis.smc_events.batch_engine import (
        _pick_nearest_zone,
        _pick_single_source_factors,
    )

    picked = _pick_single_source_factors(
        {
            "baostock_qfq": [(_date(2026, 1, 5), 2.5), (_date(2026, 12, 1), 5.0)],
            "akshare_sina_qfq": [(_date(2026, 1, 5), 0.5), (_date(2026, 12, 1), 1.0)],
        }
    )
    assert picked == [(_date(2026, 1, 5), 0.5), (_date(2026, 12, 1), 1.0)]

    zones = [
        {"low": 12.0, "high": 12.5, "bar_date": "2026-12-10", "bar_index": 30, "status": "active"},  # 更新但更远
        {"low": 10.0, "high": 10.4, "bar_date": "2026-12-01", "bar_index": 20, "status": "active"},  # 更旧但更近
    ]
    nearest = _pick_nearest_zone(zones, close=10.5)
    assert nearest is not None
    assert nearest["low"] == 10.0


def test_transition_prior_bear_break_high_is_choch_bullish():
    """前空后多 transition 态（bull_pair_after_bear）向上破位应归为 choch_bullish，而非未确认位移。"""
    from backend_core.analysis.smc_engine import _break_context_bias, detect_structure_events

    assert _break_context_bias("transition", {"reason": "bull_pair_after_bear"}) == "bearish"
    assert _break_context_bias("transition", {"reason": "bear_pair_after_bull"}) == "bullish"
    assert _break_context_bias("range", {"hh": 1, "hl": 1, "lh": 2, "ll": 2}) == "neutral"

    # 构造前空（LH/LL >= 2）+ 近端 HH/HL（触发 bull_pair_after_bear -> transition），随后收盘突破最近摆动高点
    labeled = [
        {"index": 0, "kind": "high", "price": 15.0, "date": "2026-11-01", "structure": "—"},
        {"index": 2, "kind": "low", "price": 13.0, "date": "2026-11-03", "structure": "—"},
        {"index": 4, "kind": "high", "price": 14.0, "date": "2026-11-05", "structure": "LH"},
        {"index": 6, "kind": "low", "price": 12.0, "date": "2026-11-07", "structure": "LL"},
        {"index": 8, "kind": "high", "price": 13.0, "date": "2026-11-09", "structure": "LH"},
        {"index": 10, "kind": "low", "price": 11.0, "date": "2026-11-11", "structure": "LL"},
        {"index": 12, "kind": "high", "price": 13.5, "date": "2026-11-13", "structure": "HH"},
        {"index": 14, "kind": "low", "price": 12.2, "date": "2026-11-15", "structure": "HL"},
    ]
    ohlc = [
        {"index": i, "date": f"2026-11-{i + 1:02d}", "open": 12.5, "high": 12.8, "low": 12.3, "close": 12.6}
        for i in range(18)
    ]
    # index=17 时 index=14 的 HL 已确认（14+2 < 17），收盘 14.0 突破 13.5（+3.7%）
    ohlc[17] = {"index": 17, "date": "2026-11-18", "open": 13.2, "high": 14.1, "low": 13.1, "close": 14.0}
    events = detect_structure_events(ohlc, labeled, confirm_right=2, atr=None)
    assert events
    assert events[-1]["event_key"] == "choch_bullish"
    assert events[-1]["type"] == "choch"
