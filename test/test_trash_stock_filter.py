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
