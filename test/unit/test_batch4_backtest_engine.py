# -*- coding: utf-8 -*-
"""
Batch 4 A 股回测统一底座（exit_engine）对账与规则单元测试：
1. A 股分板块涨跌停比例校验（主板 10%、主板 ST 5%、创业板/科创板及对应 ST 20%、北交所 30%、港股 0%）；
2. 四费交易成本模型：过户费(0.1bps) + 单笔最低 5 元佣金（小仓位放大 vs 大仓位回归比例 vs ETF 免印花税与过户费）；
3. 停牌日冻结买卖（成交量=0 时不误触止损/止盈）、T+1 当日不可卖、一字跌停顺延；
4. 公共前复权（QFQ）fail-closed 门禁：缺因子抛出 QFQGateError，齐全时精确点时前复权缩放；
5. 组合账本行业集中度上限（35%）拦截超配同行业信号 + 幸存者偏差透明披露字段。
"""

from __future__ import annotations

import pytest

from backend_core.strategies.exit_engine import (
    DEFAULT_SURVIVORSHIP_BIAS_DISCLOSURE,
    CostConfig,
    QFQGateError,
    apply_qfq_to_bars,
    calc_roundtrip_net_return,
    effective_commission_rate,
    effective_stamp_duty_bps,
    effective_transfer_fee_bps,
    is_suspended_bar,
    resolve_limit_ratio,
    simulate_mtm_portfolio,
    simulate_position_lifecycle,
)


def test_a_share_board_and_st_limit_ratios():
    """验证 A 股现行交易制度涨跌停：主板 ST 5%，创业/科创 ST 仍为 20%，北交所 30%。"""
    assert resolve_limit_ratio("600519", "贵州茅台") == pytest.approx(0.10)
    assert resolve_limit_ratio("600123", "*ST示例") == pytest.approx(0.05)
    assert resolve_limit_ratio("000001", "ST平安") == pytest.approx(0.05)
    assert resolve_limit_ratio("300750", "宁德时代") == pytest.approx(0.20)
    assert resolve_limit_ratio("300123", "*ST创业") == pytest.approx(0.20)
    assert resolve_limit_ratio("688981", "*ST科创") == pytest.approx(0.20)
    assert resolve_limit_ratio("830799", "北交示例") == pytest.approx(0.30)
    assert resolve_limit_ratio("00700", "腾讯控股") == pytest.approx(0.0)


def test_a_share_four_fee_cost_model_and_min_commission():
    """验证过户费 0.1bps + 单笔最低 5 元佣金 + ETF 免印花税与过户费，以及旧默认三费 25bps 向后兼容。"""
    legacy = CostConfig()
    assert calc_roundtrip_net_return(10.0, 11.0, legacy, market_type="CN")["cost_bps_roundtrip"] == pytest.approx(25.0)

    cost = CostConfig.a_share_standard()  # 5bps comm, 5bps slip, 5bps stamp, 0.1bps transfer, 5 CNY min comm

    # 1. 不传 trade_notional（向后兼容比例口径）：2*(5+5+0.1) + 5 = 25.2 bps
    r_cn = calc_roundtrip_net_return(10.0, 11.0, cost, market_type="CN")
    assert r_cn["gross_pnl_pct"] == pytest.approx(0.10)
    assert r_cn["cost_bps_roundtrip"] == pytest.approx(25.2)
    assert r_cn["net_pnl_pct"] < r_cn["gross_pnl_pct"]

    # 2. 小资金 5000 元：单边佣金 5/5000 = 10bps（远高于 5bps），显著拉高真实往返费率
    assert effective_commission_rate(cost, trade_notional=5000.0) == pytest.approx(0.001)
    r_small = calc_roundtrip_net_return(10.0, 10.0, cost, market_type="CN", trade_notional=5000.0)
    # 买 10bps + 卖 10bps + 双边滑点 10bps + 双边过户 0.2bps + 印花税 5bps = 35.2 bps
    assert r_small["cost_bps_roundtrip"] == pytest.approx(35.2)
    assert r_small["net_pnl_pct"] < r_cn["net_pnl_pct"]

    # 3. 大资金 50000 元：50000 * 5bps = 25 元 > 5 元，自然回归标准 5bps
    assert effective_commission_rate(cost, trade_notional=50000.0) == pytest.approx(0.0005)
    r_large = calc_roundtrip_net_return(10.0, 11.0, cost, market_type="CN", trade_notional=50000.0)
    assert r_large["cost_bps_roundtrip"] == pytest.approx(25.2)

    # 4. ETF 免印花税、免过户费
    assert effective_stamp_duty_bps(cost, market_type="ETF") == 0.0
    assert effective_transfer_fee_bps(cost, market_type="ETF") == 0.0
    r_etf = calc_roundtrip_net_return(1.0, 1.1, cost, market_type="ETF")
    assert r_etf["cost_bps_roundtrip"] == pytest.approx(20.0)


