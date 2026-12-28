# -*- coding: utf-8 -*-
"""垃圾股排雷过滤引擎与采集解析逻辑单元测试。"""

from __future__ import annotations

import pandas as pd

from backend_core.analysis.fundamental_flags import scan_notice_risks
from backend_core.analysis.trash_stock_filter import (
    TrashStockFilterConfig,
    evaluate_trash_stock_risk,
    is_financial_industry,
)
from backend_core.data_collectors.akshare.financial_risk_snapshot import parse_stock_risk_rows


def test_st_and_delist_hard_block():
    res = evaluate_trash_stock_risk(code="000001", name="*ST示例", latest_price=2.5)
    assert res["trash_hard_blocked"] is True
    assert res["trash_risk_level"] == "high"
    assert any(f["code"] == "st_or_delist" for f in res["trash_risk_flags"])


def test_par_value_delist_20_days_below_1():
    res = evaluate_trash_stock_risk(
        code="000002", name="低价股", latest_price=0.85, below_1_days=20
    )
    assert res["trash_hard_blocked"] is True
    assert any(f["code"] == "par_value_delist" for f in res["trash_risk_flags"])


def test_revenue_below_3e8_and_loss_hard_block():
    res = evaluate_trash_stock_risk(
        code="000003",
        name="微营收亏损",
        latest_price=5.0,
        risk_snapshots=[
            {
                "report_date": "20251231",
                "report_type": "annual",
                "revenue": 2.5e8,
                "total_profit": -1e7,
                "net_profit": -1.2e7,
                "deducted_net_profit": -2e7,
                "net_assets": 5e8,
            }
        ],
    )
    assert res["trash_hard_blocked"] is True
    assert any(f["code"] == "profit_neg_rev_low" for f in res["trash_risk_flags"])


def test_negative_net_assets_and_non_standard_audit():
    res = evaluate_trash_stock_risk(
        code="000004",
        name="资不抵债",
        latest_price=3.0,
        risk_snapshots=[
            {
                "report_date": "20251231",
                "report_type": "annual",
                "net_assets": -5e7,
                "audit_opinion": "无法表示意见",
                "is_non_standard_audit": True,
            }
        ],
    )
    codes = {f["code"] for f in res["trash_risk_flags"]}
    assert "negative_net_assets" in codes
    assert "non_standard_audit" in codes
    assert res["trash_hard_blocked"] is True


def test_3y_consecutive_deducted_loss_hard_block():
    snaps = [
        {"report_date": "20251231", "report_type": "annual", "deducted_net_profit": -1e7, "revenue": 10e8},
        {"report_date": "20241231", "report_type": "annual", "deducted_net_profit": -2e7, "revenue": 10e8},
        {"report_date": "20231231", "report_type": "annual", "deducted_net_profit": -3e7, "revenue": 10e8},
    ]
    res = evaluate_trash_stock_risk(code="000005", name="连亏股", latest_price=6.0, risk_snapshots=snaps)
    assert res["trash_hard_blocked"] is True
    assert any(f["code"] == "consecutive_deducted_loss" for f in res["trash_risk_flags"])


def test_high_debt_ratio_skipped_for_bank():
    assert is_financial_industry("银行") is True
    snaps = [{"report_date": "20251231", "debt_to_asset_ratio": 92.0, "net_assets": 1e11}]
    bank_res = evaluate_trash_stock_risk(
        code="600036", name="某银行", industry="银行", latest_price=35.0, risk_snapshots=snaps
    )
    assert bank_res["trash_hard_blocked"] is False

    mfg_res = evaluate_trash_stock_risk(
        code="000006", name="某制造", industry="机械设备", latest_price=8.0, risk_snapshots=snaps
    )
    assert mfg_res["trash_hard_blocked"] is True
    assert any(f["code"] == "high_debt_ratio" for f in mfg_res["trash_risk_flags"])


def test_high_goodwill_and_cash_debt_both_high():
    snaps = [
        {
            "report_date": "20251231",
            "report_type": "annual",
            "total_assets": 10e8,
            "net_assets": 5e8,
            "goodwill": 2e8,  # 40% > 30%
            "monetary_funds": 3e8,  # 30% of assets
            "short_term_debt": 2e8,  # 66.7% of cash
        }
    ]
    res = evaluate_trash_stock_risk(code="000007", name="高商誉", latest_price=10.0, risk_snapshots=snaps)
    codes = {f["code"] for f in res["trash_risk_flags"]}
    assert "high_goodwill_ratio" in codes
    assert "cash_and_debt_both_high" in codes
    assert res["trash_hard_blocked"] is True


