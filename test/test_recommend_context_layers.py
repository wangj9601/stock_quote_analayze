"""推荐环境层：风格指数、闸门、资金轮动与 SMC 降级。"""

from backend_core.board_gates.config import GATE_ALLOC, GATE_AVOID, GATE_WATCH
from backend_core.recommend.context_layers import (
    close_below_bull_ob,
    decide_context,
    event_is_bearish,
    flow_breadth_defense,
    ob_buy_stop,
    resolve_style_index,
    stance_from_closes,
)
from backend_core.recommend.scoring import compute_recommend_score


def test_style_index_by_board():
    assert resolve_style_index("600519")["ts_code"] == "000001.SH"
    assert resolve_style_index("000001")["name"] == "深证成指"
    assert resolve_style_index("300750")["ts_code"] == "399006.SZ"
    assert resolve_style_index("301001")["ts_code"] == "399006.SZ"
    assert resolve_style_index("688981")["name"] == "科创50"
    assert resolve_style_index("830001") is None


def test_stance_matches_market_rule():
    rising = [float(10 + i) for i in range(20)]
    assert stance_from_closes(list(reversed(rising))) == "bull"
    falling = [float(30 - i) for i in range(20)]
    assert stance_from_closes(list(reversed(falling))) == "bear"


def test_decide_context_downgrades_risk_layers():
    decision = decide_context(
        {
            "gate_short": GATE_ALLOC,
            "gate_mid": GATE_AVOID,
            "flow_level": "risk",
            "signal_label": "兑现预警",
            "style_stance": "bear",
            "style_smc_bear": True,
            "stock_smc_bear": True,
            "below_bull_ob": True,
            "stock_flow_out": True,
        }
    )
    assert decision["downgrade"] is True
    assert "flow_rotation_risk" in decision["reasons"]
    assert "style_index_bear" in decision["reasons"]
    assert "stock_smc_bear" in decision["reasons"]
    assert decision["short_only"] is True
    assert decision["flow_align"] is False


def test_gate_watch_downgrades_and_missing_does_not():
    watch = decide_context({"gate_short": GATE_WATCH})
    assert watch["reasons"] == ["board_gate_watch"]
    empty = decide_context({})
    assert empty["downgrade"] is False
    assert empty["flow_align"] is False


def test_strong_flow_adds_score_only():
    strong = decide_context({"gate_short": GATE_ALLOC, "flow_level": "strong"})
    assert strong["downgrade"] is False
    assert strong["flow_align"] is True
    base, _ = compute_recommend_score(
        strategies=["urt"],
        best_score=80,
        advice_action="buy",
        role=None,
        board_weak=False,
    )
    boosted, detail = compute_recommend_score(
        strategies=["urt"],
        best_score=80,
        advice_action="buy",
        role=None,
        board_weak=False,
        flow_align=True,
    )
    assert boosted > base
    assert detail["flow_bonus"] > 0


def test_smc_helpers_and_breadth():
    bear = {"event_key": "choch_bearish"}
    bull_ob = {
        "event_key": "bos_bullish",
        "nearest_ob_direction": "bullish",
        "nearest_ob_low": 10,
        "nearest_ob_high": 10.5,
    }
    assert event_is_bearish(bear) is True
    assert event_is_bearish({"event_key": "structure_shift_unconfirmed"}) is False
    assert close_below_bull_ob(9.8, bull_ob) is True
    assert close_below_bull_ob(10.2, bull_ob) is False
    zones = ob_buy_stop(bull_ob)
    assert zones["buy_zone"]["low"] == 10
    assert zones["stop_zone"]["price"] == 9.9
    assert flow_breadth_defense(3, 8, 2, 1) is True
    assert flow_breadth_defense(8, 3, 2, 1) is False
