# -*- coding: utf-8 -*-
"""困境反转（Turnaround）独立策略单元测试。"""

from __future__ import annotations

from datetime import date, timedelta

from backend_core.strategies.turnaround import (
    SIGNAL_CHOCH_CONFIRM,
    SIGNAL_OB_RETEST,
    SIGNAL_SPRING,
    SIGNAL_WATCH,
    TurnaroundScreener,
    detect_wyckoff_smc_structure,
    evaluate_turnaround_fundamentals,
    merge_turnaround_config,
)


def _gen_turnaround_bars(
    *,
    with_spring: bool = False,
    with_choch: bool = False,
    with_retest: bool = False,
    with_pump_dump: bool = False,
):
    """构造一段典型的：高位下跌 -> 底部窄箱体吸筹 -> (可选)Spring / CHoCH / 回踩OB 的日线序列。"""
    bars = []
    d0 = date(2025, 1, 2)
    idx = 0

    def push(op, hi, lo, cl, vol, amt=None):
        nonlocal idx
        dt = (d0 + timedelta(days=idx)).isoformat()
        idx += 1
        bars.append(
            {
                "date": dt,
                "open": round(op, 2),
                "high": round(hi, 2),
                "low": round(lo, 2),
                "close": round(cl, 2),
                "volume": float(vol),
                "amount": float(amt if amt is not None else cl * vol * 100.0),
            }
        )

    # 1. 前期高位下跌阶段（120 根：20.0 -> 10.0），量能较萎缩（8000 手）
    for i in range(120):
        px = 20.0 - (10.0 * i / 119.0)
        push(px + 0.15, px + 0.3, px - 0.3, px - 0.1, 8000, 8e7)

    # 2. 底部窄箱体吸筹阶段（80 根：9.4 ~ 10.8），量能抬升（11500 手）
    # 制造清晰的波段高低点（便于分形识别）
    pattern = [10.0, 10.2, 10.5, 10.7, 10.4, 10.0, 9.7, 9.5, 9.8, 10.1]
    for i in range(80):
        base = pattern[i % len(pattern)]
        vol = 11500
        # 插入一次典型的威科夫放量滞跌长下影
        if i == 30:
            push(9.65, 9.85, 9.25, 9.78, 22000, 2.1e8)
        else:
            push(base - 0.05, base + 0.2, base - 0.2, base + 0.05, vol, 1.15e8)

    if with_pump_dump:
        # 脉冲放量诱多后 2 天直接跌回起点
        push(10.0, 11.2, 9.95, 11.0, 65000, 6.8e8)
        push(10.9, 10.95, 9.85, 9.9, 30000, 3.0e8)
        push(9.95, 10.1, 9.8, 9.95, 10000, 1.0e8)
        return bars

    if with_spring:
        # 构造明确的 Spring：跌破前低 9.30（穿至 9.05），次日放量收回 9.65
        push(9.55, 9.60, 9.05, 9.20, 14000, 1.3e8)
        push(9.25, 9.78, 9.20, 9.68, 21000, 2.0e8)
        # 补几根震荡确认
        push(9.68, 9.95, 9.58, 9.88, 12000, 1.2e8)

    if with_choch:
        # 突破前制造一个阴线（看涨 OB）
        push(10.55, 10.65, 10.20, 10.28, 10000, 1.05e8)
        # 大阳线有效突破箱体前高 ~10.90，实体 > 4%，收在高位
        push(10.30, 11.45, 10.25, 11.38, 26000, 2.9e8)

    if with_retest:
        # 突破后缩量回踩 OB / 前高附近，最后一根收看涨长下影 Pin Bar
        push(11.35, 11.40, 10.95, 11.05, 11000, 1.2e8)
        push(11.05, 11.12, 10.75, 10.85, 9500, 1.03e8)
        push(10.80, 11.10, 10.45, 11.02, 8500, 9.4e7)

    return bars


