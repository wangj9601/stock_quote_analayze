# -*- coding: utf-8 -*-
"""阶段三（P2）：L2 通用出场积木库（primitives）及 SMC / GMS / SBBR 增强专项单元测试。"""

from __future__ import annotations

import pytest

from backend_core.strategies.exit_engine import CostConfig, PositionState
from backend_core.strategies.exit_engine.primitives import (
    calc_atr_initial_stop,
    calc_chandelier_stop,
    calc_historical_atr,
    evaluate_partial_take_profit,
    evaluate_time_stop,
    resolve_market_regime,
    scale_exit_params_by_regime,
    should_extend_horizon,
    step_r_multiple_protection,
    step_tiered_ratchet_stop,
)
from backend_core.strategies.gms.backtest_runner import _simulate_trade_exit as gms_simulate_exit
from backend_core.strategies.sbbr.backtest_runner import _simulate_trades as sbbr_simulate_trades
from backend_core.strategies.smc.defense_exit import simulate_trade_exit as smc_simulate_exit


def test_l2_atr_stop_and_chandelier_primitives():
    prior = [
        {"high": 10.2, "low": 9.8, "close": 10.0}
        for _ in range(16)
    ]
    atr = calc_historical_atr(prior, period=14)
    assert atr == pytest.approx(0.4, abs=1e-6)
    # 10.0 - 2.0 * 0.4 = 9.2 (8% 封顶内)
    stop = calc_atr_initial_stop(entry_price=10.0, atr=atr, atr_k=2.0, max_loss_pct=0.08, min_loss_pct=0.02)
    assert stop == pytest.approx(9.2, abs=1e-6)
    # 吊灯止损：12.0 - 2.5 * 0.4 = 11.0
    ch = calc_chandelier_stop(running_high=12.0, atr=atr, atr_k=2.5)
    assert ch == pytest.approx(11.0, abs=1e-6)


def test_l2_r_multiple_arm_threshold_and_tiered_ratchet():
    # 未达 trail_arm_r=1.0R 前，即使 trail_pct=0.05 很紧也不提前抬升止损
    r_before = step_r_multiple_protection(
        entry_price=10.0,
        initial_risk=0.6,
        running_high=10.4,  # +0.67R < 1.0R
        current_stop=9.4,
        trail_pct=0.05,
        trail_arm_r=1.0,
        breakeven_trigger_r=1.0,
    )
    assert r_before["trail_armed"] is False
    assert r_before["stop_price"] == pytest.approx(9.4, abs=1e-6)

    # 达到 +2.0R 后，锁盈至 +0.5R(10.3) 并武装移动跟踪
    r_after = step_r_multiple_protection(
        entry_price=10.0,
        initial_risk=0.6,
        running_high=11.5,  # +2.5R
        current_stop=9.4,
        trail_pct=0.05,  # 11.5*0.95 = 10.925 > 10.3
        trail_arm_r=1.0,
        breakeven_trigger_r=1.0,
        profit_lock_trigger_r=2.0,
        profit_lock_r=0.5,
    )
    assert r_after["trail_armed"] is True
    assert r_after["stop_price"] == pytest.approx(10.925, abs=1e-4)

    # 分档棘轮：浮盈 +22% 匹配 2.5% 回撤档位
    tiers = [{"min_gain": 0.20, "trail_pct": 0.025}, {"min_gain": 0.10, "trail_pct": 0.04}]
    rt = step_tiered_ratchet_stop(
        entry_price=10.0,
        running_high=12.2,
        current_stop=10.0,
        arm_gain_pct=0.065,
        tiers=tiers,
    )
    assert rt["armed"] is True
    assert rt["effective_drawdown_pct"] == pytest.approx(0.025, abs=1e-4)
    assert rt["stop_price"] == pytest.approx(12.2 * 0.975, abs=1e-4)


