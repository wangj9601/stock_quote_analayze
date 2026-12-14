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


def test_structure_turn_blocks_bleeding_and_later_close_back_below():
    assert screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=10.0, signal_key="bleeding"),
    ) is None
    ok = screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=11.0, compare_close=10.2, signal_key="improve_bid", role=""),
    )
    assert ok["action"] == "buy"
    assert screen_row(
        IDEA_TURN,
        _row(
            event_key="choch_bullish",
            level=10.0,
            signal_key="improve_bid",
            post_event_closes=[10.4, 9.8],
        ),
    ) is None
    held = screen_row(
        IDEA_TURN,
        _row(
            event_key="choch_bullish",
            level=10.0,
            signal_key="improve_bid",
            role="",
            post_event_closes=[10.3, 10.1],
        ),
    )
    assert held["action"] == "buy"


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


def _market(**kwargs):
    base = {
        "asof_volume": 150,
        "prior_volumes": [100] * 20,
        "prior_highs": [12] * 20,
        "raw_close": 10.2,
        "open": 10.0,
    }
    base.update(kwargs)
    return base


def test_missing_volume_or_space_does_not_downgrade():
    screened = screen_row(IDEA_TURN, _row(event_key="choch_bullish", level=10.0, signal_key="improve_bid"))
    assert screened["action"] == "buy"
    assert screened["volume"]["status"] == "uncovered"
    assert screened["space"]["status"] == "uncovered"
    assert "volume_quiet" not in screened["reasons"]
    assert "room_tight" not in screened["reasons"]


def test_right_side_needs_one_point_five_volume_and_ignores_candle():
    quiet = screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=10.0, signal_key="improve_bid", **_market(asof_volume=149, open=10.4)),
    )
    assert quiet["action"] == "watch"
    assert "volume_quiet" in quiet["reasons"]
    exact = screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=10.0, signal_key="improve_bid", **_market(asof_volume=150, open=10.4)),
    )
    assert exact["action"] == "buy"
    assert exact["volume"]["status"] == "pass"


def test_rotation_with_structure_uses_breakout_volume_without_it_uses_chase():
    structured = screen_row(
        IDEA_ROTATION,
        _row(event_key="bos_bullish", **_market(asof_volume=140)),
    )
    assert structured["action"] == "watch"
    assert "volume_quiet" in structured["reasons"]
    chase = screen_row(IDEA_ROTATION, _row(**_market(asof_volume=160)))
    assert chase["action"] == "watch"
    assert "volume_chase" in chase["reasons"]
    held = screen_row(IDEA_ROTATION, _row(**_market(asof_volume=150)))
    assert held["action"] == "buy"


def test_pullback_volume_only_downgrades_a_down_close():
    down = screen_row(
        IDEA_PULLBACK,
        _row(signal_key="main_uptrend", event_key="bos_bullish", rs_rating=85, **_market(asof_volume=160, raw_close=10.1, open=10.4)),
    )
    assert down["action"] == "watch"
    assert "volume_heavy" in down["reasons"]
    up = screen_row(
        IDEA_PULLBACK,
        _row(signal_key="main_uptrend", event_key="bos_bullish", rs_rating=85, **_market(asof_volume=160)),
    )
    assert up["action"] == "buy"
    assert up["volume"]["note"] == "放量转强"
    missing_open = screen_row(
        IDEA_PULLBACK,
        _row(signal_key="main_uptrend", event_key="bos_bullish", rs_rating=85, **_market(asof_volume=160, open=None)),
    )
    assert missing_open["action"] == "watch"
    assert "volume_heavy" in missing_open["reasons"]
    weekly = screen_row(
        IDEA_WEEKLY,
        _row(weekly_event_key="bos_bullish", role="", event_key="", **_market(asof_volume=160, raw_close=10.1, open=10.4)),
    )
    assert weekly["action"] == "watch"
    assert "volume_heavy" in weekly["reasons"]


