# -*- coding: utf-8 -*-
"""P0 多策略回测出场真 Bug 修复专项单元测试。"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from backend_core.strategies.gms.backtest_runner import _aggregate_trade_summary, _simulate_trade_exit
from backend_core.strategies.rpe.backtest_runner import _simulate as rpe_simulate
from backend_core.strategies.rpe.trade_structure_plan import evaluate_exit_hints
from backend_core.strategies.sbbr.backtest_runner import _simulate_trades as sbbr_simulate_trades
from backend_core.strategies.smc.backtest_runner import _bearish_choch_dates_for_bars
from backend_core.strategies.smc.defense_exit import simulate_trade_exit as smc_simulate_exit
from backend_core.strategies.urt.signal_detector import evaluate_structure_exit_rules as urt_eval_struct


def test_rpe_dynamic_z_reversion_and_frozen_resistance_spec():
    """验证 RPE：1) 逐日动态 Z 能触发 z_reversion_exit 且记录 sector_id；2) 阻力带保持 98%~100% 冻结规格。"""
    # 1) 冻结规格：高于阻力 100% 不命中 resistance_hit
    h_above = evaluate_exit_hints(
        close=11.5,
        high=11.6,
        structure_support=9.0,
        structure_resistance=11.0,
        entry_price=10.0,
        z_score=-0.5,
        hold_days=3,
    )
    assert "resistance_hit" not in h_above["exit_hints"]

    # 2) 动态 Z-score 触发 z_reversion_exit
    bars = [
        {"date": "2026-01-01", "open": 10.0, "high": 10.1, "low": 9.9, "close": 10.0},
        {"date": "2026-01-02", "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1},
        {"date": "2026-01-03", "open": 10.1, "high": 10.6, "low": 10.0, "close": 10.5},
        {"date": "2026-01-04", "open": 10.5, "high": 10.8, "low": 10.4, "close": 10.7},
    ]
    engine = MagicMock()
    engine.loader.load_bars.return_value = bars
    engine.loader._db = None
    sample = {
        "code": "600001",
        "name": "测试股",
        "sector_id": "BK0001",
        "date": "2026-01-01",
        "close": 10.0,
        "nearest_support": 9.0,
        "nearest_resistance": 15.0,
        "z_score": -1.8,  # 信号日冻结值 < 0
        "z_by_date": {
            "2026-01-02": -1.4,
            "2026-01-03": 0.2,  # 持仓次日动态 Z 回归 >= 0 且盈利 > 0
            "2026-01-04": 0.5,
        },
    }
    res = rpe_simulate(
        engine,
        [sample],
        horizon=20,
        strategy_cfg={"backtest": {"max_positions": 5}, "exit_rules": {"z_reversion_target": 0.0}},
        delay=5,
        price_adjust="none",
    )
    assert res["total_trades"] == 1
    tr = res["details_preview"][0]
    assert tr["sector_id"] == "BK0001"
    assert tr["exit_reason"] == "z_reversion_exit"
    assert tr["exit_date"] == "2026-01-03"


def test_sbbr_no_same_day_high_whipsaw():
    """验证 SBBR 使用 future[:offset]，当日冲高 +35% 后回落收盘 +18% 不会同日触发 defense_trailing。"""
    bars = [
        {"date": "2026-01-01", "open": 10.0, "high": 10.1, "low": 9.9, "close": 10.0, "turnover_rate": 2.0},
        {"date": "2026-01-02", "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1, "turnover_rate": 2.0},  # T+1 入场=10.0
        # T+2：当日冲高 13.5 (+35%) 但尾盘收 11.8（相对当根高点回撤 12.6% > 10%）；前序高点仅 10.2，不应同日触发 trailing
        {"date": "2026-01-03", "open": 10.2, "high": 13.5, "low": 10.1, "close": 11.8, "turnover_rate": 3.0},
        # T+3：此时前序高点已更新为 13.5（触发 30% trailing，止损线 13.5*0.9=12.15），收盘 11.9 < 12.15 才触发
        {"date": "2026-01-04", "open": 11.8, "high": 12.0, "low": 11.7, "close": 11.9, "turnover_rate": 2.0},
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
        "defense": {
            "breakeven_trigger_pct": 0.15,
            "breakeven_lock_pct": 0.01,
            "trailing_trigger_pct": 0.30,
            "trailing_drawdown_pct": 0.10,
        },
        "exit": {"space_pcts": [0.99], "high_consolidate_days": 30, "turnover_sum_pct": 500.0},
        "position": {"max_open_positions": 3, "probe_pct": 50.0},
        "backtest": {"commission_bps": 0.0, "slippage_bps": 0.0},
    }
    res = sbbr_simulate_trades(
        loader=None,
        samples=[sample],
        horizon=10,
        target_pct=0.80,
        cfg=cfg,
        bars_cache={"000001": bars},
    )
    assert res["total_trades"] == 1
    tr = res["details_preview"][0]
    assert tr["exit_reason"] == "defense_trailing"
    assert tr["exit_date"] == "2026-01-04"


def test_gms_atr_never_uses_future_bars_and_preserves_trail_mode():
    """验证 GMS：1) 缺 atr_value 时严禁用未来 bars 估 ATR；2) 传入历史 atr_value 正常生效；3) 摘要真实保留 trail_stop_mode。"""
    future_bars = [
        {"date": "2026-01-02", "open": 10.0, "high": 10.05, "low": 9.95, "close": 10.0},
        {"date": "2026-01-03", "open": 10.0, "high": 10.05, "low": 9.60, "close": 9.65},
    ]
    # 1) 未传 atr_value：即使 use_atr_stop=True 且未来 bar 波动极小(0.1)，也不得用未来 bar 收紧止损，保持 6% 固定止损(9.4)
    r_no_atr = _simulate_trade_exit(
        entry_open=10.0,
        bars=future_bars,
        target_pct=0.20,
        stop_loss_pct=0.06,
        commission_bps=0.0,
        slippage_bps=0.0,
        atr_period=14,
        init_stop_atr_k=2.0,
        trail_stop_mode="atr",
        trail_atr_k=2.0,
        trail_pct=0.10,
        breakeven_trigger_r=1.0,
        profit_lock_trigger_r=2.0,
        profit_lock_r=0.5,
        partial_take_profit_r=2.0,
        partial_take_ratio=0.0,
        time_stop_bars=15,
        use_atr_stop=True,
        atr_value=None,
    )
    assert r_no_atr["initial_stop_price"] == pytest.approx(9.4, abs=1e-4)

    # 2) 传入入场前历史 atr_value=0.15, k=2.0 -> 10 - 0.3 = 9.7 > 9.4，初始止损应生效收紧至 9.7
    r_with_atr = _simulate_trade_exit(
        entry_open=10.0,
        bars=future_bars,
        target_pct=0.20,
        stop_loss_pct=0.06,
        commission_bps=0.0,
        slippage_bps=0.0,
        atr_period=14,
        init_stop_atr_k=2.0,
        trail_stop_mode="atr",
        trail_atr_k=2.0,
        trail_pct=0.10,
        breakeven_trigger_r=1.0,
        profit_lock_trigger_r=2.0,
        profit_lock_r=0.5,
        partial_take_profit_r=2.0,
        partial_take_ratio=0.0,
        time_stop_bars=15,
        use_atr_stop=True,
        atr_value=0.15,
    )
    assert r_with_atr["initial_stop_price"] == pytest.approx(9.7, abs=1e-4)
    assert r_with_atr["exit_reason"] == "止损"

    # 3) 摘要真实保留 trail_stop_mode="atr"
    agg = _aggregate_trade_summary(
        details=[],
        start_str="2026-01-01",
        end_str="2026-01-31",
        market="cn",
        target_pct=0.08,
        horizon_days=20,
        buy_signal_rule="test",
        stop_loss_pct=0.06,
        commission_bps=5.0,
        slippage_bps=5.0,
        trail_stop_mode="atr",
        trail_atr_k=3.0,
        trail_pct=0.08,
        breakeven_trigger_r=1.0,
        profit_lock_trigger_r=2.0,
        profit_lock_r=0.5,
        partial_take_profit_r=2.0,
        partial_take_ratio=0.4,
        time_stop_bars=15,
    )
    assert agg["summary"]["trail_stop_mode"] == "atr"


def test_smc_tp1_same_day_not_whipsawed_by_ma_trail():
    """验证 SMC：首次触及 TP1 当日仅抬保本，即使收盘低于 MA10 也不在当日误触 ma_trail；次日再跌破才触发。"""
    closes_before = [12.0] * 10  # 使 MA10 维持在 ~11.8 高位
    future_bars = [
        # Day 1：盘中冲高 11.1 触及 TP1=11.0，但收盘 10.6 仍低于 MA10(~11.86)；不得在 Day 1 触发 ma_trail
        {"date": "2026-01-02", "open": 10.2, "high": 11.1, "low": 10.1, "close": 10.6},
        # Day 2：收盘 10.5 仍低于 MA10，此时才触发 ma_trail
        {"date": "2026-01-03", "open": 10.6, "high": 10.7, "low": 10.4, "close": 10.5},
    ]
    res = smc_simulate_exit(
        future_bars,
        entry_price=10.0,
        stop_loss=9.2,
        tp1=11.0,
        tp2=13.0,
        exit_mode="structure_exit",
        horizon_days=10,
        closes_before=closes_before,
        config={"exit": {"trail_ma_period": 10, "move_sl_to_breakeven_on_tp1": True}},
    )
    assert res["exit_reason"] == "ma_trail"
    assert res["exit_date"] == "2026-01-03"
    assert res["hold_days"] == 2


def test_smc_causal_eval_dates_matches_prefix_truncation():
    """验证 SMC 降级路径按日截断现算不依赖未来 K 线。"""
    bars = []
    # 构造一段先涨后跌的序列
    prices = [10, 10.2, 10.5, 11.0, 10.7, 10.4, 10.8, 11.5, 12.0, 11.6, 11.2, 11.8, 12.5, 12.1, 11.0, 10.1, 9.5, 9.2]
    for i, p in enumerate(prices):
        bars.append({
            "date": f"2026-01-{i + 1:02d}",
            "open": p,
            "high": p * 1.01,
            "low": p * 0.99,
            "close": p,
            "volume": 1000.0,
        })
    target_set = {"2026-01-15", "2026-01-16"}
    res_full = _bearish_choch_dates_for_bars(bars, fractal=2, eval_dates=target_set)
    # 截断掉 2026-01-16 之后的未来 K 线，结果应完全一致
    res_trunc = _bearish_choch_dates_for_bars(bars[:16], fractal=2, eval_dates=target_set)
    assert res_full == res_trunc


def test_urt_close_confirmation_preserved():
    """验证 URT 保持收盘确认止损基因（按收盘价记账，不静默改成盘中/跳空开盘价）。"""
    hit = urt_eval_struct(
        entry_price=10.0,
        last_close=9.1,
        last_high=9.5,
        last_open=8.8,  # 跳空低开但仍按收盘确认口径记账
        stop_price=9.2,
        target_price=12.0,
        stop_basis="structure_stop",
    )
    assert hit is not None
    assert hit["exit_reason"] == "structure_stop"
    assert hit["exit_price"] == pytest.approx(9.1, abs=1e-4)
