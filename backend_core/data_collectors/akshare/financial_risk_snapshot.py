# -*- coding: utf-8 -*-
"""AkShare 财务排雷风险快照采集器 → stock_financial_risk_snapshot。

采集范围（近 3~4 年年报 + 最新季报）：
- 利润表：营业总收入、营业收入、利润总额、归母净利润、扣非净利润
- 资产负债表：总资产、总负债、归母净资产、资产负债率、货币资金、短期借款、应收账款、存货、商誉、商誉/净资产
- 现金流量表：经营活动现金流净额

用法示例：
  python -m backend_core.data_collectors.akshare.financial_risk_snapshot --codes 000001,600519
  python -m backend_core.data_collectors.akshare.financial_risk_snapshot --all --limit 100
"""

from __future__ import annotations

import argparse
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

import akshare as ak
import pandas as pd
from sqlalchemy import text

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
    accounts_receivable DOUBLE PRECISION,
    inventory DOUBLE PRECISION,
    goodwill DOUBLE PRECISION,
    goodwill_to_net_assets_ratio DOUBLE PRECISION,
    operating_cash_flow DOUBLE PRECISION,
    pledge_ratio DOUBLE PRECISION,
    audit_opinion TEXT,
    is_non_standard_audit BOOLEAN DEFAULT FALSE,
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, report_date)
);
CREATE INDEX IF NOT EXISTS idx_stock_fin_risk_report_date
    ON stock_financial_risk_snapshot (report_date DESC);