def test_low_price_near_revenue_3e8():
    snaps = [{"report_date": "20251231", "report_type": "annual", "revenue": 3.2e8, "deducted_net_profit": 1e6}]
    res = evaluate_trash_stock_risk(code="000008", name="边缘股", latest_price=1.8, risk_snapshots=snaps)
    assert res["trash_hard_blocked"] is True
    assert any(f["code"] == "low_price_near_rev_3e8" for f in res["trash_risk_flags"])


def test_audit_firm_change_in_window_elevated():
    notices = [
        {"notice_title": "关于变更会计师事务所的公告", "publish_date": "2026-01-15"},
    ]
    risks = scan_notice_risks(notices)
    res = evaluate_trash_stock_risk(
        code="000009",
        name="换所股",
        latest_price=10.0,
        notice_risks=risks,
        asof_date="2026-01-20",
        config=TrashStockFilterConfig(),
    )
    assert any(f["code"] == "audit_firm_change_window" for f in res["trash_risk_flags"])
    assert res["trash_risk_level"] == "high"


def test_clean_stock_passes():
    snaps = [
        {
            "report_date": "20251231",
            "report_type": "annual",
            "revenue": 50e8,
            "deducted_net_profit": 5e8,
            "net_assets": 20e8,
            "debt_to_asset_ratio": 35.0,
            "goodwill_to_net_assets_ratio": 5.0,
            "operating_cash_flow": 6e8,
            "pledge_ratio": 5.0,
            "audit_opinion": "标准无保留意见",
            "is_non_standard_audit": False,
        }
    ]
    res = evaluate_trash_stock_risk(
        code="600519",
        name="优质白马",
        industry="白酒",
        latest_price=100.0,
        pb_ratio=5.0,
        pe_dynamic=20.0,
        risk_snapshots=snaps,
    )
    assert res["trash_hard_blocked"] is False
    assert res["trash_risk_level"] == "none"
    assert res["trash_risk_score"] == 0


def test_parse_stock_risk_rows_computes_ratios():
    bal = pd.DataFrame(
        [
            {
                "REPORT_DATE": "2025-12-31 00:00:00",
                "TOTAL_ASSETS": 1000.0,
                "TOTAL_LIABILITIES": 400.0,
                "TOTAL_PARENT_EQUITY": 600.0,
                "GOODWILL": 120.0,
                "MONETARYFUNDS": 250.0,
                "SHORT_LOAN": 50.0,
            }
        ]
    )
    profit = pd.DataFrame(
        [
            {
                "REPORT_DATE": "2025-12-31 00:00:00",
                "TOTAL_OPERATE_INCOME": 500.0,
                "OPERATE_INCOME": 500.0,
                "TOTAL_PROFIT": 100.0,
                "PARENT_NETPROFIT": 80.0,
                "DEDUCT_PARENT_NETPROFIT": 75.0,
            }
        ]
    )
    cf = pd.DataFrame(
        [{"REPORT_DATE": "2025-12-31 00:00:00", "NETCASH_OPERATE": 90.0}]
    )
    rows = parse_stock_risk_rows("000001", balance_df=bal, profit_df=profit, cashflow_df=cf)
    assert len(rows) == 1
    r = rows[0]
    assert r["report_date"] == "20251231"
    assert r["report_type"] == "annual"
    assert r["debt_to_asset_ratio"] == 40.0
    assert r["goodwill_to_net_assets_ratio"] == 20.0
    assert r["deducted_net_profit"] == 75.0
    assert r["operating_cash_flow"] == 90.0


# ── Phase 1 (v2) 新增回归测试 ──

