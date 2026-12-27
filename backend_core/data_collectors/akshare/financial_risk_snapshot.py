# -*- coding: utf-8 -*-
"""AkShare 财务排雷风险快照 & 股权质押历史采集器。

采集范围（默认近 16 期，覆盖最近 4 年完整年报 + 季报）：
- 利润表：营业总收入、营业收入、营业成本、毛利率、利润总额、归母净利润、扣非净利润、
  财务费用-利息收入（FE_INTEREST_INCOME）、财务费用-利息费用（FE_INTEREST_EXPENSE）
- 资产负债表：总资产、总负债、归母净资产、资产负债率、货币资金、短期借款、
  一年内到期非流动负债、应付短期债券、长期借款+应付债券、近似有息负债、
  应收账款、其他应收款（及来源列）、存货、商誉、商誉/净资产、审计意见（OPINION_TYPE，三态防覆盖）
- 现金流量表：经营活动现金流净额
- 独立质押历史表（stock_pledge_ratio_history）：中登全公司质押占总股本比例

用法示例：
  python -m backend_core.data_collectors.akshare.financial_risk_snapshot --codes 000001,600519
  python -m backend_core.data_collectors.akshare.financial_risk_snapshot --all --backfill-new-cols --workers 4
  python -m backend_core.data_collectors.akshare.financial_risk_snapshot --sync-pledge
"""

from __future__ import annotations

import argparse
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

import akshare as ak
import pandas as pd
import requests
from sqlalchemy import text

from backend_core.analysis.trash_stock_filter import _is_non_standard_opinion
from backend_core.database.db import SessionLocal

logger = logging.getLogger(__name__)

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS stock_financial_risk_snapshot (
    code VARCHAR(16) NOT NULL,
    report_date VARCHAR(8) NOT NULL,
    ann_date VARCHAR(8),
    report_type VARCHAR(16),
    ts_code VARCHAR(16),
    source VARCHAR(32),
    total_revenue DOUBLE PRECISION,
    revenue DOUBLE PRECISION,
    deducted_revenue DOUBLE PRECISION,
    operating_cost DOUBLE PRECISION,
    gross_margin_pct DOUBLE PRECISION,
    total_profit DOUBLE PRECISION,
    net_profit DOUBLE PRECISION,
    deducted_net_profit DOUBLE PRECISION,
    total_assets DOUBLE PRECISION,
    total_liabilities DOUBLE PRECISION,
    net_assets DOUBLE PRECISION,
    debt_to_asset_ratio DOUBLE PRECISION,
    monetary_funds DOUBLE PRECISION,
    short_term_debt DOUBLE PRECISION,
    non_current_liab_due_1y DOUBLE PRECISION,
    short_bond_payable DOUBLE PRECISION,
    long_term_debt DOUBLE PRECISION,
    interest_bearing_debt DOUBLE PRECISION,
    accounts_receivable DOUBLE PRECISION,
    other_receivables DOUBLE PRECISION,
    other_receivables_source VARCHAR(24),
    inventory DOUBLE PRECISION,
    goodwill DOUBLE PRECISION,
    goodwill_to_net_assets_ratio DOUBLE PRECISION,
    interest_income DOUBLE PRECISION,
    interest_expense DOUBLE PRECISION,
    operating_cash_flow DOUBLE PRECISION,
    pledge_ratio DOUBLE PRECISION,
    audit_opinion TEXT,
    is_non_standard_audit BOOLEAN,
    internal_control_opinion VARCHAR(64),
    is_non_standard_ic_audit BOOLEAN,
    audit_ann_date VARCHAR(8),
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, report_date)
);
CREATE INDEX IF NOT EXISTS idx_stock_fin_risk_report_date
    ON stock_financial_risk_snapshot (report_date DESC);

CREATE TABLE IF NOT EXISTS stock_pledge_ratio_history (
    code VARCHAR(16) NOT NULL,
    trade_date VARCHAR(8) NOT NULL,
    pledge_ratio DOUBLE PRECISION,
    pledge_count INTEGER,
    pledge_shares DOUBLE PRECISION,
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_pledge_code_date
    ON stock_pledge_ratio_history (code, trade_date DESC);

CREATE TABLE IF NOT EXISTS stock_earnings_forecast (
    code VARCHAR(16) NOT NULL,
    report_date VARCHAR(8) NOT NULL,
    ann_date VARCHAR(8) NOT NULL,
    forecast_type VARCHAR(32) NOT NULL DEFAULT '',
    predict_indicator VARCHAR(64) NOT NULL DEFAULT '',
    change_pct_min DOUBLE PRECISION,
    change_pct_max DOUBLE PRECISION,
    predict_amount_min DOUBLE PRECISION,
    predict_amount_max DOUBLE PRECISION,
    summary TEXT,
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, report_date, ann_date, forecast_type, predict_indicator)
);
CREATE INDEX IF NOT EXISTS idx_forecast_code_ann
    ON stock_earnings_forecast (code, ann_date DESC, report_date DESC);