def test_space_uses_prior_high_and_keeps_both_reasons():
    tight = screen_row(
        IDEA_TURN,
        _row(
            event_key="choch_bullish",
            level=10.0,
            signal_key="improve_bid",
            **_market(asof_volume=100, prior_highs=[10.5] * 20, raw_close=10.2),
        ),
    )
    assert tight["action"] == "watch"
    assert "volume_quiet" in tight["reasons"]
    assert "room_tight" in tight["reasons"]
    opened = screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=10.0, signal_key="improve_bid", **_market(prior_highs=[10.0] * 20)),
    )
    assert opened["action"] == "buy"
    assert opened["space"]["room"] <= 0
    exact = screen_row(
        IDEA_TURN,
        _row(
            event_key="choch_bullish",
            level=9.5,
            signal_key="improve_bid",
            compare_close=10.0,
            ob_low=9.8,
            ob_high=10.2,
            **_market(raw_close=10.0, prior_highs=[10.5] * 20),
        ),
    )
    assert exact["space"]["status"] == "pass"
    assert "room_tight" not in exact["reasons"]


def test_short_sample_stays_uncovered_and_watch_keeps_the_reason():
    short = screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=10.0, signal_key="improve_bid", **_market(prior_volumes=[100] * 9, prior_highs=[12] * 9)),
    )
    assert short["action"] == "buy"
    assert short["volume"]["status"] == "uncovered"
    assert short["space"]["status"] == "uncovered"
    watched = screen_row(IDEA_ROTATION, _row(signal_key="left_ambush", **_market(asof_volume=180)))
    assert watched["action"] == "watch"
    assert "left_ambush" in watched["reasons"]
    assert "volume_chase" in watched["reasons"]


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
    assert by_en["volume_ratio"]["value"] == "未覆盖"
    assert by_en["room_ratio"]["value"] == "未覆盖"
    assert by_en["volume_ratio"]["group"] == "量能"
    assert by_en["room_ratio"]["group"] == "空间"


# ---------------------------------------------------------------------------
# 周线不覆盖日线事件；价位统一换到截至日未复权口径
# ---------------------------------------------------------------------------

from backend_core.recommend.structure_ideas import _assemble_rows, pick_factor_series  # noqa: E402
from backend_core.recommend.structure_rules import factor_on, price_scale  # noqa: E402

ASOF = "2026-12-11"


def _ev(day, key, **kw):
    base = {
        "trade_date": day,
        "event_key": key,
        "level": None,
        "close": None,
        "ob_dir": None,
        "ob_low": None,
        "ob_high": None,
        "fvg_dir": None,
        "fvg_low": None,
        "fvg_high": None,
    }
    base.update(kw)
    return base


def _assemble(**kw):
    base = dict(
        asof=ASOF,
        by_board={"B1": {"signal_key": "improve_bid", "signal_label": "改善承接", "board_name": "板块"}},
        roles={},
        bull_events={},
        turn_events={},
        weekly_events={},
        daily_latest={},
        rs_map={},
        high_rs=set(),
        industry_of={"000001": {"board_code": "B1", "board_name": "板块"}},
        quotes={"000001": {"close": 10.2, "is_limit_up": False}},
        factors={},
        strategy_codes=set(),
        price_volume={},
    )
    base.update(kw)
    rows = _assemble_rows(**base)
    return {r["code"]: r for r in rows}


def test_bearish_weekly_does_not_replace_daily_turn_event():
    daily = _ev(ASOF, "choch_bullish", level=10.0, close=10.2)
    weekly = _ev("2026-12-05", "choch_bearish", level=12.0, close=11.0, ob_dir="bearish", ob_low=11.5, ob_high=12.5)
    rows = _assemble(turn_events={"000001": daily}, weekly_events={"000001": weekly})
    row = rows["000001"]
    assert row["event_key"] == "choch_bullish"
    assert row["level"] == 10.0
    assert row["weekly_event_key"] == "choch_bearish"
    assert row["weekly_bear"] is True
    screened = screen_row(IDEA_TURN, row)
    assert screened is not None
    action, _, position = apply_environment(
        IDEA_TURN, screened["action"], {"downgrade": False, "short_only": False, "reasons": []},
        weekly_bear=screened["weekly_bear"],
    )
    assert position == "仅短线"