def test_board_detection_and_segmented_revenue_redline():
    from backend_core.analysis.fundamental_flags import cn_board_segment_of, detect_cn_board

    assert detect_cn_board("302132") == "CYB"
    assert cn_board_segment_of("302132") == "CYB"
    assert detect_cn_board("688180") == "KCB"
    assert detect_cn_board("830799") == "BJ"

    # 创业板 2.0 亿亏损：不应触发主板 3 亿红线
    cyb_ok = evaluate_trash_stock_risk(
        code="302132",
        name="创业板示例",
        latest_price=15.0,
        risk_snapshots=[{"report_date": "20251231", "report_type": "annual", "revenue": 2.0e8, "net_profit": -1e7}],
    )
    assert not any(f["code"] == "profit_neg_rev_low" for f in cyb_ok["trash_risk_flags"])

    # 创业板 0.8 亿亏损：触发双创 1 亿红线硬阻断
    cyb_bad = evaluate_trash_stock_risk(
        code="300001",
        name="创业板微营收",
        latest_price=5.0,
        risk_snapshots=[{"report_date": "20251231", "report_type": "annual", "revenue": 0.8e8, "net_profit": -1e7}],
    )
    assert cyb_bad["trash_hard_blocked"] is True
    assert any(f["code"] == "profit_neg_rev_low" for f in cyb_bad["trash_risk_flags"])

    # 北交所 0.4 亿亏损：触发 0.5 亿红线
    bj_bad = evaluate_trash_stock_risk(
        code="830799",
        name="北交微营收",
        latest_price=6.0,
        risk_snapshots=[{"report_date": "20251231", "report_type": "annual", "revenue": 0.4e8, "net_profit": -5e6}],
    )
    assert bj_bad["trash_hard_blocked"] is True
    assert any(f["code"] == "profit_neg_rev_low" for f in bj_bad["trash_risk_flags"])


def test_kcb_u_exempt_3y_loss_but_keep_revenue_redline():
    snaps = [
        {"report_date": "20251231", "report_type": "annual", "deducted_net_profit": -1e8, "revenue": 5e8},
        {"report_date": "20241231", "report_type": "annual", "deducted_net_profit": -1e8, "revenue": 4e8},
        {"report_date": "20231231", "report_type": "annual", "deducted_net_profit": -1e8, "revenue": 3e8},
    ]
    res = evaluate_trash_stock_risk(code="688180", name="创新药-U", latest_price=30.0, risk_snapshots=snaps)
    assert res["trash_hard_blocked"] is False
    assert any(f["code"] == "kcb_u_consecutive_loss" for f in res["trash_risk_flags"])


def test_par_value_5_days_and_low_price_mutex_large_cap():
    # 沪深连续 5 天低于 1 元即提前硬阻断
    r5 = evaluate_trash_stock_risk(code="000010", name="面值危股", latest_price=0.92, below_1_days=5)
    assert r5["trash_hard_blocked"] is True
    assert any(f["code"] == "par_value_delist" for f in r5["trash_risk_flags"])

    # 低价大盘国企（1.8元，市值 500 亿）不触发低价提示
    big = evaluate_trash_stock_risk(
        code="600010", name="某大盘钢铁", latest_price=1.80, total_mv_yuan=500e8
    )
    assert not any(f["code"] in ("low_price_stock", "price_near_1") for f in big["trash_risk_flags"])


def test_mv_delist_redline_and_pre_20241030_threshold():
    # 主板连续 20 天总市值 < 5 亿硬阻断
    r_mv = evaluate_trash_stock_risk(
        code="600111", name="微盘股", latest_price=4.0, total_mv_yuan=4.5e8, below_mv_redline_days=20
    )
    assert r_mv["trash_hard_blocked"] is True
    assert any(f["code"] == "mv_delist_redline" for f in r_mv["trash_risk_flags"])


def test_missing_deducted_revenue_near_redline_warns():
    res = evaluate_trash_stock_risk(
        code="600222",
        name="保壳边缘",
        latest_price=4.0,
        risk_snapshots=[
            {"report_date": "20251231", "report_type": "annual", "revenue": 3.2e8, "net_profit": -2e7}
        ],
    )
    assert any(f["code"] == "rev_near_redline_no_deducted" for f in res["trash_risk_flags"])
    assert res["trash_risk_level"] == "high"


def test_ic_audit_opinion_levels():
    severe = evaluate_trash_stock_risk(
        code="000101",
        name="内控否定",
        latest_price=5.0,
        risk_snapshots=[{"report_date": "20251231", "report_type": "annual", "internal_control_opinion": "否定意见"}],
    )
    assert severe["trash_hard_blocked"] is True
    assert any(f["code"] == "non_standard_ic_audit" for f in severe["trash_risk_flags"])

    moderate = evaluate_trash_stock_risk(
        code="000102",
        name="内控强调",
        latest_price=5.0,
        risk_snapshots=[{"report_date": "20251231", "report_type": "annual", "internal_control_opinion": "带强调事项段的无保留意见"}],
    )
    assert moderate["trash_hard_blocked"] is False
    assert any(f["code"] == "ic_audit_attention" for f in moderate["trash_risk_flags"])


