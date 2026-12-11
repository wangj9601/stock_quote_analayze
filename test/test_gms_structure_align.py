"""GMS 买点与结构事件对齐：每日改立场和止损，周/月只改方向。"""

from backend_core.recommend.gms_structure_align import (
    annotate_monthly_item,
    annotate_weekly_item,
    apply_gms_structure_alignment,
)
from backend_core.recommend.indicator_detail import build_strategy_indicators


ASOF = "2026-09-16"
LEFT_SUMMARY = "GMS左侧买点：宜在结构支撑附近分批承接"


def _bull_event(**overrides):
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


def _align(**kwargs):
    base = dict(
        primary_strategy="gms",
        gms_row={"left_buy_signal": False, "right_buy_signal": True, "buy_type": "右侧"},
        action="buy",
        summary="GMS右侧买点：放量站上均线",
        stop_zone={"price": 18.0, "source": "gms"},
        close=20.0,
        flow_signal=None,
        role="normal",
        pack={},
        asof=ASOF,
    )
    base.update(kwargs)
    return apply_gms_structure_alignment(**base)


def test_right_resonance_tightens_stop_to_nearer_ob():
    out = _align(pack={"recent_bull": _bull_event()})
    assert out["action"] == "buy"
    assert "右侧共振" in out["summary"]
    assert out["evidence"]["tag"] == "right_resonance"
    # 订单块下沿 19.2×0.99=19.008，比原止损 18 更靠近现价
    assert out["stop_zone"]["price"] == 19.008
    assert out["stop_zone"]["source"] == "smc_ob"


def test_right_keeps_closer_existing_stop():
    out = _align(
        stop_zone={"price": 19.5, "source": "gms"},
        pack={"recent_bull": _bull_event(ob_low=18.0)},
    )
    assert out["stop_zone"]["price"] == 19.5
    assert out["stop_zone"]["source"] == "gms"


def test_right_without_bull_event_unchanged():
    out = _align(pack={})
    assert out["evidence"]["tag"] is None
    assert "右侧共振" not in out["summary"]
    assert out["stop_zone"]["price"] == 18.0


def test_same_day_choch_is_right_resonance_not_left_hold():
    choch = _bull_event(event_key="choch_bullish")
    right = _align(pack={"recent_bull": choch, "same_day_choch": True})
    assert right["evidence"]["tag"] == "right_resonance"

    left = _align(
        gms_row={"left_buy_signal": True, "right_buy_signal": True, "buy_type": "左侧"},
        summary=LEFT_SUMMARY,
        flow_signal="improve_bid",
        role="leader",
        pack={
            "recent_bull": choch,
            "same_day_choch": True,
            "weekly": _bull_event(event_key="bos_bullish"),
            "latest_daily": choch,
        },
    )
    assert left["evidence"]["tag"] is None
    assert "看涨订单块承接" not in left["summary"]
    assert "结构支撑" in left["summary"]


def test_left_weekly_hold_rewrites_summary_when_price_in_ob():
    out = _align(
        gms_row={"left_buy_signal": True, "buy_type": "左侧"},
        summary=LEFT_SUMMARY,
        pack={"weekly": _bull_event()},
    )
    assert out["evidence"]["tag"] == "left_ob_hold"
    assert out["evidence"]["zone_source"] == "smc_ob"
    assert "看涨订单块承接" in out["summary"]
    assert "结构支撑" not in out["summary"]
    assert out["action"] == "buy"


def test_left_pullback_and_quiet_rotation():
    latest = _bull_event(event_key="bos_bullish")
    pullback = _align(
        gms_row={"left_buy_signal": True, "buy_type": "左侧"},
        summary=LEFT_SUMMARY,
        flow_signal="main_uptrend",
        pack={"latest_daily": latest},
    )
    assert pullback["evidence"]["tag"] == "left_ob_hold"

    quiet = _align(
        gms_row={"left_buy_signal": True, "buy_type": "左侧"},
        summary=LEFT_SUMMARY,
        flow_signal="improve_bid",
        role="mid",
        pack={"latest_daily": latest, "recent_bull": None},
    )
    assert quiet["evidence"]["tag"] == "left_ob_hold"

    chased = _align(
        gms_row={"left_buy_signal": True, "buy_type": "左侧"},
        summary=LEFT_SUMMARY,
        flow_signal="improve_bid",
        role="mid",
        pack={"latest_daily": latest, "recent_bull": latest},
    )
    assert chased["evidence"]["tag"] is None


def test_left_fvg_wording_and_price_outside_zone():
    fvg = _bull_event(
        ob_dir=None,
        ob_low=None,
        ob_high=None,
        fvg_dir="bullish",
        fvg_low=19.5,
        fvg_high=20.5,
    )
    inside = _align(
        gms_row={"left_buy_signal": True, "buy_type": "左侧"},
        summary=LEFT_SUMMARY,
        pack={"weekly": fvg},
    )
    assert "看涨缺口承接" in inside["summary"]

    outside = _align(
        gms_row={"left_buy_signal": True, "buy_type": "左侧"},
        summary=LEFT_SUMMARY,
        close=30.0,
        pack={"weekly": _bull_event(close=30.0)},
    )
    assert outside["evidence"]["tag"] is None
    assert "结构支撑" in outside["summary"]


