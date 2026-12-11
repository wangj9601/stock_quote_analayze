"""每日复盘个股启动观察：严格结构、涨停剔除、与板块启动同语义分层。"""

from backend_core.market_review.pdf_export import _stock_startup_html
from backend_core.market_review.render import render_markdown
from backend_core.market_review.stock_startup import (
    STANCE_HOLLOW,
    STANCE_START,
    STANCE_WATCH,
    _cap,
    board_dormant,
    classify_stock_startup,
    stock_dormant,
    structure_confirmed,
)


def test_board_and_stock_dormant_proxy():
    assert board_dormant(
        board_startup_stance="启动",
        signal_key="main_uptrend",
        rotation_quadrant="leading",
    )
    assert board_dormant(
        board_startup_stance=None,
        signal_key="left_ambush",
        rotation_quadrant="leading",
    )
    assert board_dormant(
        board_startup_stance=None,
        signal_key=None,
        rotation_quadrant="lagging",
    )
    assert not board_dormant(
        board_startup_stance=None,
        signal_key="main_uptrend",
        rotation_quadrant="leading",
    )
    assert stock_dormant(board_is_dormant=True, rs_rating=80, has_recent_bull=True)
    assert stock_dormant(board_is_dormant=False, rs_rating=40, has_recent_bull=True)
    assert stock_dormant(board_is_dormant=False, rs_rating=80, has_recent_bull=False)
    assert not stock_dormant(board_is_dormant=False, rs_rating=80, has_recent_bull=True)


def test_structure_turn_and_ob_hold():
    ok, label, zone = structure_confirmed(
        same_day_choch=True,
        close=10.2,
        level=10.0,
        recent_bull={
            "event_key": "choch_bullish",
            "ob_dir": "bullish",
            "ob_low": 9.8,
            "ob_high": 10.1,
            "fvg_dir": None,
            "fvg_low": None,
            "fvg_high": None,
        },
    )
    assert ok and label == "结构转折"
    ok2, _, zone2 = structure_confirmed(
        same_day_choch=False,
        close=10.0,
        level=None,
        recent_bull={
            "event_key": "bos_bullish",
            "ob_dir": "bullish",
            "ob_low": 9.5,
            "ob_high": 10.2,
            "fvg_dir": None,
            "fvg_low": None,
            "fvg_high": None,
        },
    )
    assert ok2 and zone2 is not None
    ok3, _, _ = structure_confirmed(
        same_day_choch=False,
        close=11.0,
        level=None,
        recent_bull={
            "event_key": "bos_bullish",
            "ob_dir": "bullish",
            "ob_low": 9.5,
            "ob_high": 10.0,
            "fvg_dir": None,
            "fvg_low": None,
            "fvg_high": None,
        },
    )
    assert not ok3


def test_startup_needs_structure_and_volume():
    out = classify_stock_startup(
        dormant=True,
        board_signal_key="improve_bid",
        structure_ok=True,
        structure_label="结构转折",
        in_zone=False,
        volume_ratio=1.8,
        stock_flow=1e8,
        gms_side=None,
        is_limit_up=False,
        board_count=0,
        rs_rating=55,
    )
    assert out["stance"] == STANCE_START


def test_gms_right_without_structure_is_watch_not_start():
    out = classify_stock_startup(
        dormant=True,
        board_signal_key="improve_bid",
        structure_ok=False,
        structure_label=None,
        in_zone=False,
        volume_ratio=2.0,
        stock_flow=1e8,
        gms_side="right",
        is_limit_up=False,
        board_count=0,
        rs_rating=60,
    )
    assert out["stance"] == STANCE_WATCH
    assert "GMS右侧无结构" in out["note"]


def test_limit_up_cannot_be_startup():
    out = classify_stock_startup(
        dormant=True,
        board_signal_key="improve_bid",
        structure_ok=True,
        structure_label="结构转折",
        in_zone=True,
        volume_ratio=2.0,
        stock_flow=1e8,
        gms_side="right",
        is_limit_up=True,
        board_count=1,
        rs_rating=70,
    )
    assert out["stance"] == STANCE_WATCH
    assert "涨停/连板" in out["note"]


def test_flow_out_or_quiet_volume_is_hollow():
    out = classify_stock_startup(
        dormant=True,
        board_signal_key="improve_bid",
        structure_ok=True,
        structure_label="看涨BOS",
        in_zone=True,
        volume_ratio=2.0,
        stock_flow=-1e8,
        gms_side=None,
        is_limit_up=False,
        board_count=0,
        rs_rating=60,
    )
    assert out["stance"] == STANCE_HOLLOW
    quiet = classify_stock_startup(
        dormant=True,
        board_signal_key="improve_bid",
        structure_ok=True,
        structure_label="看涨BOS",
        in_zone=True,
        volume_ratio=0.8,
        stock_flow=1e8,
        gms_side=None,
        is_limit_up=False,
        board_count=0,
        rs_rating=60,
    )
    assert quiet["stance"] == STANCE_HOLLOW


def test_blocked_board_flow_excluded():
    assert (
        classify_stock_startup(
            dormant=True,
            board_signal_key="ebb_exit",
            structure_ok=True,
            structure_label="结构转折",
            in_zone=True,
            volume_ratio=2.0,
            stock_flow=1e8,
            gms_side=None,
            is_limit_up=False,
            board_count=0,
            rs_rating=60,
        )
        is None
    )


def test_cap_fifteen_starts():
    rows = [{"stance": STANCE_START, "volume_ratio": float(i), "net_inflow": 1, "structure_label": "x"} for i in range(20)]
    kept = _cap(rows)
    assert len(kept) == 15


def test_markdown_and_pdf_include_stock_startup():
    text = render_markdown(
        {
            "trade_date": "2026-12-11",
            "mainline_json": {
                "stock_startup": {
                    "summary": "个股启动观察：启动 1、观察 0、不确认 0。",
                    "disclaimer": "规则合成参考，非投资建议。",
                    "rows": [
                        {
                            "code": "600000",
                            "name": "测试股",
                            "stance": "启动",
                            "reason": "结构转折",
                            "board_name": "银行",
                            "board_signal": "改善承接",
                            "structure_label": "结构转折",
                            "gms_side": "left",
                            "rs_rating": 55,
                            "volume_ratio": 1.8,
                            "net_inflow_yi": 0.5,
                            "note": "量比 1.80",
                        }
                    ],
                }
            },
        }
    )
    assert "启动观察（个股）" in text
    assert "测试股" in text
    html = _stock_startup_html(None)
    assert "重算当日复盘后显示" in html