def test_notice_anti_false_positive_and_real_counterexamples():
    # 审查意见点名的 4 条真实反例：绝不能被误豁免！
    real_danger = [
        {"notice_title": "ST旭蓝:关于无法在责令改正期限内完成资金占用整改暨股票停牌的进展公告", "publish_date": "2025-05-10"},
        {"notice_title": "*ST迪威:关于撤销退市风险警示并继续实施其他风险警示暨股票停牌、变更公司简称的公告", "publish_date": "2025-06-01"},
        {"notice_title": "*ST摩登:关于申请撤销其他风险警示暨继续被实施退市风险警示的公告", "publish_date": "2025-06-02"},
        {"notice_title": "众泰汽车:关于公司破产企业财产处置专用账户股份解除司法冻结暨继续被司法冻结的公告", "publish_date": "2025-06-03"},
    ]
    risks = scan_notice_risks(real_danger)
    assert len(risks) == 4
    assert all(r["severity"] == "high" for r in risks)

    # 正常/澄清/利好公告：绝不能误杀！
    safe_notices = [
        {"notice_title": "某公司:关于不存在控股股东资金占用及违规担保的专项说明", "publish_date": "2025-04-20"},
        {"notice_title": "某公司:关于为全资子公司提供担保的进展公告", "publish_date": "2025-04-21"},
        {"notice_title": "某公司:2025年度内部控制评价报告", "publish_date": "2025-04-22"},
        {"notice_title": "某公司:关于收到不予行政处罚决定书的公告", "publish_date": "2025-04-23"},
        {"notice_title": "某公司:关于出售亏损子公司股权的公告", "publish_date": "2025-04-24"},
        {"notice_title": "某公司:关于全部解除银行账户冻结的公告", "publish_date": "2025-04-25"},
    ]
    assert scan_notice_risks(safe_notices) == []

    # 同一立案事件多次进展公告合并计分，不重复累加
    multi_inv = [
        {"notice_title": "关于收到中国证监会立案告知书的公告", "publish_date": "2025-05-01"},
        {"notice_title": "关于立案调查进展暨风险提示公告", "publish_date": "2025-06-01"},
        {"notice_title": "关于立案调查进展暨风险提示公告（二）", "publish_date": "2025-07-01"},
    ]
    res = evaluate_trash_stock_risk(
        code="000333", name="立案股", latest_price=8.0, notice_risks=scan_notice_risks(multi_inv)
    )
    inv_flags = [f for f in res["trash_risk_flags"] if "investigation" in f["code"]]
    assert len(inv_flags) == 1
    assert "共3条" in inv_flags[0]["label"]
    assert res["trash_hard_blocked"] is True


def test_board_liquidity_and_strict_preset():
    # 北交所 1000 万成交额不触发预警（阈值 800 万）
    bj_ok = evaluate_trash_stock_risk(
        code="830001", name="北交正常", latest_price=12.0, avg_amount_20d_yuan=1.0e7, valid_trade_days_20d=20
    )
    assert not any(f["code"] in ("severe_illiquidity", "low_liquidity") for f in bj_ok["trash_risk_flags"])

    # 主板 1000 万成交额：标准模式预警不阻断，严格模式硬阻断
    main_std = evaluate_trash_stock_risk(
        code="600333", name="主板僵尸", latest_price=6.0, avg_amount_20d_yuan=1.0e7, valid_trade_days_20d=20,
        config=TrashStockFilterConfig.standard(),
    )
    assert main_std["trash_hard_blocked"] is False
    assert any(f["code"] == "severe_illiquidity" for f in main_std["trash_risk_flags"])

    main_strict = evaluate_trash_stock_risk(
        code="600333", name="主板僵尸", latest_price=6.0, avg_amount_20d_yuan=1.0e7, valid_trade_days_20d=20,
        config=TrashStockFilterConfig.strict(),
    )
    assert main_strict["trash_hard_blocked"] is True