def test_l2_partial_tp_time_manager_and_regime_scaler():
    pos = PositionState(code="600001", entry_date="2026-01-02", entry_price=10.0, stop_price=9.4)
    dec = evaluate_partial_take_profit(pos, bar_high=11.1, target_price=11.0, partial_ratio=0.5)
    assert dec.action == "partial"
    assert dec.fraction == pytest.approx(0.5)
    assert pos.stop_price == pytest.approx(10.0)

    assert evaluate_time_stop(bars_held=15, entry_price=10.0, last_close=10.1, max_hold_without_progress=15, min_gain_pct=0.03) == "time_stop"
    assert evaluate_time_stop(bars_held=5, entry_price=10.0, last_close=9.5, max_hold_without_progress=15, recent_closes=[10.0, 9.9, 9.7, 9.5], consecutive_down_days=3, down_streak_min_loss_pct=0.04) == "time_stop_down_streak"
    assert should_extend_horizon(bars_held=10, base_horizon_days=10, extend_horizon_days=20, entry_price=10.0, last_close=10.4, extend_min_gain_pct=0.03) is True

    bull_closes = [100.0 + i * 0.5 for i in range(70)]
    bear_closes = [150.0 - i * 0.5 for i in range(70)]
    assert resolve_market_regime(bull_closes) == "bull"
    assert resolve_market_regime(bear_closes) == "bear"
    scaled_bear = scale_exit_params_by_regime({"stop_loss_pct": 0.08, "trail_pct": 0.10, "time_stop_bars": 20}, "bear")
    assert scaled_bear["stop_loss_pct"] == pytest.approx(0.05)
    assert scaled_bear["trail_pct"] == pytest.approx(0.05)
    assert scaled_bear["time_stop_bars"] == 10