def test_weekly_only_choch_is_not_a_daily_turn():
    weekly = _ev("2026-12-05", "choch_bullish", level=10.0, close=10.1, ob_dir="bullish", ob_low=10.0, ob_high=10.4)
    rows = _assemble(weekly_events={"000001": weekly})
    row = rows["000001"]
    assert row.get("event_key") is None
    assert screen_row(IDEA_TURN, row) is None
    assert screen_row(IDEA_ROTATION, dict(row, role="")) is None
    weekly_idea = screen_row(IDEA_WEEKLY, row)
    assert weekly_idea is not None
    assert weekly_idea["zone"]["source"] == "smc_ob"
    assert weekly_idea["zone"]["low"] == 10.0


def test_daily_bos_without_ob_keeps_rotation_qualification():
    daily = _ev("2026-12-09", "bos_bullish", level=9.8, close=10.0)
    weekly = _ev("2026-12-05", "bos_bullish", level=9.0, close=9.5, ob_dir="bullish", ob_low=10.0, ob_high=10.4)
    rows = _assemble(bull_events={"000001": daily}, weekly_events={"000001": weekly})
    row = rows["000001"]
    assert row["event_key"] == "bos_bullish"
    assert row["ob_low"] is None
    screened = screen_row(IDEA_ROTATION, dict(row, role=""))
    assert screened is not None
    # 日线思路不再借用周线订单块当买区
    assert "away_from_zone" in screened["reasons"]


def test_factor_forward_fill_and_scale():
    series = [("2026-01-05", 0.5), ("2026-12-08", 1.0)]
    assert factor_on(series, "2026-06-01") == 0.5
    assert factor_on(series, "2026-12-11") == 1.0
    assert factor_on(series, "2025-12-31") is None
    assert price_scale(series, "2026-12-01", "2026-12-11") == 0.5
    assert price_scale(series, "2025-12-31", "2026-12-11") == 1.0
    assert price_scale([], "2026-12-01", "2026-12-11") == 1.0


def test_levels_rebased_to_asof_after_ex_rights():
    # 12-08 十送十：事件日价位 20 左右，截至日收盘 10.2
    series = [("2026-01-05", 0.5), ("2026-12-08", 1.0)]
    daily = _ev("2026-12-04", "bos_bullish", level=19.6, close=20.4, ob_dir="bullish", ob_low=20.0, ob_high=20.8)
    rows = _assemble(bull_events={"000001": daily}, factors={"000001": series})
    row = rows["000001"]
    assert row["compare_close"] == 10.2
    assert row["level"] == 9.8
    assert (row["ob_low"], row["ob_high"]) == (10.0, 10.4)
    screened = screen_row(IDEA_ROTATION, dict(row, role=""))
    assert screened["zone"]["low"] == 10.0
    assert screened["zone"]["stop"] == 9.9


def test_prior_highs_and_volumes_rebased():
    series = [("2026-01-05", 0.5), ("2026-12-08", 1.0)]
    dates = [f"2026-11-{d:02d}" for d in range(10, 30)]
    pv = {
        "000001": {
            "open": 10.0,
            "close": 10.2,
            "volume": 200,
            "prior_dates": dates,
            "prior_highs": [21.0] * 20,
            "prior_volumes": [100] * 20,
        }
    }
    rows = _assemble(price_volume=pv, factors={"000001": series}, weekly_events={"000001": _ev("2026-12-05", "bos_bullish")})
    row = rows["000001"]
    assert row["prior_highs"] == [10.5] * 20
    assert row["prior_volumes"] == [200.0] * 20