def test_orthogonal_data_completeness():
    # 无财报快照但触发低价：completeness=minimal 且不覆盖 risk_level
    r_min = evaluate_trash_stock_risk(code="000555", name="缺数据股", latest_price=1.10, total_mv_yuan=15e8)
    assert r_min["trash_data_completeness"] == "minimal"
    assert r_min["trash_risk_level"] == "medium"

    # 完整 3 年年报 + 审计 + 市值：completeness=full
    snaps = [
        {"report_date": "20251231", "report_type": "annual", "revenue": 50e8, "deducted_net_profit": 5e8, "audit_opinion": "标准无保留意见", "is_non_standard_audit": False},
        {"report_date": "20241231", "report_type": "annual", "revenue": 45e8, "deducted_net_profit": 4e8},
        {"report_date": "20231231", "report_type": "annual", "revenue": 40e8, "deducted_net_profit": 3e8},
    ]
    r_full = evaluate_trash_stock_risk(
        code="600519", name="白马", industry="白酒", latest_price=1500.0, total_mv_yuan=18000e8, risk_snapshots=snaps
    )
    assert r_full["trash_data_completeness"] == "full"
    assert r_full["trash_risk_level"] == "none"


def test_turnaround_sync_board_revenue_and_notice_veto():
    from backend_core.strategies.turnaround.config import DEFAULT_TURNAROUND_CONFIG
    from backend_core.strategies.turnaround.fundamental_filter import evaluate_turnaround_fundamentals

    # 创业板 2.0 亿通过（安全垫 1.5 亿）；主板 2.0 亿被否决（安全垫 4.0 亿）
    cyb = evaluate_turnaround_fundamentals(
        name="创业板反转", code="300123", extra_metrics={"annual_revenue_yuan": 2.0e8}, cfg=DEFAULT_TURNAROUND_CONFIG
    )
    assert cyb["passed"] is True
    main = evaluate_turnaround_fundamentals(
        name="主板反转", code="600123", extra_metrics={"annual_revenue_yuan": 2.0e8}, cfg=DEFAULT_TURNAROUND_CONFIG
    )
    assert main["passed"] is False

    # 反例：ST旭蓝资金占用公告必须一票否决
    veto = evaluate_turnaround_fundamentals(
        name="示例股",
        code="000040",
        notices=[{"notice_title": "ST旭蓝:关于无法在责令改正期限内完成资金占用整改暨股票停牌的进展公告", "publish_date": "2025-05-10"}],
        cfg=DEFAULT_TURNAROUND_CONFIG,
    )
    assert veto["passed"] is False


# ── Phase 2 (P1) 新增回归测试 ──

def test_parse_risk_rows_tristate_opinion_and_strict_interest_income():
    bal = pd.DataFrame(
        [
            {
                "REPORT_DATE": "2025-12-31",
                "NOTICE_DATE": "2026-04-20",
                "TOTAL_ASSETS": 1000.0,
                "TOTAL_LIABILITIES": 500.0,
                "TOTAL_PARENT_EQUITY": 500.0,
                "MONETARYFUNDS": 300.0,
                "SHORT_LOAN": 50.0,
                "NONCURRENT_LIAB_1YEAR": 80.0,
                "LONG_LOAN": 120.0,
                "BOND_PAYABLE": 50.0,
                "TOTAL_OTHER_RECE": 150.0,
                "OPINION_TYPE": "保留意见",
            },
            {
                "REPORT_DATE": "2024-12-31",
                "TOTAL_ASSETS": 900.0,
                "TOTAL_LIABILITIES": 400.0,
                "TOTAL_PARENT_EQUITY": 500.0,
                # 缺失 OPINION_TYPE：必须为 None，绝不能置 False
            },
        ]
    )
    profit = pd.DataFrame(
        [
            {
                "REPORT_DATE": "2025-12-31",
                "OPERATE_INCOME": 600.0,
                "INTEREST_INCOME": 999.0,  # 非财务费用口径，严禁跨口径回退
                "FE_INTEREST_INCOME": 2.0,
                "FE_INTEREST_EXPENSE": 15.0,
            }
        ]
    )
    rows = parse_stock_risk_rows("000001", balance_df=bal, profit_df=profit)
    r25, r24 = rows[0], rows[1]
    assert r25["interest_bearing_debt"] == 300.0
    assert r25["long_term_debt"] == 170.0
    assert r25["other_receivables"] == 150.0
    assert r25["other_receivables_source"] == "TOTAL_OTHER_RECE"
    assert r25["interest_income"] == 2.0  # 严格锁定 FE_INTEREST_INCOME
    assert r25["audit_opinion"] == "保留意见"
    assert r25["is_non_standard_audit"] is True
    assert r25["audit_ann_date"] == "20260420"
    assert r24["audit_opinion"] is None
    assert r24["is_non_standard_audit"] is None


