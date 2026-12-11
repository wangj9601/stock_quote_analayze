"""每日复盘启动观察：低迷后的拐头，不改主线上榜。"""

from unittest.mock import MagicMock

from backend_core.market_review.pdf_export import _startup_html
from backend_core.market_review.render import render_markdown
from backend_core.market_review.startup import (
    STANCE_HOLLOW,
    STANCE_START,
    STANCE_WATCH,
    _cap,
    _select_rows,
    build_startup_watch,
    classify_startup_candidate,
    long_windows_weak,
    previous_quadrant,
)


def _windows(*pairs):
    return [{"window": window, "env": env} for window, env in pairs]


def test_previous_quadrant_ignores_asof_and_later_days():
    points = [
        {"trade_date": "2026-12-09", "quadrant": "lagging"},
        {"trade_date": "2026-12-10", "quadrant": "improving"},
        {"trade_date": "2026-12-11", "quadrant": "leading"},
    ]
    assert previous_quadrant(points, "2026-12-11") == "improving"
    assert previous_quadrant(points, "2026-12-10") == "lagging"


def test_long_windows_weak_uses_120_and_60():
    assert long_windows_weak(_windows((120, "weak"), (60, "neutral")))
    assert not long_windows_weak(_windows((120, "strong"), (60, "neutral")))
    assert not long_windows_weak(_windows((10, "weak"), (5, "weak")))


def test_improve_bid_after_lagging_is_startup():
    out = classify_startup_candidate(
        signal_key="improve_bid",
        today_quadrant="improving",
        prior_quadrant="lagging",
        trend_label="长弱短强",
        long_weak=True,
    )
    assert out["stance"] == STANCE_START
    assert "短线反抽，中长线不配" in out["slope_note"]


def test_still_lagging_with_inflow_is_watch_not_startup():
    out = classify_startup_candidate(
        signal_key="left_ambush",
        today_quadrant="lagging",
        prior_quadrant="lagging",
        trend_label="中弱延续",
        long_weak=True,
    )
    assert out["stance"] == STANCE_WATCH
    assert out["slope_note"] == "中弱延续"


def test_one_day_dip_from_strength_is_not_a_start():
    assert (
        classify_startup_candidate(
            signal_key="left_ambush",
            today_quadrant="lagging",
            prior_quadrant="leading",
            trend_label="中强短修",
            long_weak=False,
        )
        is None
    )
    assert (
        classify_startup_candidate(
            signal_key="improve_bid",
            today_quadrant="improving",
            prior_quadrant="leading",
            trend_label="中性强",
            long_weak=False,
        )
        is None
    )


def test_long_weak_keeps_improving_board_even_if_yesterday_already_turned():
    out = classify_startup_candidate(
        signal_key="improve_bid",
        today_quadrant="improving",
        prior_quadrant="improving",
        trend_label="中弱短稳",
        long_weak=True,
    )
    assert out["stance"] == STANCE_START


def test_hollow_repair_is_not_confirmed():
    out = classify_startup_candidate(
        signal_key="improve_hollow",
        today_quadrant="improving",
        prior_quadrant="lagging",
        trend_label="短线转强",
        long_weak=False,
    )
    assert out["stance"] == STANCE_HOLLOW
    assert out["slope_note"].startswith("位置在修、资金没跟")


def test_full_strength_and_main_uptrend_stay_out():
    assert (
        classify_startup_candidate(
            signal_key="improve_bid",
            today_quadrant="improving",
            prior_quadrant="lagging",
            trend_label="全面走强",
            long_weak=False,
        )
        is None
    )
    assert (
        classify_startup_candidate(
            signal_key="main_uptrend",
            today_quadrant="leading",
            prior_quadrant="lagging",
            trend_label="长弱短强",
            long_weak=True,
        )
        is None
    )


def test_cap_keeps_eight_starts():
    rows = [
        {"stance": STANCE_START, "net_inflow": float(i), "change_percent": 1}
        for i in range(10)
    ]
    kept = _cap(rows)
    assert len(kept) == 8
    assert kept[0]["net_inflow"] == 9


def test_select_rows_marks_short_bounce_from_real_slopes():
    item = {
        "board_code": "880001",
        "board_name": "测试行业",
        "signal_key": "improve_bid",
        "signal_label": "改善承接",
        "rotation_quadrant": "improving",
        "rotation_label": "改善",
        "change_percent": 2.4,
        "main_net_inflow": 2e8,
        "main_net_yi": 2.0,
    }
    points = {
        "880001": [
            {"trade_date": "2026-12-10", "quadrant": "lagging"},
            {"trade_date": "2026-12-11", "quadrant": "improving"},
        ]
    }
    slopes = {
        120: {"880001": {"sector_slope": -0.002, "slope_r2": 0.8}},
        60: {"880001": {"sector_slope": -0.002, "slope_r2": 0.8}},
        10: {"880001": {"sector_slope": 0.004, "slope_r2": 0.9}},
        5: {"880001": {"sector_slope": 0.005, "slope_r2": 0.9}},
    }
    rows = _select_rows([item], points, slopes, asof="2026-12-11", board_kind="industry")
    assert len(rows) == 1
    assert rows[0]["stance"] == STANCE_START
    assert rows[0]["trend_label"] == "长弱短强"
    assert "短线反抽，中长线不配" in rows[0]["slope_note"]


def test_missing_fund_flow_is_uncovered_and_does_not_invent_rows():
    db = MagicMock()
    result = MagicMock()
    result.mappings.return_value.all.return_value = []
    db.execute.return_value = result
    pack = build_startup_watch(db, "2026-12-11")
    assert pack["rows"] == []
    assert pack["industry"]["covered"] is False
    assert pack["concept"]["covered"] is False
    assert "未覆盖" in pack["summary"]
    assert "主升确认不在此列" in pack["summary"]


def test_markdown_and_pdf_show_startup_section():
    text = render_markdown(
        {
            "trade_date": "2026-12-11",
            "mainline_json": {
                "startup": {
                    "summary": "行业：启动 1、观察 0、不确认 0。",
                    "rows": [
                        {
                            "board_kind": "industry",
                            "board_name": "测试行业",
                            "stance": "启动",
                            "signal_label": "改善承接",
                            "change_percent": 1.2,
                            "net_inflow_yi": 0.8,
                            "slope_note": "短线反抽，中长线不配",
                        }
                    ],
                }
            },
        }
    )
    assert "启动观察" in text
    assert "测试行业" in text
    assert "改善承接" in text
    html = _startup_html(None)
    assert "重算当日复盘后显示" in html