def test_room_tight_downgrades_and_keeps_reason_on_watch():
    highs = [10.4] * 12
    bought = _align(close=10.0, pack={"prior_highs": highs})
    assert bought["action"] == "watch"
    assert "room_tight" in bought["reasons"]
    assert "距前高不足5%" in bought["summary"]

    watched = _align(action="watch", close=10.0, pack={"prior_highs": highs})
    assert watched["action"] == "watch"
    assert watched["reasons"] == ["room_tight"]


def test_room_open_or_uncovered_does_not_downgrade():
    opened = _align(close=11.0, pack={"prior_highs": [10.0] * 12})
    assert opened["action"] == "buy"
    assert opened["reasons"] == []

    exact = _align(close=10.0, pack={"prior_highs": [10.5] * 12})
    assert exact["action"] == "buy"

    short = _align(close=10.0, pack={"prior_highs": [10.4] * 9})
    assert short["action"] == "buy"
    assert short["reasons"] == []


def test_weekly_bearish_marks_right_buy_short_only():
    out = _align(pack={"weekly": _bull_event(event_key="bos_bearish", ob_dir="bearish")})
    assert out["action"] == "buy"
    assert out["position_short"] is True
    assert "周线看跌，右侧仅短线" in out["summary"]

    blocked = _align(
        action="watch",
        pack={"weekly": _bull_event(event_key="choch_bearish", ob_dir="bearish")},
    )
    assert blocked["position_short"] is False
    assert "周线看跌，右侧仅短线" in blocked["summary"]


def test_other_strategy_is_not_rewritten():
    out = _align(
        primary_strategy="urt",
        pack={"recent_bull": _bull_event(), "prior_highs": [20.2] * 12},
    )
    assert out["action"] == "buy"
    assert out["summary"] == "GMS右侧买点：放量站上均线"
    assert out["reasons"] == []
    assert out["evidence"]["tag"] is None


def test_weekly_item_direction_only():
    base = {"code": "000001", "action": "buy", "summary": "周观察池：主线板角色优先"}
    bull = annotate_weekly_item(base, _bull_event(), gms_left=True)
    assert bull["action"] == "watch"
    assert "周线承接" in bull["summary"]
    assert "与 GMS 左侧同向" in bull["summary"]
    assert bull["evidence"]["gms_structure"]["tag"] == "weekly_hold"

    bear = annotate_weekly_item(base, {"event_key": "bos_bearish"}, gms_left=False)
    assert bear["action"] == "watch"
    assert "周线看跌，下周 GMS 右侧仅短线" in bear["summary"]
    assert "周线承接" not in bear["summary"]

    plain = annotate_weekly_item(base, None, gms_left=True)
    assert plain["summary"] == base["summary"]
    assert plain["evidence"]["gms_structure"]["tag"] is None


def test_monthly_core_follows_board_structure():
    core = {
        "slot": "core",
        "action": "watch",
        "stance": "核心观察",
        "recommend_score": 30.0,
        "summary": "月主题核心：中军优先",
        "position_hint": "主题核心底仓优先中军，单票上限从严",
    }
    held = annotate_monthly_item(dict(core), "bos_bullish")
    assert held["slot"] == "core"
    assert held["recommend_score"] == 30.0
    assert "月线结构未坏" in held["summary"]

    broken = annotate_monthly_item(dict(core), "choch_bearish")
    assert broken["slot"] == "satellite"
    assert broken["stance"] == "卫星观察"
    assert broken["recommend_score"] == 18.0
    assert "核心降为卫星" in broken["summary"]

    satellite = annotate_monthly_item(
        {"slot": "satellite", "summary": "月主题卫星：龙头择机", "recommend_score": 18.0},
        "bos_bearish",
    )
    assert satellite["slot"] == "satellite"
    assert "月线结构转空" in satellite["summary"]

    untouched = annotate_monthly_item(dict(core), None)
    assert untouched["summary"] == core["summary"]
    assert untouched["slot"] == "core"


def test_strategy_detail_includes_gms_tag():
    rows = build_strategy_indicators(
        {
            "primary_strategy": "gms",
            "strategies": ["gms"],
            "recommend_score": 13.6,
            "position_hint": "仅短线",
            "constraint_reasons": ["room_tight"],
            "evidence": {
                "gms_structure": {
                    "tag": "right_resonance",
                    "recent_bull_key": "choch_bullish",
                    "weekly_event_key": "bos_bearish",
                }
            },
        }
    )
    text = " ".join(f"{row['value']} {row['param']}" for row in rows)
    assert "右侧共振" in text
    assert "看涨性质转换" in text
    assert "现价距离此前 20 日高点不足 5%" in text
