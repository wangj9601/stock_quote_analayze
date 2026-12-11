"""四策略 SMC 价位：突破类收紧止损，承接类只标买区或降为观察。"""

from backend_core.analysis.smc_price import combine_breakout_stop
from backend_core.recommend.smc_strategy_align import apply_primary_smc_alignment
from backend_core.strategies.urt.signal_detector import resolve_structure_exit_levels


ASOF = "2026-09-16"


def _bull(**overrides):
    event = {
        "trade_date": ASOF,
        "event_key": "bos_bullish",
        "level": 19.0,
        "close": 20.0,
        "ob_dir": "bullish",
        "ob_low": 19.2,
        "ob_high": 20.4,
        "fvg_dir": None,
        "fvg_low": None,
        "fvg_high": None,
    }
    event.update(overrides)
    return event


def _align(primary, row, **kwargs):
    base = dict(
        primary_strategy=primary,
        strategy_row=row,
        gms_row=row if primary == "gms" else {},
        action="buy",
        summary="原摘要",
        stop_zone={"price": 18.0, "source": "strategy"},
        close=20.0,
        flow_signal=None,
        role=None,
        pack={"recent_bull": _bull(), "latest_daily": _bull(), "prior_highs": []},
        asof=ASOF,
    )
    base.update(kwargs)
    return apply_primary_smc_alignment(**base)


def test_combine_picks_nearer_stop_below_entry():
    assert combine_breakout_stop(20, 18, 19.01) == 19.01
    assert combine_breakout_stop(20, 19.2, 18) == 19.2
    assert combine_breakout_stop(20, 21, 18) == 18.0
    assert combine_breakout_stop(20, 21, 22) is None


def test_urt_bos_tightens_and_replaces_buy_zone_between_ma_and_price():
    out = _align("urt", {"ma20": 19.0, "close": 20.0})
    assert out["action"] == "buy"
    assert out["evidence"]["tag"] == "urt_bos"
    assert "趋势延续" in out["summary"]
    assert out["stop_zone"]["price"] == 19.008
    assert out["buy_zone"]["source"] == "smc_ob"
    assert out["buy_zone"]["low"] == 19.2


def test_urt_choch_marks_turn_and_still_tightens():
    event = _bull(event_key="choch_bullish")
    out = _align(
        "urt",
        {"ma20": 19.0},
        pack={"recent_bull": event, "latest_daily": event, "prior_highs": []},
    )
    assert out["evidence"]["tag"] == "urt_choch"
    assert "结构转多" in out["summary"]
    assert out["stop_zone"]["price"] == 19.008


def test_urt_buy_zone_stays_when_order_block_is_below_ma20():
    out = _align("urt", {"ma20": 19.5, "close": 20.0})
    assert out["buy_zone"] is None
    assert "买区改看订单块" not in out["summary"]


def test_urt_same_day_bear_does_not_claim_trend_continuation():
    bear = _bull(event_key="choch_bearish", ob_dir="bearish")
    out = _align(
        "urt",
        {"ma20": 19.0},
        pack={"recent_bull": _bull(), "latest_daily": bear, "prior_highs": []},
    )
    assert out["action"] == "watch"
    assert "stock_smc_bear" in out["reasons"]
    assert "趋势延续" not in out["summary"]


def test_urt_close_below_order_block_is_watch():
    event = _bull(trade_date="2026-09-10", close=20.0)
    out = _align(
        "urt",
        {"ma20": 17.0},
        close=18.0,
        pack={"recent_bull": event, "latest_daily": event, "prior_highs": []},
    )
    assert out["action"] == "watch"
    assert "below_bull_ob" in out["reasons"]


def test_urt_room_tight_downgrades_breakout():
    out = _align(
        "urt",
        {"ma20": 19.0},
        pack={"recent_bull": None, "prior_highs": [20.2] * 10},
    )
    assert out["action"] == "watch"
    assert "room_tight" in out["reasons"]


def test_csb_probe_marks_zone_without_raising_stop():
    out = _align("csb", {"signal_type": "CSB_PROBE", "channel_upper": 21.0, "close": 20.0})
    assert out["action"] == "buy"
    assert out["evidence"]["tag"] == "csb_probe_ob"
    assert out["stop_zone"]["price"] == 18.0
    assert out["buy_zone"]["low"] == 19.2


def test_csb_probe_same_day_bear_is_watch():
    bear = _bull(event_key="bos_bearish")
    out = _align(
        "csb",
        {"signal_type": "CSB_PROBE"},
        pack={"recent_bull": _bull(), "latest_daily": bear, "prior_highs": []},
    )
    assert out["action"] == "watch"
    assert out["stop_zone"]["price"] == 18.0