def test_fundamental_veto_st_and_high_risk_notice():
    cfg = merge_turnaround_config()
    r1 = evaluate_turnaround_fundamentals(name="*ST某股", fina_history=[], notices=[], cfg=cfg)
    assert not r1["passed"]
    assert any("ST" in x for x in r1["veto_reasons"])

    r2 = evaluate_turnaround_fundamentals(
        name="普通股",
        notices=[{"notice_title": "关于收到中国证监会立案告知书的公告", "publish_date": "2026-12-01"}],
        cfg=cfg,
    )
    assert not r2["passed"]
    assert any("立案" in x for x in r2["veto_reasons"])

    r3 = evaluate_turnaround_fundamentals(
        name="普通股",
        notices=[{"notice_title": "关于变更会计师事务所的公告", "publish_date": "2026-12-01"}],
        cfg=cfg,
    )
    assert not r3["passed"]
    assert any("审计机构变更" in x for x in r3["veto_reasons"])


def test_fundamental_extra_metrics_veto_and_pass():
    cfg = merge_turnaround_config()
    bad = evaluate_turnaround_fundamentals(
        name="某垃圾股",
        extra_metrics={
            "deducted_revenue_yuan": 2.5e8,
            "pledge_ratio_pct": 78.0,
            "goodwill_to_equity_pct": 45.0,
            "cash_to_assets": 0.30,
            "interest_debt_to_assets": 0.32,
            "negative_ocf_years": 3,
        },
        cfg=cfg,
    )
    assert not bad["passed"]
    assert len(bad["veto_reasons"]) >= 4

    good = evaluate_turnaround_fundamentals(
        name="某反转股",
        fina_history=[
            {"end_date": "20260630", "q_sales_yoy": 4.2, "q_netprofit_yoy": 28.0, "roe": 8.5},
            {"end_date": "20260331", "q_sales_yoy": -6.0, "q_netprofit_yoy": -15.0, "roe": 3.0},
        ],
        notices=[{"notice_title": "关于以集中竞价交易方式回购公司股份的公告", "publish_date": "2026-11-20"}],
        extra_metrics={
            "deducted_revenue_yuan": 18e8,
            "gross_margins": [21.5, 19.2],
            "operating_cash_flow": 2.1e8,
            "debt_ratio_pct": 42.0,
            "pledge_ratio_pct": 10.0,
            "has_institutional_holder": True,
        },
        cfg=cfg,
    )
    assert good["passed"]
    assert good["score"] >= 25.0
    assert any("毛利率出现环比拐点" in x for x in good["reasons"])
    assert any("经营性现金流净额为正" in x for x in good["reasons"])
    assert any("回购" in x for x in good["reasons"])


def test_fundamental_missing_fields_reported_transparently():
    cfg = merge_turnaround_config()
    res = evaluate_turnaround_fundamentals(
        name="普通股",
        fina_history=[{"end_date": "20260630", "q_sales_yoy": 2.0, "q_netprofit_yoy": 10.0, "roe": 5.0}],
        cfg=cfg,
    )
    assert res["passed"]
    assert "annual_revenue_yuan" in res["missing_fields"]
    assert "operating_cash_flow" in res["missing_fields"]
    assert "gross_margins" in res["missing_fields"]


def test_wyckoff_watch_and_pump_dump_reject():
    cfg = merge_turnaround_config()
    watch_bars = _gen_turnaround_bars()
    res_watch = detect_wyckoff_smc_structure(watch_bars, cfg)
    assert res_watch["passed"]
    assert res_watch["stage"] == SIGNAL_WATCH
    assert res_watch["metrics"]["stopping_vol_count"] >= 1

    pd_bars = _gen_turnaround_bars(with_pump_dump=True)
    res_pd = detect_wyckoff_smc_structure(pd_bars, cfg)
    assert not res_pd["passed"]
    assert "脉冲" in res_pd["reject_reason"]


def test_wyckoff_smc_spring_choch_retest_stages():
    cfg = merge_turnaround_config()

    res_spring = detect_wyckoff_smc_structure(_gen_turnaround_bars(with_spring=True), cfg)
    assert res_spring["passed"]
    assert res_spring["stage"] == SIGNAL_SPRING
    assert res_spring["smc"]["spring"] is not None

    res_choch = detect_wyckoff_smc_structure(_gen_turnaround_bars(with_spring=True, with_choch=True), cfg)
    assert res_choch["passed"]
    assert res_choch["stage"] == SIGNAL_CHOCH_CONFIRM
    assert res_choch["smc"]["choch"] is not None

    res_retest = detect_wyckoff_smc_structure(
        _gen_turnaround_bars(with_spring=True, with_choch=True, with_retest=True), cfg
    )
    assert res_retest["passed"]
    assert res_retest["stage"] == SIGNAL_OB_RETEST
    assert res_retest["smc"]["retest"] is not None
    assert res_retest["risk_plan"]["stop_price"] < res_retest["metrics"]["latest_close"]