"""


def ensure_risk_snapshot_table(db: Any) -> None:
    """幂等创建 stock_financial_risk_snapshot 表并补齐新增列。"""
    db.execute(text(CREATE_TABLE_SQL))
    db.execute(text("ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS operating_cost DOUBLE PRECISION"))
    db.execute(text("ALTER TABLE stock_financial_risk_snapshot ADD COLUMN IF NOT EXISTS gross_margin_pct DOUBLE PRECISION"))
    db.commit()


UPSERT_SQL = text(
    """
    INSERT INTO stock_financial_risk_snapshot (
        code, report_date, ann_date, report_type, ts_code, source,
        total_revenue, revenue, deducted_revenue, operating_cost, gross_margin_pct,
        total_profit, net_profit, deducted_net_profit,
        total_assets, total_liabilities, net_assets,
        debt_to_asset_ratio, monetary_funds, short_term_debt,
        accounts_receivable, inventory, goodwill, goodwill_to_net_assets_ratio,
        operating_cash_flow, pledge_ratio, audit_opinion, is_non_standard_audit,
        update_time
    ) VALUES (
        :code, :report_date, :ann_date, :report_type, :ts_code, :source,
        :total_revenue, :revenue, :deducted_revenue, :operating_cost, :gross_margin_pct,
        :total_profit, :net_profit, :deducted_net_profit,
        :total_assets, :total_liabilities, :net_assets,
        :debt_to_asset_ratio, :monetary_funds, :short_term_debt,
        :accounts_receivable, :inventory, :goodwill, :goodwill_to_net_assets_ratio,
        :operating_cash_flow, :pledge_ratio, :audit_opinion, :is_non_standard_audit,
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
        accounts_receivable = COALESCE(EXCLUDED.accounts_receivable, stock_financial_risk_snapshot.accounts_receivable),
        inventory = COALESCE(EXCLUDED.inventory, stock_financial_risk_snapshot.inventory),
        goodwill = COALESCE(EXCLUDED.goodwill, stock_financial_risk_snapshot.goodwill),
        goodwill_to_net_assets_ratio = COALESCE(EXCLUDED.goodwill_to_net_assets_ratio, stock_financial_risk_snapshot.goodwill_to_net_assets_ratio),
        operating_cash_flow = COALESCE(EXCLUDED.operating_cash_flow, stock_financial_risk_snapshot.operating_cash_flow),
        pledge_ratio = COALESCE(EXCLUDED.pledge_ratio, stock_financial_risk_snapshot.pledge_ratio),
        audit_opinion = COALESCE(EXCLUDED.audit_opinion, stock_financial_risk_snapshot.audit_opinion),
        is_non_standard_audit = COALESCE(EXCLUDED.is_non_standard_audit, stock_financial_risk_snapshot.is_non_standard_audit),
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


def _call_with_timeout(fn: Callable[..., Any], timeout_sec: float, *args: Any, **kwargs: Any) -> Any:
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(fn, *args, **kwargs).result(timeout=timeout_sec)


def parse_stock_risk_rows(
    code: str,
    *,
    balance_df: Optional[pd.DataFrame] = None,
    profit_df: Optional[pd.DataFrame] = None,
    cashflow_df: Optional[pd.DataFrame] = None,
    max_periods: int = 8,
) -> List[Dict[str, Any]]:
    """合并三表 DataFrame 为 stock_financial_risk_snapshot 行字典列表（纯函数，便于单测）。"""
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
                "accounts_receivable": None,
                "inventory": None,
                "goodwill": None,
                "goodwill_to_net_assets_ratio": None,
                "operating_cash_flow": None,
                "pledge_ratio": None,
                "audit_opinion": None,
                "is_non_standard_audit": False,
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
            rec["short_term_debt"] = _pick(row, "SHORT_LOAN", "短期借款")
            rec["accounts_receivable"] = _pick(row, "ACCOUNTS_RECE", "应收账款")
            rec["inventory"] = _pick(row, "INVENTORY", "存货")
            rec["goodwill"] = _pick(row, "GOODWILL", "商誉")
            if rec["ann_date"] is None:
                rec["ann_date"] = _norm_report_date(row.get("NOTICE_DATE") or row.get("公告日期"))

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
            if rec["ann_date"] is None:
                rec["ann_date"] = _norm_report_date(row.get("NOTICE_DATE") or row.get("公告日期"))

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

    # 派生比率：资产负债率、商誉/净资产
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


def collect_for_code(
    code: str,
    *,
    timeout_sec: float = 20.0,
    max_periods: int = 8,
) -> List[Dict[str, Any]]:
    """通过东方财富 AkShare 接口抓取单只 A 股三表风险快照。"""
    symbol = _code_to_em_symbol(code)
    bal_df = profit_df = cf_df = None
    try:
        bal_df = _call_with_timeout(ak.stock_balance_sheet_by_report_em, timeout_sec, symbol=symbol)
    except Exception as e:
        logger.warning("[%s] 资产负债表采集失败: %s", code, e)
    try:
        profit_df = _call_with_timeout(ak.stock_profit_sheet_by_report_em, timeout_sec, symbol=symbol)
    except Exception as e:
        logger.warning("[%s] 利润表采集失败: %s", code, e)
    try:
        cf_df = _call_with_timeout(ak.stock_cash_flow_sheet_by_report_em, timeout_sec, symbol=symbol)
    except Exception as e:
        logger.warning("[%s] 现金流量表采集失败: %s", code, e)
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


def _load_existing_codes() -> Set[str]:
    db = SessionLocal()
    try:
        rows = db.execute(text("SELECT DISTINCT code FROM stock_financial_risk_snapshot")).fetchall()
        return {str(r[0]).strip().zfill(6) for r in rows if r[0]}
    except Exception as e:
        logger.warning("查询已存在股票代码失败（跳过 --skip-existing）: %s", e)
        return set()
    finally:
        db.close()


def collect_batch(
    codes: Sequence[str],
    *,
    sleep_sec: float = 0.2,
    timeout_sec: float = 20.0,
    max_periods: int = 8,
    workers: int = 1,
    skip_existing: bool = False,
) -> Dict[str, Any]:
    db_init = SessionLocal()
    try:
        ensure_risk_snapshot_table(db_init)
    finally:
        db_init.close()

    norm_codes = [str(code).strip().zfill(6) for code in codes if str(code).strip()]
    skipped = 0
    if skip_existing:
        existing = _load_existing_codes()
        before = len(norm_codes)
        norm_codes = [c for c in norm_codes if c not in existing]
        skipped = before - len(norm_codes)
        logger.info("断点续跑：跳过已入库 %d 只，待采集 %d 只", skipped, len(norm_codes))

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
    parser = argparse.ArgumentParser(description="采集 A 股财务排雷风险快照")
    parser.add_argument("--codes", type=str, default="", help="逗号分隔股票代码，如 000001,600519")
    parser.add_argument("--all", action="store_true", help="采集全市场 A 股")
    parser.add_argument("--limit", type=int, default=0, help="限制采集数量")
    parser.add_argument("--sleep", type=float, default=0.2, help="每只股票完成后间隔秒数")
    parser.add_argument("--workers", type=int, default=4, help="并发线程数（默认 4）")
    parser.add_argument("--skip-existing", action="store_true", help="跳过库内已存在的股票代码（断点续跑）")
    args = parser.parse_args()

    if args.codes:
        codes = [x.strip() for x in args.codes.split(",") if x.strip()]
    elif args.all:
        codes = _load_all_cn_codes(limit=args.limit or None)
    else:
        parser.error("请指定 --codes 或 --all")
        return

    res = collect_batch(
        codes,
        sleep_sec=args.sleep,
        workers=args.workers,
        skip_existing=args.skip_existing,
    )
    logger.info("采集完成: %s", res)


if __name__ == "__main__":
    main()