def test_phase2_debt_cash_short_ratio_and_high_leverage_industry():
    # 建筑装饰央企：总负债率 83% 但现金充足、有息负债低 -> 不应一刀切硬阻断
    cscec = evaluate_trash_stock_risk(
        code="601668",
        name="某建筑央企",
        industry="建筑装饰",
        latest_price=5.5,
        risk_snapshots=[
            {
                "report_date": "20251231",
                "report_type": "annual",
                "total_assets": 1000e8,
                "total_liabilities": 830e8,
                "debt_to_asset_ratio": 83.0,
                "monetary_funds": 150e8,
                "short_term_debt": 30e8,
                "non_current_liab_due_1y": 20e8,
                "interest_bearing_debt": 150e8,
            }
        ],
    )
    assert cscec["trash_hard_blocked"] is False

    # 债务违约高危：现金短债比 0.25 (< 0.5) 且有息负债率 50% (> 40%) -> 硬阻断
    crisis = evaluate_trash_stock_risk(
        code="000888",
        name="高债危股",
        industry="机械设备",
        latest_price=4.0,
        risk_snapshots=[
            {
                "report_date": "20251231",
                "report_type": "annual",
                "total_assets": 100e8,
                "monetary_funds": 5e8,
                "short_term_debt": 10e8,
                "non_current_liab_due_1y": 10e8,
                "interest_bearing_debt": 50e8,
            }
        ],
    )
    assert crisis["trash_hard_blocked"] is True
    assert any(f["code"] == "severe_cash_short_debt" for f in crisis["trash_risk_flags"])


def test_phase2_goodwill_tiering_and_low_interest_cash_debt():
    # 40% 商誉 + 年报 ROE 15% + 扣非正增长 -> 降级中度提示，不硬阻断
    healthy_gw = evaluate_trash_stock_risk(
        code="000333",
        name="优质并购龙头",
        industry="家用电器",
        latest_price=60.0,
        risk_snapshots=[
            {
                "report_date": "20251231",
                "report_type": "annual",
                "net_assets": 100e8,
                "net_profit": 15e8,
                "deducted_net_profit": 14e8,
                "goodwill": 40e8,
                "goodwill_to_net_assets_ratio": 40.0,
            },
            {
                "report_date": "20241231",
                "report_type": "annual",
                "net_assets": 90e8,
                "net_profit": 13e8,
                "deducted_net_profit": 12e8,
            },
        ],
    )
    assert healthy_gw["trash_hard_blocked"] is False
    assert any(f["code"] == "goodwill_watch_healthy" for f in healthy_gw["trash_risk_flags"])

    # 存贷双高 + 年化存款利率 0.3% (< 1.0%) -> 升级高危，strict 模式硬阻断
    fake_cash_snaps = [
        {
            "report_date": "20251231",
            "report_type": "annual",
            "total_assets": 100e8,
            "monetary_funds": 30e8,
            "interest_bearing_debt": 30e8,
            "interest_income": 0.09e8,  # 0.3%
        }
    ]
    r_std = evaluate_trash_stock_risk(
        code="000999", name="疑似假现金", industry="化工", latest_price=8.0,
        risk_snapshots=fake_cash_snaps, config=TrashStockFilterConfig.standard(),
    )
    assert any(f["code"] == "cash_debt_low_interest" for f in r_std["trash_risk_flags"])
    assert r_std["trash_hard_blocked"] is False

    r_strict = evaluate_trash_stock_risk(
        code="000999", name="疑似假现金", industry="化工", latest_price=8.0,
        risk_snapshots=fake_cash_snaps, config=TrashStockFilterConfig.strict(),
    )
    assert r_strict["trash_hard_blocked"] is True


