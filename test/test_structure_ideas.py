"""结构资金四条思路的筛选、降级和截断。"""

from backend_core.recommend.structure_rules import (
    IDEA_PULLBACK,
    IDEA_ROTATION,
    IDEA_TURN,
    IDEA_WEEKLY,
    apply_environment,
    cap_idea_items,
    screen_row,
)


def _row(**kwargs):
    base = {
        "signal_key": "improve_bid",
        "signal_label": "改善承接",
        "role": "leader",
        "event_key": "",
        "compare_close": 10.2,
        "ob_dir": "bullish",
        "ob_low": 10.0,
        "ob_high": 10.4,
        "rs_rating": 70,
        "is_limit_up": False,
    }
    base.update(kwargs)
    return base


def test_rotation_repair_leader_in_zone_is_buy():
    screened = screen_row(IDEA_ROTATION, _row())
    assert screened["action"] == "buy"
    assert screened["zone"]["source"] == "smc_ob"


def test_rotation_repair_drops_low_rs_and_keeps_missing():
    assert screen_row(IDEA_ROTATION, _row(rs_rating=40)) is None
    kept = screen_row(IDEA_ROTATION, _row(rs_rating=None))
    assert kept["action"] == "buy"


def test_left_ambush_stays_watch_until_improving():
    screened = screen_row(IDEA_ROTATION, _row(signal_key="left_ambush"))
    assert screened["action"] == "watch"
    assert "left_ambush" in screened["reasons"]


def test_structure_turn_requires_held_break_and_blocks_bleeding():
    assert screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=10.0, signal_key="bleeding"),
    ) is None
    ok = screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=10.0, signal_key="improve_bid", role=""),
    )
    assert ok["action"] == "buy"
    assert screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=11.0, compare_close=10.2, signal_key="improve_bid"),
    ) is None


def test_pullback_rs_and_weekly_environment():
    low_rs = screen_row(
        IDEA_PULLBACK,
        _row(signal_key="main_uptrend", event_key="bos_bullish", rs_rating=70),
    )
    assert low_rs is None
    missing = screen_row(
        IDEA_PULLBACK,
        _row(signal_key="main_uptrend", event_key="bos_bullish", rs_rating=None),
    )
    assert missing["action"] == "watch"
    assert "rs_missing" in missing["reasons"]

    action, reasons, position = apply_environment(
        IDEA_PULLBACK,
        "buy",
        {"downgrade": False, "short_only": True, "reasons": []},
    )
    assert action == "watch"
    assert "midlong_avoid_medium" in reasons
    assert position is None

    action, reasons, position = apply_environment(
        IDEA_ROTATION,
        "buy",
        {"downgrade": False, "short_only": True, "reasons": []},
    )
    assert action == "buy"
    assert position == "仅短线"

    action, _, position = apply_environment(
        IDEA_TURN,
        "buy",
        {"downgrade": False, "short_only": False, "reasons": []},
        weekly_bear=True,
    )
    assert action == "buy"
    assert position == "仅短线"


def test_weekly_needs_bullish_week_and_zone():
    screened = screen_row(
        IDEA_WEEKLY,
        _row(weekly_event_key="bos_bullish", role="", event_key=""),
    )
    assert screened["action"] == "buy"
    bearish_day = screen_row(
        IDEA_WEEKLY,
        _row(weekly_event_key="bos_bullish", daily_bearish=True, role=""),
    )
    assert bearish_day["action"] == "watch"


def test_cap_keeps_eight_each_and_separate_rows():
    items = []
    for i in range(12):
        items.append({"code": f"{i:06d}", "action": "buy", "rs_rating": 90 - i, "role": "leader"})
        items.append({"code": f"9{i:05d}", "action": "watch", "rs_rating": 60, "role": "mid"})
    capped = cap_idea_items(items)
    assert sum(1 for row in capped if row["action"] == "buy") == 8
    assert sum(1 for row in capped if row["action"] == "watch") == 8
    assert capped[0]["rs_rating"] == 90


def test_structure_detail_keeps_english_with_chinese_and_values():
    from backend_core.recommend.indicator_detail import build_structure_indicators

    rows = build_structure_indicators(
        {
            "idea_key": "rotation_repair",
            "idea_name": "轮动修复",
            "signal_key": "left_ambush",
            "signal_label": "左侧潜伏",
            "role": "leader",
            "role_label": "龙头",
            "rs_rating": 62,
            "event_key": "bos_bullish",
            "event_date": "2026-12-04",
            "level": 10.1,
            "compare_close": 10.2,
            "ob_dir": "bullish",
            "ob_low": 10.0,
            "ob_high": 10.4,
            "is_limit_up": False,
            "strategy_overlap": True,
        },
        {
            "evidence": {
                "signal_level": "watch",
                "gate_short": "回避",
                "gate_mid": "可配",
                "style_index": {"ts_code": "000001.SH", "name": "上证指数"},
                "style_stance": "bear",
                "style_smc_bear": False,
                "stock_smc_bear": False,
                "below_bull_ob": False,
                "stock_flow": -125000000,
                "stock_flow_out": True,
            }
        },
        {"low": 10.0, "high": 10.4, "source": "smc_ob", "stop": 9.9},
        ["left_ambush", "away_from_zone", "board_gate_avoid"],
        action="watch",
        position="观察",
    )
    by_en = {row["en"]: row for row in rows}
    assert by_en["bos_bullish"]["zh"].startswith("看涨结构突破")
    assert by_en["RS Rating"]["value"] == "62"
    assert "50" in by_en["RS Rating"]["param"]
    assert by_en["left_ambush"]["zh"]
    assert by_en["main_net_inflow"]["value"].endswith("亿元")
    assert by_en["000001.SH"]["zh"] == "风格指数"
    assert by_en["gate_short"]["value"] == "回避"
