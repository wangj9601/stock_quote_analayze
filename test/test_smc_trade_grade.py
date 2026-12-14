# -*- coding: utf-8 -*-
"""交易级 SMC 过滤：等级、价区、超幅、排除未确认位移。"""

from __future__ import annotations

from backend_core.analysis.smc_events.trade_grade import (
    classify_trade_grade,
    filter_trade_grade_rows,
    is_trade_grade,
)


def _row(**kwargs):
    base = {
        "code": "600000",
        "trade_date": "2026-12-11",
        "event_key": "choch_bullish",
        "event_type": "choch",
        "direction": "bullish",
        "excess_pct": 1.2,
        "active_ob_count": 1,
        "nearest_ob_direction": "bullish",
        "nearest_ob_low": 10.0,
        "nearest_ob_high": 10.5,
        "open_fvg_count": 0,
        "nearest_fvg_direction": None,
        "nearest_fvg_low": None,
        "nearest_fvg_high": None,
    }
    base.update(kwargs)
    return base


def test_choch_with_ob_is_grade_a():
    payload, reason = classify_trade_grade(_row())
    assert reason is None
    assert payload["trade_grade"] == "A"
    assert payload["trade_side"] == "long"
    assert payload["trade_zone_kind"] == "ob"


def test_choch_with_fvg_only_is_grade_b():
    payload, reason = classify_trade_grade(
        _row(
            active_ob_count=0,
            nearest_ob_direction=None,
            nearest_ob_low=None,
            nearest_ob_high=None,
            open_fvg_count=1,
            nearest_fvg_direction="bullish",
            nearest_fvg_low=9.8,
            nearest_fvg_high=10.1,
        )
    )
    assert reason is None
    assert payload["trade_grade"] == "B"


def test_bos_disabled_by_default_and_requires_ob_when_enabled():
    disabled, reason0 = classify_trade_grade(
        _row(event_key="bos_bullish", event_type="bos")
    )
    assert disabled is None
    assert reason0 == "bos_continuation_disabled"

    ok, reason = classify_trade_grade(
        _row(
            event_key="bos_bullish",
            event_type="bos",
            active_ob_count=0,
            nearest_ob_direction=None,
            open_fvg_count=1,
            nearest_fvg_direction="bullish",
            nearest_fvg_low=9.8,
            nearest_fvg_high=10.1,
        ),
        include_bos_continuation=True,
    )
    assert ok is None
    assert reason == "bos_requires_aligned_ob"

    payload, reason2 = classify_trade_grade(
        _row(event_key="bos_bullish", event_type="bos"),
        include_bos_continuation=True,
    )
    assert reason2 is None
    assert payload["trade_grade"] == "C"


def test_reject_unconfirmed_and_weak_excess():
    assert not is_trade_grade(_row(event_key="structure_shift_unconfirmed"))
    assert not is_trade_grade(_row(excess_pct=0.2))


def test_reject_misaligned_zone():
    assert not is_trade_grade(
        _row(
            nearest_ob_direction="bearish",
            open_fvg_count=0,
        )
    )


def test_filter_sorts_and_enriches():
    rows = [
        _row(code="1", trade_date="2026-12-10", excess_pct=1.0),
        _row(code="2", trade_date="2026-12-11", excess_pct=2.0),
        _row(event_key="structure_shift_unconfirmed", code="3"),
    ]
    out = filter_trade_grade_rows(rows)
    assert len(out) == 2
    assert out[0]["code"] == "2"
    assert "trade_hint" in out[0]


def test_filter_same_day_sorts_grade_a_before_b_and_c_and_stronger_excess_first():
    rows = [
        _row(
            code="C1",
            trade_date="2026-12-11",
            event_key="bos_bullish",
            event_type="bos",
            excess_pct=5.0,
        ),
        _row(
            code="B1",
            trade_date="2026-12-11",
            active_ob_count=0,
            nearest_ob_direction=None,
            nearest_ob_low=None,
            nearest_ob_high=None,
            open_fvg_count=1,
            nearest_fvg_direction="bullish",
            nearest_fvg_low=9.8,
            nearest_fvg_high=10.1,
            excess_pct=4.0,
        ),
        _row(code="A_weak", trade_date="2026-12-11", excess_pct=1.2),
        _row(code="A_strong", trade_date="2026-12-11", excess_pct=3.5),
        _row(code="A_prev", trade_date="2026-12-10", excess_pct=9.0),
    ]
    out = filter_trade_grade_rows(rows, include_bos_continuation=True)
    assert [r["code"] for r in out] == ["A_strong", "A_weak", "B1", "C1", "A_prev"]


def test_reject_remote_zone_beyond_max_distance_and_fallback_to_near_fvg():
    # OB 距收盘 15%（> 默认 10%）且无 FVG -> 拒收 zone_too_far
    payload, reason = classify_trade_grade(
        _row(close=12.1, nearest_ob_low=10.0, nearest_ob_high=10.5)
    )
    assert payload is None
    assert reason == "zone_too_far"

    # OB 过远但有近端同向 FVG -> 降级为 B 级使用 FVG
    payload_b, reason_b = classify_trade_grade(
        _row(
            close=12.1,
            nearest_ob_low=10.0,
            nearest_ob_high=10.5,
            open_fvg_count=1,
            nearest_fvg_direction="bullish",
            nearest_fvg_low=11.5,
            nearest_fvg_high=11.9,
        )
    )
    assert reason_b is None
    assert payload_b["trade_grade"] == "B"
    assert payload_b["trade_zone_kind"] == "fvg"
    assert payload_b["trade_zone_distance_pct"] is not None
    assert payload_b["trade_zone_distance_pct"] <= 10.0

    # 放宽阈值到 20% 后原 OB 可评 A 级
    payload_a, reason_a = classify_trade_grade(
        _row(close=12.1, nearest_ob_low=10.0, nearest_ob_high=10.5),
        max_zone_distance_pct=20.0,
    )
    assert reason_a is None
    assert payload_a["trade_grade"] == "A"
