# -*- coding: utf-8 -*-
"""P0-6 基线净化与阶段二（P1）L1 统一执行底座 exit_engine 专项单元测试。"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend_api.models import SMCBacktestTask, SMCBacktestTrade, SMCSignalTrace, SMCStrategyConfig
from backend_core.strategies.exit_engine import (
    CostConfig,
    ExitDecision,
    ExitLeg,
    calc_blended_legs_return,
    calc_roundtrip_net_return,
    resolve_limit_ratio,
    simulate_mtm_portfolio,
    simulate_position_lifecycle,
    unfillable_limit_down,
    unfillable_limit_up,
)
from backend_core.strategies.gms.backtest_runner import _simulate_trade_exit as gms_simulate_exit
from backend_core.strategies.sbbr.backtest_runner import _is_limit_down_one_word as sbbr_limit_down
from backend_core.strategies.smc.backtest_runner import SMCBacktestRunner
from backend_core.strategies.smc.config import SMC_RETEST_CONFIRM, SMCConfigManager
from backend_core.strategies.smc.defense_exit import simulate_trade_exit as smc_simulate_exit
from backend_core.strategies.smc.signal_storage import upsert_signal_traces


def test_board_limit_ratio_and_sbbr_cyb_not_misclassified_as_limit_down():
    """验证 L1 分板涨跌停（主板10%/双创20%/北交30%/ST5%/港股0）及 SBBR 不再误判双创 -10% 为跌停。"""
    assert resolve_limit_ratio("600001") == pytest.approx(0.10)
    assert resolve_limit_ratio("600001", "*ST测试") == pytest.approx(0.05)
    assert resolve_limit_ratio("300001") == pytest.approx(0.20)
    assert resolve_limit_ratio("688001") == pytest.approx(0.20)
    assert resolve_limit_ratio("830001") == pytest.approx(0.30)
    assert resolve_limit_ratio("00700") == pytest.approx(0.0)

    # 创业板 300001 跌 10% 一字平盘不是跌停（20% 才是）
    bar_down_10 = {"open": 9.0, "high": 9.0, "low": 9.0, "close": 9.0}
    assert unfillable_limit_down("300001", 10.0, bar_down_10) is False
    assert sbbr_limit_down(bar_down_10, 10.0, code="300001") is False

    # 创业板 300001 跌 20% 封板才是真一字跌停
    bar_down_20 = {"open": 8.0, "high": 8.0, "low": 8.0, "close": 8.0}
    assert unfillable_limit_down("300001", 10.0, bar_down_20) is True
    assert sbbr_limit_down(bar_down_20, 10.0, code="300001") is True

    # 主板 ST 跌 5% 封板即为一字跌停
    bar_st_down_5 = {"open": 9.5, "high": 9.5, "low": 9.5, "close": 9.5}
    assert unfillable_limit_down("600001", 10.0, bar_st_down_5, name="*ST华测") is True
    assert unfillable_limit_up("600001", 10.0, {"open": 10.5, "high": 10.5, "low": 10.5, "close": 10.5}, name="*ST华测") is True

    # 港股无涨跌停
    assert unfillable_limit_down("00700", 10.0, bar_down_20) is False


def test_l1_cost_model_default_5_5_5_and_blended_legs():
    """验证研究默认三费(5+5+5 bps = 25 bps 往返)、ETF免印花税(20 bps)与分批加权精度。"""
    c_cn = CostConfig()  # 5 + 5 + 5
    r_cn = calc_roundtrip_net_return(10.0, 11.0, c_cn, market_type="CN")
    assert r_cn["gross_pnl_pct"] == pytest.approx(0.10, abs=1e-6)
    assert r_cn["cost_bps_roundtrip"] == pytest.approx(25.0, abs=1e-6)
    # 精确解析校验：(11*(1-0.0005)*(1-0.0010)) / (10*(1+0.0005)*(1+0.0005)) - 1
    expected_net = (11.0 * (1.0 - 0.0005) * (1.0 - 0.0010)) / (10.0 * (1.0 + 0.0005) * (1.0 + 0.0005)) - 1.0
    assert r_cn["net_pnl_pct"] == pytest.approx(expected_net, abs=1e-8)

    r_etf = calc_roundtrip_net_return(10.0, 11.0, c_cn, market_type="ETF")
    assert r_etf["cost_bps_roundtrip"] == pytest.approx(20.0, abs=1e-6)

    # 分批加权：50% 在 11.0 平，50% 在 12.0 平，初始止损 9.5 (R=0.5) -> 均价 11.5 -> +3.0R
    legs = [
        ExitLeg(date="2026-01-05", price=11.0, fraction=0.5, reason="tp1"),
        ExitLeg(date="2026-01-08", price=12.0, fraction=0.5, reason="trail"),
    ]
    blended = calc_blended_legs_return(10.0, legs, c_cn, market_type="CN", initial_stop_price=9.5)
    assert blended["gross_pnl_pct"] == pytest.approx(0.15, abs=1e-6)
    assert blended["blended_exit_price"] == pytest.approx(11.5, abs=1e-6)
    assert blended["r_multiple"] == pytest.approx(3.0, abs=1e-6)


def test_l1_runner_respects_close_vs_intraday_and_stop_priority_and_limit_down_defer():
    """验证 L1 runner 四大硬契约：收盘/盘中基因、同日先止损后止盈、一字跌停顺延与超期 exit_blocked。"""
    # 1) close 基因：盘中刺破 9.0 但收盘收回 9.6 > 9.2 -> 不出场
    bars_whipsaw = [
        {"date": "2026-01-02", "open": 10.0, "high": 10.2, "low": 9.8, "close": 10.0},  # 入场日
        {"date": "2026-01-03", "open": 9.9, "high": 10.1, "low": 9.0, "close": 9.6},   # 盘中破 9.2，收盘收回
        {"date": "2026-01-04", "open": 9.6, "high": 10.5, "low": 9.5, "close": 10.4},
    ]
    r_close = simulate_position_lifecycle(
        code="600001",
        entry_date="2026-01-02",
        entry_price=10.0,
        future_bars=bars_whipsaw,
        stop_trigger="close",
        stop_price=9.2,
        cost=CostConfig.zero(),
    )
    assert r_close.exit_reason == "horizon_end"
    assert r_close.exit_date == "2026-01-04"

    # 2) intraday 基因 + 同日既触止损又触目标 -> 保守顺序先止损
    bars_conflict = [
        {"date": "2026-01-02", "open": 10.0, "high": 10.1, "low": 9.9, "close": 10.0},
        {"date": "2026-01-03", "open": 10.0, "high": 12.5, "low": 9.0, "close": 11.5},  # 同时触及 stop=9.2 与 target=12.0
    ]
    r_conflict = simulate_position_lifecycle(
        code="600001",
        entry_date="2026-01-02",
        entry_price=10.0,
        future_bars=bars_conflict,
        stop_trigger="intraday",
        stop_price=9.2,
        target_price=12.0,
        cost=CostConfig.zero(),
    )
    assert r_conflict.exit_reason == "stop_loss"
    assert r_conflict.exit_price == pytest.approx(9.2, abs=1e-4)

    # 3) 一字跌停顺延卖出（第 2 天一字跌停卖不出，顺延至第 3 天开板卖出）
    bars_defer = [
        {"date": "2026-01-02", "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0},
        {"date": "2026-01-03", "open": 9.0, "high": 9.0, "low": 9.0, "close": 9.0},      # 主板一字跌停(-10%)
        {"date": "2026-01-04", "open": 8.5, "high": 8.8, "low": 8.4, "close": 8.7},      # 开板可卖出
    ]
    r_defer = simulate_position_lifecycle(
        code="600001",
        entry_date="2026-01-02",
        entry_price=10.0,
        future_bars=bars_defer,
        stop_trigger="close",
        stop_price=9.5,
        defer_on_limit_down=True,
        max_exit_delay_days=3,
        cost=CostConfig.zero(),
    )
    assert r_defer.exit_reason == "stop_loss"
    assert r_defer.exit_date == "2026-01-04"
    assert r_defer.exit_price == pytest.approx(8.7, abs=1e-4)

    # 4) 连续跌停超期 -> exit_blocked
    bars_blocked = [
        {"date": "2026-01-02", "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0},
        {"date": "2026-01-03", "open": 9.0, "high": 9.0, "low": 9.0, "close": 9.0},
        {"date": "2026-01-04", "open": 8.1, "high": 8.1, "low": 8.1, "close": 8.1},
    ]
    r_blocked = simulate_position_lifecycle(
        code="600001",
        entry_date="2026-01-02",
        entry_price=10.0,
        future_bars=bars_blocked,
        stop_trigger="close",
        stop_price=9.5,
        defer_on_limit_down=True,
        max_exit_delay_days=1,
        cost=CostConfig.zero(),
    )
    assert r_blocked.exit_reason == "exit_blocked"
    assert r_blocked.exit_blocked is True


def test_l1_mtm_portfolio_book_tracks_daily_equity_and_slots():
    """验证逐日盯市组合账本：评分优先建仓、槽位拦截、逐日盯市回撤与 Calmar/Sharpe 计算。"""
    trades = [
        {"code": "600001", "entry_date": "2026-01-02", "exit_date": "2026-01-04", "entry_price": 10.0, "net_pnl_pct": 0.10, "score": 90},
        {"code": "600002", "entry_date": "2026-01-02", "exit_date": "2026-01-04", "entry_price": 10.0, "net_pnl_pct": -0.05, "score": 70},
    ]
    prices = {
        "600001": {"2026-01-02": 10.0, "2026-01-03": 9.5, "2026-01-04": 11.0},
        "600002": {"2026-01-02": 10.0, "2026-01-03": 9.8, "2026-01-04": 9.5},
    }
    # 限制最多同时持仓 1 只 -> 评分 90 的 600001 入选，评分 70 的 600002 跳过
    book = simulate_mtm_portfolio(trades, price_series_by_code=prices, max_positions=1, position_fraction=1.0)
    assert book["taken"] == 1
    assert book["skipped"] == 1
    assert trades[0]["book_accepted"] is True
    assert trades[1]["book_accepted"] is False
    # 1月3日收盘跌至 9.5，逐日盯市应记录 5% 的盘中持仓回撤，1月4日平仓净值 1.10
    assert book["max_drawdown"] == pytest.approx(0.05, abs=1e-4)
    assert book["equity"] == pytest.approx(1.10, abs=1e-4)
    assert book["total_return"] == pytest.approx(0.10, abs=1e-4)


def test_smc_qfq_anchor_isolated_from_future_ex_dividend():
    """P0-6：验证 SMC 持仓前复权仅锚定交易局部窗口，交易结束后的未来除权不会改写该笔交易价格与收益。"""
    eng = create_engine("sqlite:///:memory:")
    for model in (SMCStrategyConfig, SMCSignalTrace, SMCBacktestTask, SMCBacktestTrade):
        model.__table__.create(bind=eng, checkfirst=True)
    db = sessionmaker(bind=eng)()
    db.execute(
        text("CREATE TABLE historical_quotes (code TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, name TEXT)")
    )
    db.execute(
        text("CREATE TABLE stock_adj_factor (code TEXT, source TEXT, trade_date TEXT, adj_factor REAL)")
    )
    cm = SMCConfigManager()
    cfg = cm.ensure_default_config(db)

    base = date(2026, 1, 1)
    sig_date = (base + timedelta(days=5)).isoformat()
    # 构造 40 天行情：前 20 天复权因子=1.0（交易在 Day 6 入场、Day 8 触及 TP2=12.0）；Day 30 发生 10 送 10 除权（因子翻倍至 2.0）
    for i in range(40):
        dt = (base + timedelta(days=i)).isoformat()
        if i <= 5:
            px = 10.0
        elif i <= 25:
            px = 10.0 + (i - 5) * 0.5
        else:
            px = 8.0
        db.execute(
            text("INSERT INTO historical_quotes VALUES ('600001', :dt, :o, :h, :l, :c, 1500, '除权测试股')"),
            {"dt": dt, "o": px, "h": px + 0.1, "l": px - 0.1, "c": px},
        )
        factor = 1.0 if i < 30 else 2.0
        db.execute(
            text("INSERT INTO stock_adj_factor VALUES ('600001', 'tushare', :dt, :f)"),
            {"dt": dt, "f": factor},
        )
    db.commit()

    upsert_signal_traces(
        db,
        config_id=cfg.id,
        rows=[
            {
                "code": "600001",
                "name": "除权测试股",
                "trade_date": sig_date,
                "signal_type": SMC_RETEST_CONFIRM,
                "entry_signal": True,
                "score": 85.0,
                "trade_grade": "A",
                "close": 10.0,
                "stop_loss": 9.2,
                "tp1": 11.0,
                "tp2": 12.0,
                "rr_tp2": 2.5,
                "risk_pct": 8.0,
            }
        ],
    )
    runner = SMCBacktestRunner()
    r_short = runner.run(
        db,
        start_date=base.isoformat(),
        end_date=(base + timedelta(days=12)).isoformat(),
        strategy_config_id=cfg.id,
        exit_mode="structure_exit",
        horizon_days=5,
        use_trace=True,
    )
    r_long = runner.run(
        db,
        start_date=base.isoformat(),
        end_date=(base + timedelta(days=38)).isoformat(),
        strategy_config_id=cfg.id,
        exit_mode="structure_exit",
        horizon_days=5,
        use_trace=True,
    )
    assert len(r_short["trades"]) == 1 and len(r_long["trades"]) == 1
    t_s = r_short["trades"][0]
    t_l = r_long["trades"][0]
    assert t_s["entry_price"] == t_l["entry_price"] == pytest.approx(10.5, abs=0.05)
    assert t_s["exit_price"] == t_l["exit_price"]
    assert t_s["return_pct"] == t_l["return_pct"]
    db.close()


def test_gms_and_smc_l1_cost_and_limit_down_defer():
    """验证 GMS 与 SMC 开启 L1 三费与一字跌停顺延后的行为正确。"""
    # GMS：三费扣除印花税 + 一字跌停顺延
    bars_gms = [
        {"date": "2026-01-02", "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0},
        {"date": "2026-01-03", "open": 9.0, "high": 9.0, "low": 9.0, "close": 9.0},   # 一字跌停
        {"date": "2026-01-04", "open": 8.5, "high": 8.8, "low": 8.4, "close": 8.6},   # 开板卖出
    ]
    g_res = gms_simulate_exit(
        entry_open=10.0,
        bars=bars_gms,
        target_pct=0.20,
        stop_loss_pct=0.05,
        commission_bps=5.0,
        slippage_bps=5.0,
        stamp_duty_bps=5.0,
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
        code="600001",
        defer_on_limit_down=True,
    )
    assert g_res["exit_date"] == "2026-01-04"
    assert g_res["exit_price"] == pytest.approx(8.6, abs=1e-4)

    # SMC：开启三费 + 一字跌停顺延
    s_res = smc_simulate_exit(
        bars_gms[1:],
        entry_price=10.0,
        stop_loss=9.5,
        tp1=11.0,
        tp2=12.0,
        exit_mode="structure_exit",
        horizon_days=5,
        closes_before=[10.0],
        code="600001",
        cost=CostConfig(5.0, 5.0, 5.0),
        defer_on_limit_down=True,
    )
    assert s_res["exit_date"] == "2026-01-04"
    assert s_res["cost_bps_roundtrip"] == pytest.approx(25.0, abs=1e-4)
    assert s_res["return_pct"] < s_res["gross_return_pct"]