def test_screener_end_to_end():
    screener = TurnaroundScreener(config={"min_total_score": 45.0})
    bars = _gen_turnaround_bars(with_spring=True, with_choch=True, with_retest=True)
    out = screener.screen_single(
        code="600001",
        name="反转样本",
        industry="化工",
        bars=bars,
        fina_history=[
            {"end_date": "20260630", "q_sales_yoy": 5.0, "q_netprofit_yoy": 30.0, "roe": 8.0},
            {"end_date": "20260331", "q_sales_yoy": -3.0, "q_netprofit_yoy": -10.0, "roe": 2.0},
        ],
        notices=[{"notice_title": "关于大股东增持股份计划的公告", "publish_date": "2026-12-01"}],
    )
    assert out["passed"]
    assert out["stage"] == SIGNAL_OB_RETEST
    assert out["total_score"] >= 60.0


def test_non_standard_audit_and_gross_margin_parser():
    import pandas as pd

    from backend_core.data_collectors.akshare.financial_risk_snapshot import parse_stock_risk_rows

    cfg = merge_turnaround_config()
    veto = evaluate_turnaround_fundamentals(
        name="审计问题股",
        extra_metrics={"is_non_standard_audit": True, "audit_opinion": "保留意见"},
        cfg=cfg,
    )
    assert not veto["passed"]
    assert any("非标审计" in x for x in veto["veto_reasons"])

    profit_df = pd.DataFrame(
        [
            {
                "REPORT_DATE": "2026-06-30",
                "OPERATE_INCOME": 1000.0,
                "OPERATE_COST": 750.0,
                "PARENT_NETPROFIT": 120.0,
            }
        ]
    )
    balance_df = pd.DataFrame(
        [
            {
                "REPORT_DATE": "2026-06-30",
                "TOTAL_ASSETS": 2000.0,
                "TOTAL_LIABILITIES": 800.0,
                "TOTAL_PARENT_EQUITY": 1200.0,
            }
        ]
    )
    cash_df = pd.DataFrame(
        [
            {
                "REPORT_DATE": "2026-06-30",
                "NETCASH_OPERATE": 220.0,
            }
        ]
    )
    rows = parse_stock_risk_rows("600001", balance_df=balance_df, profit_df=profit_df, cashflow_df=cash_df)
    assert len(rows) == 1
    assert rows[0]["gross_margin_pct"] == 25.0
    assert rows[0]["operating_cost"] == 750.0
    assert rows[0]["debt_to_asset_ratio"] == 40.0
    assert rows[0]["operating_cash_flow"] == 220.0


def test_classify_veto_reason_categories():
    from backend_core.strategies.turnaround.signal_storage import classify_veto_reason

    assert classify_veto_reason("ST/退市风险股（*ST某股）") == "ST/退市"
    assert classify_veto_reason("高风险公告[立案]: 立案告知书") == "高风险公告"
    assert classify_veto_reason("审计机构变更公告[变更会计师事务所]: xxx") == "审计机构变更"
    assert classify_veto_reason("非标审计意见（保留意见）") == "非标审计"
    assert classify_veto_reason("营收逼近退市红线（2.10亿 < 4.0亿）") == "营收退市红线"
    assert classify_veto_reason("大股东质押率过高（75.0% > 60%）") == "大股东高质押"
    assert classify_veto_reason("商誉占比过高（45.0% > 30%）") == "高商誉"
    assert classify_veto_reason("疑似存贷双高（货币资金/总资产=0.30, 有息负债/总资产=0.32）") == "存贷双高"
    assert classify_veto_reason("经营性现金流连续3年为负") == "连续负现金流"
    assert classify_veto_reason("资产负债率过高（82.0% > 65%）") == "高负债"
    assert classify_veto_reason("毛利率为负（-3.5%）") == "负毛利"
    assert classify_veto_reason("单季营收深度崩塌（-48.0% < -35%）") == "营收深度崩塌"