def test_suspension_freeze_and_t_plus_1_in_runner():
    """验证停牌日冻结买卖不误触止损/止盈，恢复交易日后正常执行出场。"""
    assert is_suspended_bar({"date": "2026-10-09", "open": 10, "high": 10, "low": 10, "close": 10, "volume": 0}) is True
    assert is_suspended_bar({"date": "2026-10-09", "open": 10, "high": 10, "low": 10, "close": 10, "volume": 1000}) is False
    assert is_suspended_bar({"date": "2026-10-09", "open": 10, "close": 10, "is_suspended": True}) is True

    bars = [
        # 入场当日（T+0）：即使跌破止损，受 T+1 约束不可卖
        {"date": "2026-10-08", "open": 10.0, "high": 10.2, "low": 9.0, "close": 9.1, "volume": 50000},
        # 次日停牌（volume=0）：虽然 close=9.1 <= stop=9.5，但停牌日必须冻结，不得成交
        {"date": "2026-10-09", "open": 9.1, "high": 9.1, "low": 9.1, "close": 9.1, "volume": 0},
        # 复牌日放量反弹至目标价 11.0 触发止盈
        {"date": "2026-10-10", "open": 10.5, "high": 11.2, "low": 10.4, "close": 11.0, "volume": 80000},
    ]
    res = simulate_position_lifecycle(
        code="600000",
        entry_date="2026-10-08",
        entry_price=10.0,
        future_bars=bars,
        stop_trigger="close",
        stop_price=9.5,
        target_price=11.0,
        cost=CostConfig.zero(),
    )
    assert res.exit_date == "2026-10-10"
    assert res.exit_reason == "target_hit"
    assert res.gross_pnl_pct == pytest.approx(0.10)


def test_public_qfq_gate_fail_closed_and_scaling():
    """验证点时前复权缩放精度与 fail-closed 缺因子拦截。"""
    bars = [
        {"date": "2026-06-01", "open": 20.0, "high": 22.0, "low": 19.0, "close": 21.0},
        {"date": "2026-06-02", "open": 10.5, "high": 11.0, "low": 10.0, "close": 10.8},
    ]
    # 假设 6 月 2 日 10 送 10 除权，复权因子由 1.0 变为 2.0
    factors = {"2026-06-01": 1.0, "2026-06-02": 2.0}
    qfq = apply_qfq_to_bars(bars, factors, asof_date="2026-06-02", strict=True)
    # 6 月 1 日价格按 1.0/2.0 = 0.5 前复权，彻底消除除权缺口
    assert qfq[0]["close"] == pytest.approx(10.5)
    assert qfq[0]["price_adjust"] == "qfq"
    assert qfq[1]["close"] == pytest.approx(10.8)

    # 缺少锚点日或历史日复权因子时，strict=True 必须 fail-closed 抛 QFQGateError
    with pytest.raises(QFQGateError):
        apply_qfq_to_bars(bars, {}, asof_date="2026-06-02", strict=True)


def test_portfolio_book_industry_cap_and_survivorship_disclosure():
    """验证组合账本单行业 35% 集中度上限拦截与幸存者偏差透明披露。"""
    trades = [
        {"code": "600001", "entry_date": "2026-10-08", "exit_date": "2026-10-15", "entry_price": 10.0, "net_pnl_pct": 0.05, "score": 95},
        {"code": "600002", "entry_date": "2026-10-08", "exit_date": "2026-10-15", "entry_price": 10.0, "net_pnl_pct": 0.04, "score": 90},
        {"code": "600003", "entry_date": "2026-10-08", "exit_date": "2026-10-15", "entry_price": 10.0, "net_pnl_pct": 0.03, "score": 85},
    ]
    industry_map = {"600001": "半导体", "600002": "半导体", "600003": "医药"}
    # max_positions=5 -> 每槽位 20%；两只半导体合计 40% > 35%，第二只半导体必须被行业上限拦截，医药正常建仓
    book = simulate_mtm_portfolio(
        trades,
        max_positions=5,
        position_fraction=0.20,
        industry_map=industry_map,
        max_industry_weight=0.35,
    )
    assert book["taken"] == 2
    assert book["skipped_by_industry_cap"] == 1
    assert trades[0]["book_accepted"] is True
    assert trades[1]["book_accepted"] is False
    assert trades[1]["book_skip_reason"] == "industry_cap"
    assert trades[2]["book_accepted"] is True
    assert book["survivorship_bias_disclosure"] == DEFAULT_SURVIVORSHIP_BIAS_DISCLOSURE