def test_phase2_other_receivables_ocf_ratio_and_pledge_total_shares_scale():
    snaps = [
        {
            "report_date": "20251231",
            "report_type": "annual",
            "total_assets": 100e8,
            "revenue": 40e8,
            "other_receivables": 15e8,  # 15% > 10%
            "accounts_receivable": 25e8,  # 62.5% > 50%
            "inventory": 45e8,  # 45% > 40%
            "net_profit": 2e8,
            "operating_cash_flow": 0.2e8,
        },
        {"report_date": "20241231", "report_type": "annual", "net_profit": 2e8, "operating_cash_flow": 0.2e8},
        {"report_date": "20231231", "report_type": "annual", "net_profit": 2e8, "operating_cash_flow": 0.2e8},
    ]
    res = evaluate_trash_stock_risk(
        code="000777",
        name="财务质量差",
        industry="通用设备",
        latest_price=10.0,
        risk_snapshots=snaps,
        pledge_info={"pledge_ratio": 55.0, "trade_date": "20261225"},
    )
    fcodes = {f["code"] for f in res["trash_risk_flags"]}
    assert "suspect_other_receivables" in fcodes
    assert "high_accounts_receivable" in fcodes
    assert "high_inventory_ratio" in fcodes
    assert "low_ocf_to_profit" in fcodes
    assert "extreme_pledge_ratio" in fcodes


# ── Phase 3 (P2) 新增回归测试 ──

def test_phase3_earnings_forecast_and_calendar_window_weighting():
    # 1 月 25 日业绩预告窗口 + 预告续亏 -> 触发 forecast_loss + calendar_high_risk_window (+15)
    r_jan = evaluate_trash_stock_risk(
        code="000666",
        name="预告续亏股",
        latest_price=5.0,
        earnings_forecast={"report_date": "20251231", "forecast_type": "续亏", "change_pct_min": -80.0},
        asof_date="2026-01-25",
    )
    fcodes_jan = {f["code"] for f in r_jan["trash_risk_flags"]}
    assert "forecast_loss" in fcodes_jan
    assert "calendar_high_risk_window" in fcodes_jan
    assert r_jan["trash_risk_score"] == 50  # 35 + 15

    # 非高危窗口（如 7 月 10 日）：只触发 forecast_loss，不触发日历加权
    r_jul = evaluate_trash_stock_risk(
        code="000666",
        name="预告续亏股",
        latest_price=5.0,
        earnings_forecast={"report_date": "20260630", "forecast_type": "续亏", "change_pct_min": -80.0},
        asof_date="2026-07-10",
    )
    fcodes_jul = {f["code"] for f in r_jul["trash_risk_flags"]}
    assert "forecast_loss" in fcodes_jul
    assert "calendar_high_risk_window" not in fcodes_jul
    assert r_jul["trash_risk_score"] == 35


def test_evaluate_stock_trash_detail_uses_shadow_mode(monkeypatch):
    from backend_core.analysis import trash_stock_filter as tsf

    captured = {}

    def fake_apply(db, items, **kwargs):
        captured["mode"] = kwargs.get("mode")
        captured["code"] = items[0]["code"]
        row = dict(items[0])
        row.update(
            {
                "trash_risk_level": "low",
                "trash_risk_label": "低风险提示",
                "trash_risk_score": 10,
                "trash_hard_blocked": False,
                "trash_block_reasons": [],
                "trash_risk_flags": [
                    {"severity": "low", "label": "ROE 为负（-2.2%）", "score": 10}
                ],
                "trash_data_completeness": "full",
                "trash_data_coverage": {"board_label": "创业板", "missing_items": []},
            }
        )
        return [row], {}

    monkeypatch.setattr(tsf, "apply_trash_stock_filter", fake_apply)
    out = tsf.evaluate_stock_trash_detail(None, code="SZ300750", name="示例")
    assert captured["mode"] == "shadow"
    assert captured["code"] == "300750"
    assert out["trash_risk_score"] == 10
    assert out["trash_risk_flags"][0]["label"].startswith("ROE 为负")
    assert out["trash_data_coverage"]["board_label"] == "创业板"
    assert tsf.evaluate_stock_trash_detail(None, code="00700") is None


def test_phase3_middleware_strategy_preset_resolution():
    from backend_api.trash_filter_middleware import resolve_trash_preset

    # 策略默认映射
    assert resolve_trash_preset("/api/screening/canslim", {}) == "strict"
    assert resolve_trash_preset("/api/stock/sepa/screen", {}) == "strict"
    assert resolve_trash_preset("/api/screening/gms", {}) == "standard"
    # 用户显式查询参数优先覆盖策略默认映射
    assert resolve_trash_preset("/api/screening/canslim", {"trash_preset": "standard"}) == "standard"
    assert resolve_trash_preset("/api/screening/gms", {"trash_preset": "strict"}) == "strict"