def test_later_bearish_event_invalidates_the_bullish_one():
    from backend_core.recommend.structure_rules import select_holding_bull

    bull = _ev("2026-12-09", "bos_bullish", level=10.0)
    bear = _ev("2026-12-11", "choch_bearish", level=10.4)
    assert select_holding_bull([bull, bear]) is None
    later_bull = _ev("2026-12-11", "choch_bullish", level=10.2)
    assert select_holding_bull([bear, later_bull])["event_key"] == "choch_bullish"
    assert select_holding_bull([bull, bear, later_bull], ("choch_bullish",))["trade_date"] == "2026-12-11"


def test_aged_event_uses_event_volume_and_allows_shrink_pullback():
    quiet = dict(event_volume=160, event_prior_volumes=[100] * 20, event_offset=3)
    shrink = screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=10.0, signal_key="improve_bid", role="", **_market(asof_volume=90), **quiet),
    )
    assert shrink["action"] == "buy"
    assert shrink["volume"]["note"] == "缩量回踩"
    assert shrink["volume"]["event_ratio"] == 1.6
    heavy = screen_row(
        IDEA_PULLBACK,
        _row(
            signal_key="main_uptrend",
            event_key="bos_bullish",
            rs_rating=85,
            **_market(asof_volume=160, raw_close=10.1, open=10.4),
            **quiet,
        ),
    )
    assert "volume_heavy" in heavy["reasons"]
    weak_event = screen_row(
        IDEA_ROTATION,
        _row(event_key="bos_bullish", role="", **_market(asof_volume=90), event_volume=120, event_prior_volumes=[100] * 20, event_offset=2),
    )
    assert "volume_quiet" in weak_event["reasons"]


def test_zone_pierced_weekly_break_and_stale_week():
    pierced = screen_row(
        IDEA_ROTATION,
        _row(path_low=9.5),
    )
    assert pierced["action"] == "watch"
    assert "zone_pierced" in pierced["reasons"]
    assert screen_row(
        IDEA_WEEKLY,
        _row(weekly_event_key="bos_bullish", weekly_level=12.0, compare_close=10.2, role="", event_key=""),
    ) is None
    stale = screen_row(
        IDEA_WEEKLY,
        _row(weekly_event_key="bos_bullish", weekly_level=10.0, role="", event_key="", weekly_age_weeks=8.1),
    )
    assert stale["action"] == "watch"
    assert "weekly_stale" in stale["reasons"]
    fresh = screen_row(
        IDEA_WEEKLY,
        _row(weekly_event_key="bos_bullish", weekly_level=10.0, role="", event_key="", weekly_age_weeks=8),
    )
    assert fresh["action"] == "buy"
    assert screen_row(
        IDEA_WEEKLY,
        _row(weekly_event_key="bos_bullish", signal_key="bleeding", role="", event_key=""),
    ) is None


def test_payoff_downgrades_wide_stop_and_poor_reward_but_skips_uncovered_room():
    wide = screen_row(
        IDEA_ROTATION,
        _row(ob_low=8.0, ob_high=10.4, compare_close=10.2, **_market(raw_close=10.2, prior_highs=[11] * 20)),
    )
    assert "stop_too_wide" in wide["reasons"]
    poor = screen_row(
        IDEA_TURN,
        _row(
            event_key="choch_bullish",
            level=10.0,
            signal_key="improve_bid",
            role="",
            **_market(asof_volume=160, raw_close=10.2, prior_highs=[10.6] * 20),
        ),
    )
    assert "reward_risk_short" in poor["reasons"]
    assert "stop_too_wide" not in poor["reasons"]
    uncovered = screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=9.0, signal_key="improve_bid", role=""),
    )
    assert uncovered["action"] == "buy"
    assert uncovered["payoff"]["status"] == "pass"
    assert uncovered["space"]["status"] == "uncovered"
    assert "reward_risk_short" not in uncovered["reasons"]
    wide_only = screen_row(
        IDEA_TURN,
        _row(event_key="choch_bullish", level=9.0, signal_key="improve_bid", role="", ob_low=8.0, ob_high=10.4),
    )
    assert "stop_too_wide" in wide_only["reasons"]
    assert "reward_risk_short" not in wide_only["reasons"]