"""


def ensure_risk_snapshot_table(db: Any) -> None:
    """幂等创建表并补齐新增列（生产环境以 Alembic 0027 迁移为准）。"""
    db.execute(text(CREATE_TABLE_SQL))
    for col_def in (
        "operating_cost DOUBLE PRECISION",
        "gross_margin_pct DOUBLE PRECISION",
        "non_current_liab_due_1y DOUBLE PRECISION",
        "short_bond_payable DOUBLE PRECISION",
        "long_term_debt DOUBLE PRECISION",
        "interest_bearing_debt DOUBLE PRECISION",
        "other_receivables DOUBLE PRECISION",
        "other_receivables_source VARCHAR(24)",
        "interest_income DOUBLE PRECISION",
        "interest_expense DOUBLE PRECISION",
        "internal_control_opinion VARCHAR(64)",
        "is_non_standard_ic_audit BOOLEAN",
        "audit_ann_date VARCHAR(8)",
    ):
        db.execute(text(f"ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS {col_def}"))
    db.commit()


UPSERT_SQL = text(
    """
    INSERT INTO stock_financial_risk_snapshot (
        code, report_date, ann_date, report_type, ts_code, source,
        total_revenue, revenue, deducted_revenue, operating_cost, gross_margin_pct,
        total_profit, net_profit, deducted_net_profit,
        total_assets, total_liabilities, net_assets,
        debt_to_asset_ratio, monetary_funds, short_term_debt,
        non_current_liab_due_1y, short_bond_payable, long_term_debt, interest_bearing_debt,
        accounts_receivable, other_receivables, other_receivables_source,
        inventory, goodwill, goodwill_to_net_assets_ratio,
        interest_income, interest_expense,
        operating_cash_flow, pledge_ratio,
        audit_opinion, is_non_standard_audit,
        internal_control_opinion, is_non_standard_ic_audit, audit_ann_date,
        update_time
    ) VALUES (
        :code, :report_date, :ann_date, :report_type, :ts_code, :source,
        :total_revenue, :revenue, :deducted_revenue, :operating_cost, :gross_margin_pct,
        :total_profit, :net_profit, :deducted_net_profit,
        :total_assets, :total_liabilities, :net_assets,
        :debt_to_asset_ratio, :monetary_funds, :short_term_debt,
        :non_current_liab_due_1y, :short_bond_payable, :long_term_debt, :interest_bearing_debt,
        :accounts_receivable, :other_receivables, :other_receivables_source,
        :inventory, :goodwill, :goodwill_to_net_assets_ratio,
        :interest_income, :interest_expense,
        :operating_cash_flow, :pledge_ratio,
        :audit_opinion, :is_non_standard_audit,
        :internal_control_opinion, :is_non_standard_ic_audit, :audit_ann_date,
        CURRENT_TIMESTAMP
    )
    ON CONFLICT (code, report_date) DO UPDATE SET
        ann_date = COALESCE(EXCLUDED.ann_date, stock_financial_risk_snapshot.ann_date),
        report_type = COALESCE(EXCLUDED.report_type, stock_financial_risk_snapshot.report_type),
        ts_code = COALESCE(EXCLUDED.ts_code, stock_financial_risk_snapshot.ts_code),
        source = COALESCE(EXCLUDED.source, stock_financial_risk_snapshot.source),
        total_revenue = COALESCE(EXCLUDED.total_revenue, stock_financial_risk_snapshot.total_revenue),
        revenue = COALESCE(EXCLUDED.revenue, stock_financial_risk_snapshot.revenue),
        deducted_revenue = COALESCE(EXCLUDED.deducted_revenue, stock_financial_risk_snapshot.deducted_revenue),
        operating_cost = COALESCE(EXCLUDED.operating_cost, stock_financial_risk_snapshot.operating_cost),
        gross_margin_pct = COALESCE(EXCLUDED.gross_margin_pct, stock_financial_risk_snapshot.gross_margin_pct),
        total_profit = COALESCE(EXCLUDED.total_profit, stock_financial_risk_snapshot.total_profit),
        net_profit = COALESCE(EXCLUDED.net_profit, stock_financial_risk_snapshot.net_profit),
        deducted_net_profit = COALESCE(EXCLUDED.deducted_net_profit, stock_financial_risk_snapshot.deducted_net_profit),
        total_assets = COALESCE(EXCLUDED.total_assets, stock_financial_risk_snapshot.total_assets),
        total_liabilities = COALESCE(EXCLUDED.total_liabilities, stock_financial_risk_snapshot.total_liabilities),
        net_assets = COALESCE(EXCLUDED.net_assets, stock_financial_risk_snapshot.net_assets),
        debt_to_asset_ratio = COALESCE(EXCLUDED.debt_to_asset_ratio, stock_financial_risk_snapshot.debt_to_asset_ratio),
        monetary_funds = COALESCE(EXCLUDED.monetary_funds, stock_financial_risk_snapshot.monetary_funds),
        short_term_debt = COALESCE(EXCLUDED.short_term_debt, stock_financial_risk_snapshot.short_term_debt),
        non_current_liab_due_1y = COALESCE(EXCLUDED.non_current_liab_due_1y, stock_financial_risk_snapshot.non_current_liab_due_1y),
        short_bond_payable = COALESCE(EXCLUDED.short_bond_payable, stock_financial_risk_snapshot.short_bond_payable),
        long_term_debt = COALESCE(EXCLUDED.long_term_debt, stock_financial_risk_snapshot.long_term_debt),
        interest_bearing_debt = COALESCE(EXCLUDED.interest_bearing_debt, stock_financial_risk_snapshot.interest_bearing_debt),
        accounts_receivable = COALESCE(EXCLUDED.accounts_receivable, stock_financial_risk_snapshot.accounts_receivable),
        other_receivables = COALESCE(EXCLUDED.other_receivables, stock_financial_risk_snapshot.other_receivables),
        other_receivables_source = COALESCE(EXCLUDED.other_receivables_source, stock_financial_risk_snapshot.other_receivables_source),
        inventory = COALESCE(EXCLUDED.inventory, stock_financial_risk_snapshot.inventory),
        goodwill = COALESCE(EXCLUDED.goodwill, stock_financial_risk_snapshot.goodwill),
        goodwill_to_net_assets_ratio = COALESCE(EXCLUDED.goodwill_to_net_assets_ratio, stock_financial_risk_snapshot.goodwill_to_net_assets_ratio),
        interest_income = COALESCE(EXCLUDED.interest_income, stock_financial_risk_snapshot.interest_income),
        interest_expense = COALESCE(EXCLUDED.interest_expense, stock_financial_risk_snapshot.interest_expense),
        operating_cash_flow = COALESCE(EXCLUDED.operating_cash_flow, stock_financial_risk_snapshot.operating_cash_flow),
        pledge_ratio = COALESCE(EXCLUDED.pledge_ratio, stock_financial_risk_snapshot.pledge_ratio),
        audit_opinion = COALESCE(EXCLUDED.audit_opinion, stock_financial_risk_snapshot.audit_opinion),
        is_non_standard_audit = COALESCE(EXCLUDED.is_non_standard_audit, stock_financial_risk_snapshot.is_non_standard_audit),
        internal_control_opinion = COALESCE(EXCLUDED.internal_control_opinion, stock_financial_risk_snapshot.internal_control_opinion),
        is_non_standard_ic_audit = COALESCE(EXCLUDED.is_non_standard_ic_audit, stock_financial_risk_snapshot.is_non_standard_ic_audit),
        audit_ann_date = COALESCE(EXCLUDED.audit_ann_date, stock_financial_risk_snapshot.audit_ann_date),
        update_time = CURRENT_TIMESTAMP
    """
)

PLEDGE_UPSERT_SQL = text(
    """
    INSERT INTO stock_pledge_ratio_history (
        code, trade_date, pledge_ratio, pledge_count, pledge_shares, update_time
    ) VALUES (
        :code, :trade_date, :pledge_ratio, :pledge_count, :pledge_shares, CURRENT_TIMESTAMP
    )
    ON CONFLICT (code, trade_date) DO UPDATE SET
        pledge_ratio = COALESCE(EXCLUDED.pledge_ratio, stock_pledge_ratio_history.pledge_ratio),
        pledge_count = COALESCE(EXCLUDED.pledge_count, stock_pledge_ratio_history.pledge_count),
        pledge_shares = COALESCE(EXCLUDED.pledge_shares, stock_pledge_ratio_history.pledge_shares),
        update_time = CURRENT_TIMESTAMP
    """
)

FORECAST_UPSERT_SQL = text(
    """
    INSERT INTO stock_earnings_forecast (
        code, report_date, ann_date, forecast_type, predict_indicator,
        change_pct_min, change_pct_max, predict_amount_min, predict_amount_max,
        summary, update_time
    ) VALUES (
        :code, :report_date, :ann_date, :forecast_type, :predict_indicator,
        :change_pct_min, :change_pct_max, :predict_amount_min, :predict_amount_max,
        :summary, CURRENT_TIMESTAMP
    )
    ON CONFLICT (code, report_date, ann_date, forecast_type, predict_indicator) DO UPDATE SET
        change_pct_min = COALESCE(EXCLUDED.change_pct_min, stock_earnings_forecast.change_pct_min),
        change_pct_max = COALESCE(EXCLUDED.change_pct_max, stock_earnings_forecast.change_pct_max),
        predict_amount_min = COALESCE(EXCLUDED.predict_amount_min, stock_earnings_forecast.predict_amount_min),
        predict_amount_max = COALESCE(EXCLUDED.predict_amount_max, stock_earnings_forecast.predict_amount_max),
        summary = COALESCE(EXCLUDED.summary, stock_earnings_forecast.summary),
        update_time = CURRENT_TIMESTAMP
    """
)


def _code_to_em_symbol(code: str) -> str:
    c = str(code).strip().zfill(6)
    if c.startswith("6"):
        return f"SH{c}"
    if c.startswith(("4", "8", "9")):
        return f"BJ{c}"
    return f"SZ{c}"


def _code_to_ts_code(code: str) -> str:
    c = str(code).strip().zfill(6)
    if c.startswith("6"):
        return f"{c}.SH"
    if c.startswith(("4", "8", "9")):
        return f"{c}.BJ"
    return f"{c}.SZ"


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(val, str):
        s = val.strip().replace(",", "").replace("%", "")
        if not s or s in ("--", "-", "None", "nan"):
            return None
        try:
            return float(s)
        except ValueError:
            return None
    try:
        x = float(val)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _safe_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    s = str(val).strip()
    if not s or s.lower() in ("none", "nan", "--", "-"):
        return None
    return s


def _norm_report_date(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip()
    digits = re.sub(r"\D", "", s)
    if len(digits) >= 8:
        return digits[:8]
    return None


def _pick(row: pd.Series, *cols: str) -> Optional[float]:
    for col in cols:
        if col in row.index:
            v = _safe_float(row.get(col))
            if v is not None:
                return v
    return None


def _pick_with_source(row: pd.Series, *cols: str) -> Tuple[Optional[float], Optional[str]]:
    for col in cols:
        if col in row.index:
            v = _safe_float(row.get(col))
            if v is not None:
                return v, col
    return None, None


def _parse_opinion_tristate(raw_opinion: Optional[str]) -> Tuple[Optional[str], Optional[bool]]:
    """从审计意见文本解析三态结果：(清洗后文本, True 非标 / False 标准无保留 / None 未知)。"""
    op = _safe_str(raw_opinion)
    if not op:
        return None, None
    if _is_non_standard_opinion(op):
        return op[:64], True
    if "无保留意见" in op:
        return op[:64], False
    return op[:64], None


def _call_with_timeout(fn: Callable[..., Any], timeout_sec: float, *args: Any, **kwargs: Any) -> Any:
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(fn, *args, **kwargs).result(timeout=timeout_sec)


def parse_stock_risk_rows(
    code: str,
    *,
    balance_df: Optional[pd.DataFrame] = None,
    profit_df: Optional[pd.DataFrame] = None,
    cashflow_df: Optional[pd.DataFrame] = None,
    max_periods: int = 16,
) -> List[Dict[str, Any]]:
    """合并三表 DataFrame 为 stock_financial_risk_snapshot 行字典列表（纯函数，三态防覆盖）。"""
    c = str(code).strip().zfill(6)
    ts_code = _code_to_ts_code(c)
    merged: Dict[str, Dict[str, Any]] = {}

    def _ensure(rd: str) -> Dict[str, Any]:
        if rd not in merged:
            merged[rd] = {
                "code": c,
                "report_date": rd,
                "ann_date": None,
                "report_type": "annual" if rd[4:8] == "1231" else "quarterly",
                "ts_code": ts_code,
                "source": "akshare_em",
                "total_revenue": None,
                "revenue": None,
                "deducted_revenue": None,
                "operating_cost": None,
                "gross_margin_pct": None,
                "total_profit": None,
                "net_profit": None,
                "deducted_net_profit": None,
                "total_assets": None,
                "total_liabilities": None,
                "net_assets": None,
                "debt_to_asset_ratio": None,
                "monetary_funds": None,
                "short_term_debt": None,
                "non_current_liab_due_1y": None,
                "short_bond_payable": None,
                "long_term_debt": None,
                "interest_bearing_debt": None,
                "accounts_receivable": None,
                "other_receivables": None,
                "other_receivables_source": None,
                "inventory": None,
                "goodwill": None,
                "goodwill_to_net_assets_ratio": None,
                "interest_income": None,
                "interest_expense": None,
                "operating_cash_flow": None,
                "pledge_ratio": None,
                # 严格保持 None 三态：仅当三表实际携带 OPINION_TYPE 时才置 True/False，绝不覆盖独立回填
                "audit_opinion": None,
                "is_non_standard_audit": None,
                "internal_control_opinion": None,
                "is_non_standard_ic_audit": None,
                "audit_ann_date": None,
            }
        return merged[rd]

    if isinstance(balance_df, pd.DataFrame) and not balance_df.empty:
        for _, row in balance_df.iterrows():
            rd = _norm_report_date(row.get("REPORT_DATE") or row.get("报告日期"))
            if not rd:
                continue
            rec = _ensure(rd)
            rec["total_assets"] = _pick(row, "TOTAL_ASSETS", "资产总计")
            rec["total_liabilities"] = _pick(row, "TOTAL_LIABILITIES", "负债合计")
            rec["net_assets"] = _pick(row, "TOTAL_PARENT_EQUITY", "归属于母公司股东权益合计", "TOTAL_EQUITY", "股东权益合计")
            rec["monetary_funds"] = _pick(row, "MONETARYFUNDS", "货币资金")
            st_loan = _pick(row, "SHORT_LOAN", "短期借款")
            due_1y = _pick(row, "NONCURRENT_LIAB_1YEAR", "一年内到期的非流动负债")
            st_bond = _pick(row, "SHORT_BOND_PAYABLE", "应付短期债券")
            lt_loan = _pick(row, "LONG_LOAN", "长期借款")
            bond_pay = _pick(row, "BOND_PAYABLE", "应付债券")

            rec["short_term_debt"] = st_loan
            rec["non_current_liab_due_1y"] = due_1y
            rec["short_bond_payable"] = st_bond
            lt_parts = [v for v in (lt_loan, bond_pay) if v is not None]
            if lt_parts:
                rec["long_term_debt"] = sum(lt_parts)
            ib_parts = [v for v in (st_loan, due_1y, st_bond, lt_loan, bond_pay) if v is not None]
            if ib_parts:
                rec["interest_bearing_debt"] = sum(ib_parts)

            rec["accounts_receivable"] = _pick(row, "ACCOUNTS_RECE", "应收账款")
            orece_val, orece_src = _pick_with_source(row, "OTHER_RECE", "其他应收款", "TOTAL_OTHER_RECE", "其他应收款合计")
            rec["other_receivables"] = orece_val
            rec["other_receivables_source"] = orece_src
            rec["inventory"] = _pick(row, "INVENTORY", "存货")
            rec["goodwill"] = _pick(row, "GOODWILL", "商誉")

            notice_dt = _norm_report_date(row.get("NOTICE_DATE") or row.get("公告日期"))
            if rec["ann_date"] is None:
                rec["ann_date"] = notice_dt

            # 提取东财三表原生自带的 OPINION_TYPE（三态防覆盖）
            op_txt, op_flag = _parse_opinion_tristate(row.get("OPINION_TYPE"))
            if op_txt is not None:
                rec["audit_opinion"] = op_txt
                rec["is_non_standard_audit"] = op_flag
                if notice_dt:
                    rec["audit_ann_date"] = notice_dt

    if isinstance(profit_df, pd.DataFrame) and not profit_df.empty:
        for _, row in profit_df.iterrows():
            rd = _norm_report_date(row.get("REPORT_DATE") or row.get("报告日期"))
            if not rd:
                continue
            rec = _ensure(rd)
            rec["total_revenue"] = _pick(row, "TOTAL_OPERATE_INCOME", "营业总收入")
            rec["revenue"] = _pick(row, "OPERATE_INCOME", "营业收入") or rec["total_revenue"]
            rec["operating_cost"] = _pick(row, "OPERATE_COST", "TOTAL_OPERATE_COST", "营业成本")
            rec["total_profit"] = _pick(row, "TOTAL_PROFIT", "利润总额")
            rec["net_profit"] = _pick(row, "PARENT_NETPROFIT", "归属于母公司所有者的净利润", "NETPROFIT", "净利润")
            rec["deducted_net_profit"] = _pick(
                row,
                "DEDUCT_PARENT_NETPROFIT",
                "扣除非经常性损益后的净利润",
                "扣非净利润",
            )
            # 严格锁定财务费用-利息收入/费用（严禁跨口径回退到 INTEREST_INCOME）
            rec["interest_income"] = _pick(row, "FE_INTEREST_INCOME")
            rec["interest_expense"] = _pick(row, "FE_INTEREST_EXPENSE")

            notice_dt = _norm_report_date(row.get("NOTICE_DATE") or row.get("公告日期"))
            if rec["ann_date"] is None:
                rec["ann_date"] = notice_dt
            if rec["audit_opinion"] is None:
                op_txt, op_flag = _parse_opinion_tristate(row.get("OPINION_TYPE"))
                if op_txt is not None:
                    rec["audit_opinion"] = op_txt
                    rec["is_non_standard_audit"] = op_flag
                    if notice_dt:
                        rec["audit_ann_date"] = notice_dt

    if isinstance(cashflow_df, pd.DataFrame) and not cashflow_df.empty:
        for _, row in cashflow_df.iterrows():
            rd = _norm_report_date(row.get("REPORT_DATE") or row.get("报告日期"))
            if not rd:
                continue
            rec = _ensure(rd)
            rec["operating_cash_flow"] = _pick(
                row,
                "NETCASH_OPERATE",
                "经营活动产生的现金流量净额",
            )

    # 派生比率：资产负债率、商誉/净资产、毛利率
    rows_out = sorted(merged.values(), key=lambda x: x["report_date"], reverse=True)[: max(1, max_periods)]
    for rec in rows_out:
        ta = rec["total_assets"]
        tl = rec["total_liabilities"]
        na = rec["net_assets"]
        gw = rec["goodwill"]
        if ta is not None and ta > 0 and tl is not None:
            rec["debt_to_asset_ratio"] = round(tl / ta * 100.0, 4)
        if na is not None and na > 0 and gw is not None:
            rec["goodwill_to_net_assets_ratio"] = round(gw / na * 100.0, 4)
        rev = rec["revenue"]
        cost = rec["operating_cost"]
        if rev is not None and rev > 0 and cost is not None and cost >= 0:
            rec["gross_margin_pct"] = round((rev - cost) / rev * 100.0, 4)
    return rows_out


_EM_F10_DATA_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
_EM_F10_REPORTS = {
    "balance": "RPT_F10_FINANCE_GBALANCE",
    "profit": "RPT_F10_FINANCE_GINCOME",
    "cashflow": "RPT_F10_FINANCE_GCASHFLOW",
}


def _fetch_em_f10_sheet(code: str, report_name: str, *, page_size: int = 16, timeout_sec: float = 15.0) -> Optional[pd.DataFrame]:
    """直查东财 F10 财报单页接口（只取最近 page_size 期，速度快 50 倍且原生携带 OPINION_TYPE）。"""
    c = str(code).strip().zfill(6)
    params = {
        "reportName": report_name,
        "columns": "ALL",
        "filter": f'(SECURITY_CODE="{c}")',
        "pageNumber": 1,
        "pageSize": max(4, int(page_size)),
        "sortColumns": "REPORT_DATE",
        "sortTypes": -1,
    }
    resp = requests.get(_EM_F10_DATA_URL, params=params, timeout=timeout_sec)
    resp.raise_for_status()
    payload = resp.json()
    rows = (payload.get("result") or {}).get("data") or []
    if not rows:
        return None
    return pd.DataFrame(rows)


def collect_for_code(
    code: str,
    *,
    timeout_sec: float = 20.0,
    max_periods: int = 16,
) -> List[Dict[str, Any]]:
    """抓取单只 A 股三表风险快照（优先东财 F10 单页快速接口，失败自动回退 AkShare）。"""
    symbol = _code_to_em_symbol(code)
    bal_df = profit_df = cf_df = None
    for kind, fallback_fn in (
        ("balance", ak.stock_balance_sheet_by_report_em),
        ("profit", ak.stock_profit_sheet_by_report_em),
        ("cashflow", ak.stock_cash_flow_sheet_by_report_em),
    ):
        df = None
        try:
            df = _fetch_em_f10_sheet(
                code,
                _EM_F10_REPORTS[kind],
                page_size=max_periods,
                timeout_sec=min(15.0, timeout_sec),
            )
        except Exception as e:
            logger.debug("[%s] F10 %s 快速接口失败，回退 AkShare: %s", code, kind, e)
        if df is None or df.empty:
            try:
                df = _call_with_timeout(fallback_fn, max(60.0, timeout_sec), symbol=symbol)
            except Exception as e:
                logger.warning("[%s] %s 采集失败: %s", code, kind, e)
        if kind == "balance":
            bal_df = df
        elif kind == "profit":
            profit_df = df
        else:
            cf_df = df
    return parse_stock_risk_rows(
        code,
        balance_df=bal_df,
        profit_df=profit_df,
        cashflow_df=cf_df,
        max_periods=max_periods,
    )


def save_risk_snapshots(rows: Sequence[Dict[str, Any]]) -> int:
    if not rows:
        return 0
    db = SessionLocal()
    try:
        for rec in rows:
            db.execute(UPSERT_SQL, rec)
        db.commit()
        return len(rows)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def sync_pledge_ratio_history(
    *,
    trade_date: Optional[str] = None,
    limit: Optional[int] = None,
    timeout_sec: float = 120.0,
) -> Dict[str, Any]:
    """同步最新中登股权质押比例到独立历史表 stock_pledge_ratio_history。

    先查 ak.stock_gpzy_profile_em() 获取最新统计交易日，避免落入接口默认旧日期 20240906。
    """
    db_init = SessionLocal()
    try:
        ensure_risk_snapshot_table(db_init)
    finally:
        db_init.close()

    eff_date = _norm_report_date(trade_date) if trade_date else None
    if not eff_date:
        prof = _call_with_timeout(ak.stock_gpzy_profile_em, timeout_sec)
        if not isinstance(prof, pd.DataFrame) or prof.empty:
            raise RuntimeError("ak.stock_gpzy_profile_em() 返回为空，无法确定最新质押统计日")
        date_col = "交易日期" if "交易日期" in prof.columns else prof.columns[0]
        latest_raw = prof[date_col].dropna().iloc[-1]
        eff_date = _norm_report_date(latest_raw)
        if not eff_date:
            raise RuntimeError(f"无法解析最新质押交易日期: {latest_raw}")

    logger.info("开始同步中登股权质押比例: trade_date=%s", eff_date)
    df = _call_with_timeout(ak.stock_gpzy_pledge_ratio_em, timeout_sec, date=eff_date)
    if not isinstance(df, pd.DataFrame) or df.empty:
        return {"trade_date": eff_date, "saved_rows": 0}

    records: List[Dict[str, Any]] = []
    for _, row in df.iterrows():
        raw_code = _safe_str(row.get("股票代码"))
        if not raw_code:
            continue
        code = raw_code.zfill(6)
        if len(code) != 6 or not code.isdigit():
            continue
        ratio = _safe_float(row.get("质押比例"))
        cnt_f = _safe_float(row.get("质押笔数"))
        shares = _safe_float(row.get("质押股数"))
        records.append(
            {
                "code": code,
                "trade_date": eff_date,
                "pledge_ratio": ratio,
                "pledge_count": int(cnt_f) if cnt_f is not None else None,
                "pledge_shares": shares,
            }
        )
        if limit and limit > 0 and len(records) >= int(limit):
            break

    db = SessionLocal()
    try:
        for rec in records:
            db.execute(PLEDGE_UPSERT_SQL, rec)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    logger.info("股权质押历史同步完成: trade_date=%s, saved_rows=%d", eff_date, len(records))
    return {"trade_date": eff_date, "saved_rows": len(records)}


def _default_forecast_report_date() -> str:
    """按当前月份推断最近业绩预告报告期（YYYYMMDD）。"""
    from datetime import datetime

    now = datetime.now()
    y, m = now.year, now.month
    if m <= 4:
        return f"{y - 1}1231"
    if m <= 7:
        return f"{y}0630"
    if m <= 10:
        return f"{y}0930"
    return f"{y}1231"


def sync_earnings_forecast(
    *,
    report_date: Optional[str] = None,
    limit: Optional[int] = None,
    timeout_sec: float = 120.0,
) -> Dict[str, Any]:
    """通过 ak.stock_yjyg_em 批量同步业绩预告历史（保留公告日与修正记录）。"""
    db_init = SessionLocal()
    try:
        ensure_risk_snapshot_table(db_init)
    finally:
        db_init.close()

    eff_rd = _norm_report_date(report_date) if report_date else _default_forecast_report_date()
    logger.info("开始同步业绩预告: report_date=%s", eff_rd)
    df = _call_with_timeout(ak.stock_yjyg_em, timeout_sec, date=eff_rd)
    if not isinstance(df, pd.DataFrame) or df.empty:
        return {"report_date": eff_rd, "saved_rows": 0}

    records: List[Dict[str, Any]] = []
    for _, row in df.iterrows():
        raw_code = _safe_str(row.get("股票代码"))
        if not raw_code:
            continue
        code = raw_code.zfill(6)
        if len(code) != 6 or not code.isdigit():
            continue
        ann_dt = _norm_report_date(row.get("公告日期")) or eff_rd
        ftype = (_safe_str(row.get("预告类型")) or "")[:32]
        indicator = (_safe_str(row.get("预测指标")) or "")[:64]
        chg = _safe_float(row.get("业绩变动幅度"))
        amt = _safe_float(row.get("预测数值"))
        summary = _safe_str(row.get("业绩变动")) or _safe_str(row.get("业绩变动原因"))
        records.append(
            {
                "code": code,
                "report_date": eff_rd,
                "ann_date": ann_dt,
                "forecast_type": ftype,
                "predict_indicator": indicator,
                "change_pct_min": chg,
                "change_pct_max": chg,
                "predict_amount_min": amt,
                "predict_amount_max": amt,
                "summary": summary[:500] if summary else None,
            }
        )
        if limit and limit > 0 and len(records) >= int(limit):
            break

    db = SessionLocal()
    try:
        for rec in records:
            db.execute(FORECAST_UPSERT_SQL, rec)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    logger.info("业绩预告同步完成: report_date=%s, saved_rows=%d", eff_rd, len(records))
    return {"report_date": eff_rd, "saved_rows": len(records)}


def _load_existing_codes(*, only_with_new_cols: bool = False) -> Set[str]:
    db = SessionLocal()
    try:
        if only_with_new_cols:
            sql = (
                "SELECT DISTINCT code FROM stock_financial_risk_snapshot "
                "WHERE interest_bearing_debt IS NOT NULL OR audit_opinion IS NOT NULL"
            )
        else:
            sql = "SELECT DISTINCT code FROM stock_financial_risk_snapshot"
        rows = db.execute(text(sql)).fetchall()
        return {str(r[0]).strip().zfill(6) for r in rows if r[0]}
    except Exception as e:
        logger.warning("查询已存在股票代码失败（跳过过滤）: %s", e)
        return set()
    finally:
        db.close()


def collect_batch(
    codes: Sequence[str],
    *,
    sleep_sec: float = 0.2,
    timeout_sec: float = 20.0,
    max_periods: int = 16,
    workers: int = 1,
    skip_existing: bool = False,
    backfill_new_cols: bool = False,
) -> Dict[str, Any]:
    db_init = SessionLocal()
    try:
        ensure_risk_snapshot_table(db_init)
    finally:
        db_init.close()

    norm_codes = [str(code).strip().zfill(6) for code in codes if str(code).strip()]
    skipped = 0
    if skip_existing or backfill_new_cols:
        existing = _load_existing_codes(only_with_new_cols=backfill_new_cols)
        before = len(norm_codes)
        norm_codes = [c for c in norm_codes if c not in existing]
        skipped = before - len(norm_codes)
        logger.info(
            "断点续跑(backfill_new_cols=%s)：跳过 %d 只，待采集 %d 只",
            backfill_new_cols, skipped, len(norm_codes),
        )

    total = len(norm_codes)
    if total == 0:
        return {"total": 0, "skipped": skipped, "ok_codes": 0, "saved_rows": 0, "failed_codes": []}

    ok_codes = 0
    saved_rows = 0
    done = 0
    failed_codes: List[str] = []
    lock = threading.Lock()
    t0 = time.time()

    def _run_one(c: str) -> None:
        nonlocal ok_codes, saved_rows, done
        try:
            rows = collect_for_code(c, timeout_sec=timeout_sec, max_periods=max_periods)
            n = save_risk_snapshots(rows)
            with lock:
                done += 1
                if n > 0:
                    ok_codes += 1
                    saved_rows += n
                else:
                    failed_codes.append(c)
                if done % 20 == 0 or done == total:
                    elapsed = max(1e-6, time.time() - t0)
                    rate = done / elapsed * 60.0
                    logger.info(
                        "财务排雷快照进度: %d/%d 成功=%d 失败=%d 写入行=%d 速率=%.1f只/分",
                        done, total, ok_codes, len(failed_codes), saved_rows, rate,
                    )
        except Exception as e:
            with lock:
                done += 1
                failed_codes.append(c)
                logger.warning("[%d/%d] %s 入库失败: %s", done, total, c, e)
        if sleep_sec > 0:
            time.sleep(sleep_sec)

    w = max(1, int(workers or 1))
    if w == 1:
        for c in norm_codes:
            _run_one(c)
    else:
        logger.info("启用并发采集: workers=%d, sleep=%.2fs", w, sleep_sec)
        with ThreadPoolExecutor(max_workers=w) as pool:
            futs = [pool.submit(_run_one, c) for c in norm_codes]
            for fut in as_completed(futs):
                try:
                    fut.result()
                except Exception as e:
                    logger.warning("worker 异常: %s", e)

    return {
        "total": total,
        "skipped": skipped,
        "ok_codes": ok_codes,
        "saved_rows": saved_rows,
        "failed_codes": failed_codes,
    }


def _load_all_cn_codes(limit: Optional[int] = None) -> List[str]:
    db = SessionLocal()
    try:
        sql = "SELECT code FROM stock_basic_info WHERE LENGTH(code) = 6 ORDER BY code"
        if limit and limit > 0:
            sql += f" LIMIT {int(limit)}"
        rows = db.execute(text(sql)).fetchall()
        return [str(r[0]).strip() for r in rows if r[0] and str(r[0]).strip().isdigit()]
    finally:
        db.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="采集 A 股财务排雷风险快照与质押历史")
    parser.add_argument("--codes", type=str, default="", help="逗号分隔股票代码，如 000001,600519")
    parser.add_argument("--all", action="store_true", help="采集全市场 A 股")
    parser.add_argument("--limit", type=int, default=0, help="限制采集数量（同时约束质押同步）")
    parser.add_argument("--sleep", type=float, default=0.2, help="每只股票完成后间隔秒数")
    parser.add_argument("--workers", type=int, default=4, help="并发线程数（默认 4）")
    parser.add_argument("--max-periods", type=int, default=16, help="每股保留财报期数（默认 16）")
    parser.add_argument("--skip-existing", action="store_true", help="跳过库内已存在的股票代码")
    parser.add_argument("--backfill-new-cols", action="store_true", help="仅回填缺失有息负债与审计意见的股票")
    parser.add_argument("--sync-pledge", action="store_true", help="同步最新中登股权质押历史表")
    parser.add_argument("--pledge-date", type=str, default="", help="指定质押统计日 YYYYMMDD（留空自动取最新）")
    parser.add_argument("--sync-forecast", action="store_true", help="同步业绩预告历史表（stock_earnings_forecast）")
    parser.add_argument("--forecast-date", type=str, default="", help="指定业绩预告报告期 YYYYMMDD（如 20251231）")
    args = parser.parse_args()

    if args.sync_pledge:
        pres = sync_pledge_ratio_history(
            trade_date=args.pledge_date or None,
            limit=args.limit or None,
        )
        logger.info("质押同步结果: %s", pres)

    if args.sync_forecast:
        fres = sync_earnings_forecast(
            report_date=args.forecast_date or None,
            limit=args.limit or None,
        )
        logger.info("业绩预告同步结果: %s", fres)

    if (args.sync_pledge or args.sync_forecast) and not args.codes and not args.all:
        return

    if args.codes:
        codes = [x.strip() for x in args.codes.split(",") if x.strip()]
    elif args.all:
        codes = _load_all_cn_codes(limit=args.limit or None)
    else:
        parser.error("请指定 --codes、--all 或 --sync-pledge")
        return

    res = collect_batch(
        codes,
        sleep_sec=args.sleep,
        max_periods=args.max_periods,
        workers=args.workers,
        skip_existing=args.skip_existing,
        backfill_new_cols=args.backfill_new_cols,
    )
    logger.info("采集完成: %s", res)


if __name__ == "__main__":
    main()