def test_smc_p2_tp1_partial_exit_and_time_stop():
    """验证 SMC P2：1) TP1 分批平 50% + 余仓保本回落，最终锁住正收益；2) 未达 TP1 满 10 日滞涨触发 time_stop。"""
    # 1) TP1=11.0 平 50%，随后跌回 10.0 触发保本止损 -> 加权均价 10.5 (+5.0%)
    bars_partial = [
        {"date": "2026-01-02", "open": 10.1, "high": 11.2, "low": 10.0, "close": 10.8},  # 触及 TP1=11.0，平 50% + 抬保本至 10.0
        {"date": "2026-01-03", "open": 10.5, "high": 10.6, "low": 9.8, "close": 10.0},   # 触发保本止损，余仓 50% 按 10.0 平
    ]
    res_p = smc_simulate_exit(
        bars_partial,
        entry_price=10.0,
        stop_loss=9.2,
        tp1=11.0,
        tp2=13.0,
        exit_mode="structure_exit",
        horizon_days=10,
        closes_before=[10.0] * 10,
        config={"exit": {"tp1_partial_exit_enabled": True, "tp1_partial_ratio": 0.5}},
    )
    assert res_p["partial_taken"] is True
    assert res_p["exit_reason"] == "breakeven_stop"
    assert res_p["exit_price"] == pytest.approx(10.5, abs=1e-2)
    assert res_p["gross_return_pct"] == pytest.approx(5.0, abs=1e-2)

    # 2) 滞涨 5 日触发 time_stop
    bars_flat = [
        {"date": f"2026-01-{i + 2:02d}", "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.05}
        for i in range(8)
    ]
    res_ts = smc_simulate_exit(
        bars_flat,
        entry_price=10.0,
        stop_loss=9.2,
        tp1=11.5,
        tp2=13.0,
        exit_mode="structure_exit",
        horizon_days=20,
        closes_before=[10.0] * 10,
        config={"exit": {"time_stop_days": 5, "time_stop_min_gain_pct": 0.02}},
    )
    assert res_ts["exit_reason"] == "time_stop"
    assert res_ts["hold_days"] == 5


def test_gms_p2_trail_arm_r_prevents_early_whipsaw():
    """验证 GMS P2：开启 trail_arm_r=1.0 后，未盈利前不被紧移动跟踪提前洗出。"""
    bars = [
        {"date": "2026-01-02", "open": 10.0, "high": 10.3, "low": 9.9, "close": 10.1},  # 入场日，高点 10.3 (+0.5R)
        {"date": "2026-01-03", "open": 10.0, "high": 10.1, "low": 9.65, "close": 9.8},  # 跌至 9.65（未破初始 9.4，但破 10.3*0.95=9.785）
        {"date": "2026-01-04", "open": 9.9, "high": 11.2, "low": 9.9, "close": 11.0},   # 后续大涨
    ]
    common = dict(
        entry_open=10.0,
        bars=bars,
        target_pct=0.20,
        stop_loss_pct=0.06,  # 初始止损 9.4 (1R=0.6)
        commission_bps=0.0,
        slippage_bps=0.0,
        atr_period=14,
        init_stop_atr_k=2.0,
        trail_stop_mode="percent",
        trail_atr_k=3.0,
        trail_pct=0.05,  # 紧跟踪 5%
        breakeven_trigger_r=1.0,
        profit_lock_trigger_r=2.0,
        profit_lock_r=0.5,
        partial_take_profit_r=2.0,
        partial_take_ratio=0.0,
        time_stop_bars=15,
    )
    # 旧行为 trail_arm_r=0.0：Day 2 被 9.785 扫损
    r_old = gms_simulate_exit(**common, trail_arm_r=0.0)
    assert r_old["exit_reason"] == "止损"
    assert r_old["exit_date"] == "2026-01-03"

    # P2 新行为 trail_arm_r=1.0：Day 2 未达 +1R 不抬跟踪线，顺利扛过洗盘吃到 Day 3 大涨
    r_new = gms_simulate_exit(**common, trail_arm_r=1.0)
    assert r_new["exit_date"] == "2026-01-04"
    assert r_new["pnl_pct"] > 0.08


def test_sbbr_p2_time_stop_clears_zombie_position():
    """验证 SBBR P2：开启 exit.time_stop_days 后，横盘滞涨持仓提前触发 time_stop 释放槽位。"""
    bars = [
        {"date": f"2026-01-{i + 1:02d}", "open": 10.0, "high": 10.15, "low": 9.9, "close": 10.05, "turnover_rate": 1.5}
        for i in range(15)
    ]
    sample = {
        "code": "000001",
        "name": "测试股",
        "date": "2026-01-01",
        "entry_low": 9.5,
        "defense_buffer_pct": 0.03,
        "sbbr_score": 80.0,
    }
    cfg = {
        "defense": {"breakeven_trigger_pct": 0.15, "trailing_trigger_pct": 0.30, "trailing_drawdown_pct": 0.10},
        "exit": {
            "space_pcts": [0.40],
            "high_consolidate_days": 30,
            "turnover_sum_pct": 500.0,
            "time_stop_days": 6,
            "time_stop_min_gain_pct": 0.03,
        },
        "position": {"max_open_positions": 3, "probe_pct": 50.0},
        "backtest": {"commission_bps": 0.0, "slippage_bps": 0.0},
    }
    res = sbbr_simulate_trades(
        loader=None,
        samples=[sample],
        horizon=14,
        target_pct=0.50,
        cfg=cfg,
        bars_cache={"000001": bars},
    )
    assert res["total_trades"] == 1
    assert res["details_preview"][0]["exit_reason"] == "time_stop"
    assert res["details_preview"][0]["exit_date"] == "2026-01-08"


def test_csb_p2_profit_lock_partial_and_atr_giveback():
    """验证 CSB P2：开启 profit_lock_partial_ratio=0.4 与 use_atr_giveback 后，触发利润保护先平 40% 锁利并按加权价结算。"""
    from backend_core.strategies.csb.defense_exit import evaluate_structure_exit_rules as csb_struct_exit

    prior = [{"date": f"2025-12-{i + 1:02d}", "high": 10.2, "low": 9.8, "close": 10.0, "volume": 1000, "turnover_rate": 2.0} for i in range(20)]
    future = [
        {"date": "2026-01-02", "open": 10.0, "high": 11.2, "low": 9.9, "close": 11.1, "volume": 1200, "turnover_rate": 2.2},  # 入场日冲高 +12%
        {"date": "2026-01-03", "open": 11.0, "high": 11.1, "low": 10.5, "close": 10.6, "volume": 1000, "turnover_rate": 1.8},  # 次日进入 profit_locked (+10%平40%=11.0)，且从11.2回撤>ATR*2(8%)? 11.2*0.92=10.304未破，继续持有
        {"date": "2026-01-04", "open": 10.5, "high": 10.6, "low": 10.1, "close": 10.2, "volume": 1000, "turnover_rate": 1.8},  # 跌破回撤线触发 ma_trail，余仓 60% 按 10.2 平
    ]
    res = csb_struct_exit(
        entry_price=10.0,
        entry_low=9.5,
        channel_upper=9.9,
        bars_after_entry=future,
        signal_date="2026-01-01",
        config={
            "defense": {
                "profit_lock_gain": 0.10,
                "profit_lock_floor_pct": 0.05,
                "profit_lock_giveback_pct": 0.08,
                "profit_lock_partial_ratio": 0.40,
                "use_atr_giveback": True,
                "atr_giveback_mult": 2.0,
                "distribution_min_gain": 0.50,
            }
        },
        prior_bars=prior,
        signal_type="CSB_LPS",
        min_hold_bars=1,
    )
    assert res.get("partial_taken") is True
    assert res.get("partial_exit_price") == pytest.approx(11.0, abs=1e-2)
    # 40% * 11.0 + 60% * 10.2 = 4.4 + 6.12 = 10.52
    assert res.get("exit_price") == pytest.approx(10.52, abs=1e-2)


def test_rpe_p2_regime_adaptive_z_target():
    """验证 RPE P2：强势上涨板块(sector_slope >= 0.0015)下 z_reversion_target 动态放宽至 +0.5，不提前在 Z=0.1 平仓。"""
    from unittest.mock import MagicMock
    from backend_core.strategies.rpe.backtest_runner import _simulate as rpe_simulate

    bars = [
        {"date": "2026-01-01", "open": 10.0, "high": 10.1, "low": 9.9, "close": 10.0},
        {"date": "2026-01-02", "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1},
        {"date": "2026-01-03", "open": 10.1, "high": 10.5, "low": 10.0, "close": 10.4},  # Z=0.2：旧规则平仓，强势自适应继续拿
        {"date": "2026-01-04", "open": 10.4, "high": 11.1, "low": 10.3, "close": 11.0},  # Z=0.6：强势自适应在此平仓吃足补涨
    ]
    engine = MagicMock()
    engine.loader.load_bars.return_value = bars
    engine.loader._db = None
    sample = {
        "code": "600001",
        "name": "强势补涨股",
        "sector_id": "BK0001",
        "sector_slope": 0.0025,  # 强势板块
        "date": "2026-01-01",
        "close": 10.0,
        "nearest_support": 9.0,
        "nearest_resistance": 15.0,
        "z_score": -1.8,
        "z_by_date": {"2026-01-02": -1.2, "2026-01-03": 0.2, "2026-01-04": 0.6},
    }
    res = rpe_simulate(
        engine,
        [sample],
        horizon=20,
        strategy_cfg={
            "backtest": {"max_positions": 5},
            "exit_rules": {
                "z_reversion_target": 0.0,
                "regime_adaptive_z_enabled": True,
                "strong_sector_slope_min": 0.0015,
                "strong_sector_z_target": 0.5,
            },
        },
        delay=5,
        price_adjust="none",
    )
    assert res["total_trades"] == 1
    tr = res["details_preview"][0]
    assert tr["exit_reason"] == "z_reversion_exit"
    assert tr["exit_date"] == "2026-01-04"
    assert tr["exit"] == pytest.approx(11.0, abs=1e-2)


def test_smc_v2_config_and_gms_close_stop_trigger():
    """验证 SMC v2 固化模板不污染默认配置，以及 GMS stop_trigger='close' 抗盘中插针洗盘。"""
    from backend_core.strategies.smc.config import DEFAULT_SMC_CONFIG, EXIT_REASON_LABELS_ZH, get_smc_v2_exit_config

    assert "time_stop_days" not in DEFAULT_SMC_CONFIG["exit"]
    v2 = get_smc_v2_exit_config()
    assert v2["exit"]["time_stop_days"] == 12
    assert v2["exit"]["time_stop_min_gain_pct"] == pytest.approx(0.02)
    assert v2["exit"]["tp1_partial_exit_enabled"] is False
    assert v2["exit"]["defer_on_limit_down"] is True
    assert v2["exit"]["apply_l1_cost"] is True
    assert EXIT_REASON_LABELS_ZH["time_stop"] == "时间止损离场"

    # GMS: Day 2 盘中插针 9.2 (< 9.4) 但收盘收回 9.8，Day 3 大涨至 11.2
    bars = [
        {"date": "2026-01-02", "open": 10.0, "high": 10.1, "low": 9.9, "close": 10.0},
        {"date": "2026-01-03", "open": 9.9, "high": 10.0, "low": 9.2, "close": 9.8},
        {"date": "2026-01-04", "open": 9.9, "high": 11.3, "low": 9.8, "close": 11.2},
    ]
    base_kw = dict(
        entry_open=10.0,
        bars=bars,
        target_pct=0.20,
        stop_loss_pct=0.06,  # 止损线 9.4
        commission_bps=0.0,
        slippage_bps=0.0,
        atr_period=14,
        init_stop_atr_k=2.0,
        trail_stop_mode="percent",
        trail_atr_k=3.0,
        trail_pct=0.08,
        breakeven_trigger_r=1.0,
        profit_lock_trigger_r=2.0,
        profit_lock_r=0.5,
        partial_take_profit_r=2.0,
        partial_take_ratio=0.0,
        time_stop_bars=15,
        trail_arm_r=1.0,
    )
    r_intra = gms_simulate_exit(**base_kw, stop_trigger="intraday")
    assert r_intra["exit_reason"] == "止损"
    assert r_intra["exit_date"] == "2026-01-03"

    r_close = gms_simulate_exit(**base_kw, stop_trigger="close")
    assert r_close["exit_date"] == "2026-01-04"
    assert r_close["pnl_pct"] == pytest.approx(0.12, abs=1e-4)


def test_gms_v2_exit_config_template_isolated_from_default():
    """验证 GMS v2 出场模板正确固化实证胜出组合，且不污染默认配置。"""
    from backend_core.strategies.gms.config import GMSConfigManager, get_gms_v2_exit_config

    default_cfg = GMSConfigManager().get_default_config()
    assert "stop_trigger" not in (default_cfg.get("exit") or {})
    assert "index_gate" not in default_cfg

    v2 = get_gms_v2_exit_config()
    assert v2["exit"]["stop_trigger"] == "close"
    assert v2["exit"]["stop_loss_pct"] == pytest.approx(0.06)
    assert v2["exit"]["trail_arm_r"] == pytest.approx(1.0)
    assert v2["exit"]["use_atr_stop"] is False
    assert v2["exit"]["defer_on_limit_down"] is True
    assert v2["exit"]["stamp_duty_bps"] == pytest.approx(5.0)
    assert v2["index_gate"]["enabled"] is True
    assert v2["index_gate"]["ma_period"] == 20


def test_csb_v2_and_urt_v2_exit_config_templates_isolated_from_default():
    """验证 CSB v2 与 URT v2 实证胜出模板配置正确，且不污染存量默认配置。"""
    from backend_core.strategies.csb.config import get_csb_v2_exit_config, get_default_csb_config
    from backend_core.strategies.urt.config import URTConfigManager, get_urt_v2_exit_config

    csb_def = get_default_csb_config()
    assert "profit_lock_partial_ratio" not in (csb_def.get("defense") or {})
    assert not (csb_def.get("backtest") or {}).get("apply_l1_cost")
    csb_v2 = get_csb_v2_exit_config()
    assert csb_v2["defense"]["profit_lock_partial_ratio"] == pytest.approx(0.40)
    assert csb_v2["defense"]["use_atr_giveback"] is True
    assert csb_v2["defense"]["atr_giveback_mult"] == pytest.approx(2.0)
    assert csb_v2["backtest"]["apply_l1_cost"] is True
    assert csb_v2["backtest"]["stamp_duty_bps"] == pytest.approx(5.0)

    urt_def = URTConfigManager().get_default_config()
    assert urt_def["structure_protect_arm_mode"] == "intraday"
    assert urt_def["structure_protect_tiered_trail_enabled"] is False
    assert urt_def["backtest_round_trip_cost_pct"] == pytest.approx(0.0)
    urt_v2 = get_urt_v2_exit_config()
    assert urt_v2["structure_protect_arm_mode"] == "next_day"
    assert urt_v2["structure_protect_tiered_trail_enabled"] is True
    assert urt_v2["structure_time_stop_enabled"] is True
    assert urt_v2["defer_on_limit_down"] is True
    assert urt_v2["backtest_round_trip_cost_pct"] == pytest.approx(0.0025)