def test_board_priority_then_inflow_and_capital_sorts_before_rs():
    from backend_core.recommend.structure_rules import refine_stock_flow, select_candidate_boards

    boards = {
        "L": {"signal_key": "left_ambush", "main_net_inflow": 9e8},
        "M2": {"signal_key": "main_uptrend", "main_net_inflow": 1e8},
        "I1": {"signal_key": "improve_bid", "main_net_inflow": 5e8},
        "M1": {"signal_key": "main_uptrend", "main_net_inflow": 3e8},
        "X": {"signal_key": "bleeding", "main_net_inflow": 20e8},
    }
    assert select_candidate_boards(boards, {"main_uptrend", "improve_bid", "left_ambush"}, limit=3) == ["M1", "M2", "I1"]
    ranked = cap_idea_items(
        [
            {"code": "000002", "action": "buy", "rs_rating": 95, "role": "leader", "board_flow_rank": 4, "stock_net": 1e6},
            {"code": "000001", "action": "buy", "rs_rating": 60, "role": "mid", "board_flow_rank": 1, "stock_net": -1e6},
        ]
    )
    assert [row["code"] for row in ranked] == ["000001", "000002"]
    assert refine_stock_flow(["stock_flow_out", "board_gate_avoid"], -5e6, 1e8) == ["board_gate_avoid"]
    assert refine_stock_flow(["stock_flow_out"], -2e7, 1e8) == ["stock_flow_heavy"]
    assert refine_stock_flow(["stock_flow_out"], -2e7, None) == ["stock_flow_out"]


def test_assemble_marks_event_offset_and_pierced_path():
    dates = ["2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]
    bars = [
        {"date": day, "open": 10.0, "high": 10.4, "low": 9.4 if day == "2026-12-10" else 10.0, "close": 10.2, "volume": 100}
        for day in dates
    ]
    rows = _assemble(
        bull_events={"000001": _ev("2026-12-09", "bos_bullish", level=9.8, ob_dir="bullish", ob_low=10.0, ob_high=10.4)},
        price_volume={"000001": {"open": 10.0, "close": 10.2, "volume": 100, "amount": 1e8, "prior_dates": dates[:-1], "prior_highs": [12] * 3, "prior_volumes": [100] * 3, "bars": bars}},
    )
    row = rows["000001"]
    assert row["event_offset"] == 2
    assert row["path_low"] == 9.4
    assert row["amount"] == 1e8
    assert row["post_event_closes"] == [10.2, 10.2]


def test_pick_factor_series_uses_single_source():
    picked = pick_factor_series(
        {
            "baostock_qfq": [("2026-12-08", 1.0)],
            "akshare_sina_qfq": [("2026-12-08", 1.0), ("2026-01-05", 0.5)],
        }
    )
    assert picked == [("2026-01-05", 0.5), ("2026-12-08", 1.0)]
    assert pick_factor_series({"other": [("2026-01-01", 1.0)]}) == [("2026-01-01", 1.0)]
    assert pick_factor_series({}) == []


def test_span_low_handles_holiday_friday_weekly_label_and_incomplete_window():
    """节假日周五标签不在日线里，只要窗口覆盖到该日期，仍应正常算后续路径最低价；窗口未覆盖则返回 None。"""
    from backend_core.recommend.structure_ideas import _span_low

    bars = [
        {"date": "2026-09-29", "low": 10.2},
        {"date": "2026-09-30", "low": 10.0},  # 节前最后交易日，周线标签为 2026-10-02（节假日周五）
        {"date": "2026-10-08", "low": 9.6},
        {"date": "2026-10-09", "low": 9.8},
    ]
    assert _span_low(bars, "2026-10-02", "2026-10-09") == 9.6
    # 窗口最早日 2026-09-29 晚于事件日 2026-09-01，区间残缺 -> None
    assert _span_low(bars, "2026-09-01", "2026-10-09") is None
