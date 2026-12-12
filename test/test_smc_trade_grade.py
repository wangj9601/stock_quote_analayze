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
