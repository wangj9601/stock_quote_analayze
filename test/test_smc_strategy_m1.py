# -*- coding: utf-8 -*-
"""SMC 独立策略 M1 单元测试：ORM/配置管理、3类买点+评分、3模式出场、evaluate_one/range 一致性。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend_api.models import (
    SMCBacktestTask,
    SMCBacktestTrade,
    SMCSignalTrace,
    SMCStrategyConfig,
)
from backend_core.strategies.smc import (
    SMC_BOS_PULLBACK,
    SMC_CHOCH_EXIT,
    SMC_IDM_REVERSAL,
    SMC_RETEST_CONFIRM,
    SMC_SETUP,
    SMC_STOP,
    SMC_TP2_LIQ,
    SMC_TRAIL,
    SMCConfigManager,
)
from backend_core.strategies.smc.defense_exit import simulate_trade_exit
from backend_core.strategies.smc.entry_detector import detect_entry
from backend_core.strategies.smc.strategy_engine import evaluate_one, evaluate_range


def _make_db():
    eng = create_engine("sqlite:///:memory:")
    for model in (SMCStrategyConfig, SMCSignalTrace, SMCBacktestTask, SMCBacktestTrade):
        model.__table__.create(bind=eng, checkfirst=True)
    return sessionmaker(bind=eng)()


def test_config_manager_crud_and_default_switch():
    db = _make_db()
    try:
        cm = SMCConfigManager()
        c0 = cm.ensure_default_config(db)
        assert c0.is_default is True
        assert c0.name == "SMC默认基线"

        c1 = cm.create_config(
            db,
            name="SMC激进版",
            version_label="v1.1",
            config_params={"enable_bos_pullback": True, "min_score": 65.0},
            is_default=True,
        )
        assert c1.is_default is True
        db.refresh(c0)
        assert c0.is_default is False

        upd = cm.update_config(db, c1.id, description="测试更新", precompute_enabled=True)
        assert upd.description == "测试更新"
        assert upd.precompute_enabled is True
        d = cm.row_to_dict(upd)
        assert d["config_params"]["enable_bos_pullback"] is True
        assert d["config_params"]["min_score"] == 65.0

        assert cm.delete_config(db, c0.id) is True
        assert len(cm.list_configs(db)) == 1
    finally:
        db.close()


def _base_setup(**overrides):
    base = {
        "ok": True,
        "setup_ok": True,
        "asof": "2026-12-10",
        "close": 11.0,
        "weekly_bear": False,
        "event": {"event_key": "choch_bullish", "type": "choch", "direction": "bullish"},
        "displacement": {"kind": "fvg"},
        "zone": {"kind": "ob_fvg_overlap", "low": 10.6, "high": 11.1},
        "zone_distance_pct": 0.0,
        "retest": {"value": "waiting", "confirmation": {"confirmed": False, "pattern": None}},
        "retest_value": "waiting",
        "trade_plan": {"valid": True, "stop_loss": 10.4, "risk_pct": 5.45, "tp1": 12.0, "tp2": 13.0, "rr_tp2": 3.33},
        "idm_hint": {"detected": False, "mode": None},
        "sweep_resonance": True,
    }
    base.update(overrides)
    return base


def test_entry_detector_three_buy_signals_setup_fallback_and_weekly_penalty():
    bars = [
        {"date": f"2026-12-0{i}", "open": 10.5, "high": 11.0, "low": 10.3, "close": 10.8, "volume": 2000.0}
        for i in range(1, 6)
    ] + [{"date": "2026-12-10", "open": 10.8, "high": 11.2, "low": 10.6, "close": 11.0, "volume": 1200.0}]

    # 1) 未回踩、无 post_sweep_idm -> 落入 SMC_SETUP 观察层（不追高 CHOCH）
    r_setup = detect_entry(_base_setup(), bars)
    assert r_setup["setup_ok"] is True
    assert r_setup["entry_signal"] is False
    assert r_setup["signal_type"] == SMC_SETUP

    # 2) 主买点：SMC_RETEST_CONFIRM（回踩守住 + Pin Bar 确认 + 盈亏比达标）
    r_retest = detect_entry(
        _base_setup(
            retest_value="held",
            retest={"value": "held", "confirmation": {"confirmed": True, "pattern": "pin_bar_bull"}},
        ),
        bars,
    )
    assert r_retest["entry_signal"] is True
    assert r_retest["signal_type"] == SMC_RETEST_CONFIRM
    assert r_retest["score"] >= 85.0

    # 3) 次买点：SMC_IDM_REVERSAL（Sweep + post_sweep_idm + CHOCH + 距价区可控）
    r_idm = detect_entry(
        _base_setup(
            retest_value="waiting",
            idm_hint={"detected": True, "mode": "post_sweep_idm"},
            zone_distance_pct=3.5,
        ),
        bars,
    )
    assert r_idm["entry_signal"] is True
    assert r_idm["signal_type"] == SMC_IDM_REVERSAL

    # 4) 延续买点：SMC_BOS_PULLBACK（默认关，打开开关后触发）
    bos_setup = _base_setup(
        event={"event_key": "bos_bullish", "type": "bos", "direction": "bullish"},
        zone={"kind": "ob", "low": 10.6, "high": 11.1},
        retest_value="held",
        retest={"value": "held", "confirmation": {"confirmed": True, "pattern": "engulfing_bull"}},
    )
    assert detect_entry(bos_setup, bars)["entry_signal"] is False
    r_bos = detect_entry(bos_setup, bars, config={"enable_bos_pullback": True})
    assert r_bos["entry_signal"] is True
    assert r_bos["signal_type"] == SMC_BOS_PULLBACK

    # 5) 周线看跌扣分
    r_wb = detect_entry(_base_setup(weekly_bear=True), bars)
    assert r_wb["score"] < r_setup["score"]


def test_defense_exit_hit_rate_risk_and_structure_modes():
    # 1) hit_rate 命中 10%
    res_hr = simulate_trade_exit(
        [
            {"date": "2026-12-11", "high": 10.5, "low": 9.8, "close": 10.2},
            {"date": "2026-12-12", "high": 11.1, "low": 10.1, "close": 10.9},
        ],
        entry_price=10.0,
        exit_mode="hit_rate",
        target_pct=0.10,
    )
    assert res_hr["exit_reason"] == "target_hit"
    assert res_hr["is_win"] is True

    # 2) risk_exit 止损
    res_risk = simulate_trade_exit(
        [{"date": "2026-12-11", "high": 10.1, "low": 9.3, "close": 9.4}],
        entry_price=10.0,
        stop_loss=9.5,
        exit_mode="risk_exit",
    )
    assert res_risk["exit_reason"] == "stop_loss"
    assert res_risk["signal_type"] == SMC_STOP
    assert res_risk["is_win"] is False

    # 3) structure_exit：看跌 CHOCH 离场
    res_choch = simulate_trade_exit(
        [
            {"date": "2026-12-11", "high": 10.4, "low": 9.9, "close": 10.3},
            {"date": "2026-12-12", "high": 10.3, "low": 9.7, "close": 9.8},
        ],
        entry_price=10.0,
        stop_loss=9.5,
        tp1=11.0,
        tp2=12.0,
        exit_mode="structure_exit",
        bearish_choch_dates={"2026-12-12"},
    )
    assert res_choch["exit_reason"] == "bearish_choch"
    assert res_choch["signal_type"] == SMC_CHOCH_EXIT

    # 4) structure_exit：先触 TP1 上移止损至成本，次日回落触发保本止损
    res_be = simulate_trade_exit(
        [
            {"date": "2026-12-11", "high": 11.2, "low": 10.0, "close": 10.8},  # 触及 TP1=11.0
            {"date": "2026-12-12", "high": 10.7, "low": 9.8, "close": 9.95},  # 跌破保本位 10.0
        ],
        entry_price=10.0,
        stop_loss=9.4,
        tp1=11.0,
        tp2=12.5,
        exit_mode="structure_exit",
    )
    assert res_be["tp1_reached"] is True
    assert res_be["exit_reason"] == "breakeven_stop"
    assert res_be["signal_type"] == SMC_STOP

    # 5) structure_exit：触及 TP2 流动性止盈
    res_tp2 = simulate_trade_exit(
        [{"date": "2026-12-11", "high": 12.6, "low": 10.0, "close": 12.2}],
        entry_price=10.0,
        stop_loss=9.4,
        tp1=11.0,
        tp2=12.5,
        exit_mode="structure_exit",
    )
    assert res_tp2["exit_reason"] == "tp2_liquidity"
    assert res_tp2["signal_type"] == SMC_TP2_LIQ
    assert res_tp2["return_pct"] == 25.0

    # 6) structure_exit：触及 TP1 后跌破跟踪 MA10
    res_trail = simulate_trade_exit(
        [
            {"date": "2026-12-11", "high": 11.2, "low": 10.5, "close": 11.0},  # 触 TP1
            {"date": "2026-12-12", "high": 11.1, "low": 10.2, "close": 10.3},  # 仍在成本上，但跌破 MA10(~10.8)
        ],
        entry_price=10.0,
        stop_loss=9.4,
        tp1=11.0,
        tp2=13.0,
        exit_mode="structure_exit",
        closes_before=[10.8] * 9,
        config={"exit": {"trail_ma_period": 10}},
    )
    assert res_trail["exit_reason"] == "ma_trail"
    assert res_trail["signal_type"] == SMC_TRAIL


def test_evaluate_range_consistent_with_evaluate_one_and_excludes_st():
    base = date(2025, 1, 1)
    bars = []
    # 构造包含明显波段与反弹的 60 根日线
    prices = [
        15.0, 14.8, 14.5, 14.2, 13.8, 13.5, 13.9, 14.3, 14.6, 14.1,
        13.6, 13.2, 12.8, 12.4, 12.1, 12.5, 12.9, 13.2, 12.7, 12.2,
        11.8, 11.5, 11.2, 11.0, 11.4, 11.8, 12.1, 11.6, 11.2, 10.9,
        10.7, 10.5, 10.4, 10.6, 10.9, 11.2, 11.0, 10.6, 10.3, 10.2,
        10.5, 10.9, 11.4, 12.0, 12.4, 12.2, 11.9, 11.6, 11.4, 11.8,
        12.2, 12.6, 12.5, 12.1, 11.9, 12.3, 12.8, 13.1, 13.0, 13.4,
    ]
    for i, px in enumerate(prices):
        bars.append(
            {
                "date": (base + timedelta(days=i)).isoformat(),
                "open": round(px - 0.1, 2),
                "high": round(px + 0.25, 2),
                "low": round(px - 0.25, 2),
                "close": round(px, 2),
                "volume": 1500.0,
            }
        )

    target_dates = [bars[i]["date"] for i in range(42, len(bars))]
    range_rows = evaluate_range(bars, target_dates, code="600001", name="测试股")
    one_rows = []
    for i in range(42, len(bars)):
        r = evaluate_one(bars[: i + 1], code="600001", name="测试股", trade_date=bars[i]["date"])
        if r is not None:
            one_rows.append(r)

    assert [(r["trade_date"], r["signal_type"], r["score"]) for r in range_rows] == [
        (r["trade_date"], r["signal_type"], r["score"]) for r in one_rows
    ]

    # ST 股默认被过滤
    assert evaluate_range(bars, target_dates, code="600001", name="*ST测试") == []