def test_csb_breakout_tightens_only_after_bullish_event():
    hit = _align("csb", {"signal_type": "CSB_BREAKOUT", "channel_upper": 19.5})
    assert hit["evidence"]["tag"] == "csb_breakout"
    assert hit["stop_zone"]["price"] == 19.008
    miss = _align(
        "csb",
        {"signal_type": "CSB_BREAKOUT"},
        pack={"recent_bull": None, "latest_daily": None, "prior_highs": []},
    )
    assert miss["evidence"]["tag"] == "csb_swing_open"
    assert miss["stop_zone"]["price"] == 18.0
    assert "摆动高点未破" in miss["summary"]


def test_csb_lps_holds_order_block_without_raising_stop():
    out = _align(
        "csb",
        {"signal_type": "CSB_LPS", "channel_upper": 19.5, "close": 20.0},
    )
    assert out["evidence"]["tag"] == "csb_lps_ob"
    assert out["action"] == "buy"
    assert out["stop_zone"]["price"] == 18.0


def test_csb_lps_below_order_block_is_watch():
    event = _bull(trade_date="2026-09-10")
    out = _align(
        "csb",
        {"signal_type": "CSB_LPS", "channel_upper": 19.0},
        close=19.05,
        pack={"recent_bull": event, "latest_daily": event, "prior_highs": []},
    )
    assert out["action"] == "watch"
    assert "csb_lps_below_ob" in out["reasons"]


def test_sbbr_turn_and_overlap_do_not_raise_stop():
    event = _bull(event_key="choch_bullish", level=11.0)
    out = _align(
        "sbbr",
        {
            "defense_low": 19.0,
            "defense_high": 19.8,
            "box_support": 19.0,
            "box_resistance": 12.0,
        },
        pack={"recent_bull": event, "latest_daily": event, "prior_highs": []},
    )
    assert out["action"] == "buy"
    assert out["stop_zone"]["price"] == 18.0
    assert "箱体内结构转多" in out["summary"]
    assert out["buy_zone"]["source"] == "smc_ob"
    assert "结构确认箱体上沿" not in out["summary"]


def test_sbbr_bearish_choch_is_scale_out_hint_not_a_watch():
    bear = _bull(event_key="choch_bearish")
    held = _align(
        "sbbr",
        {"defense_low": 19.5, "box_resistance": 22.0},
        close=19.4,
        pack={"recent_bull": None, "latest_daily": bear, "prior_highs": []},
    )
    assert held["action"] == "buy"
    assert held["reasons"] == []
    assert held["evidence"]["tag"] == "sbbr_scale_out"
    assert held["stop_zone"]["price"] == 18.0
    broken = _align(
        "sbbr",
        {"defense_low": 19.5, "box_resistance": 22.0},
        close=18.5,
        pack={"recent_bull": None, "latest_daily": bear, "prior_highs": []},
    )
    assert broken["evidence"]["tag"] is None
    assert "先减仓" not in broken["summary"]


def test_sbbr_confirms_box_high_when_swing_clears_resistance():
    event = _bull(event_key="bos_bullish", level=13.5, ob_dir=None, ob_low=None, ob_high=None)
    out = _align(
        "sbbr",
        {"defense_low": 9.0, "box_resistance": 12.0},
        close=11.0,
        pack={"recent_bull": event, "latest_daily": event, "prior_highs": []},
    )
    assert "结构确认箱体上沿" in out["summary"]
    assert "13.50" in out["summary"]
    assert out["action"] == "buy"
    assert out["stop_zone"]["price"] == 18.0


def test_gms_still_uses_right_resonance_stop():
    out = _align(
        "gms",
        {"left_buy_signal": False, "right_buy_signal": True, "buy_type": "右侧"},
    )
    assert out["evidence"]["tag"] == "right_resonance"
    assert out["stop_zone"]["price"] == 19.008


def test_other_strategy_is_unchanged():
    out = _align("rpe", {})
    assert out["action"] == "buy"
    assert out["summary"] == "原摘要"
    assert out["stop_zone"]["price"] == 18.0
    assert out["evidence"]["tag"] is None


def test_urt_exit_uses_nearer_smc_stop():
    levels = resolve_structure_exit_levels(
        entry_price=20.0,
        nearest_support=18.0,
        cfg={"structure_stop_buffer_pct": 0.02},
        smc_invalidation=19.0,
    )
    assert levels["stop_price"] == 19.0
    assert levels["stop_basis"] == "smc_invalidation"
    farther = resolve_structure_exit_levels(
        entry_price=20.0,
        nearest_support=18.0,
        cfg={"structure_stop_buffer_pct": 0.02},
        smc_invalidation=17.0,
    )
    assert farther["stop_price"] == round(18.0 * 0.98, 4)
    assert farther.get("smc_stop_applied") is not True
