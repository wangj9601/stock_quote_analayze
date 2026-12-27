# -*- coding: utf-8 -*-
"""困境反转策略（Turnaround）管理端 API：垃圾股排雷明细查询 / 分类统计 / 触发预计算。"""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_api.models import Admin
from backend_core.analysis.fundamental_flags import cn_board_segment_of
from backend_core.strategies.turnaround.scheduled_precompute import (
    run_turnaround_precompute,
)
from backend_core.strategies.turnaround.signal_storage import (
    get_risk_snapshot_coverage,
    get_veto_summary,
    latest_precompute_run,
    query_turnaround_vetoes,
)

router = APIRouter(prefix="/api/admin/turnaround", tags=["admin-turnaround"])

_PRECOMPUTE_LOCK = threading.Lock()
_PRECOMPUTE_RUNNING = False


def _require_admin(admin: Admin = Depends(get_current_admin)) -> Admin:
    return admin


def _parse_csv(raw: Optional[str]) -> Optional[List[str]]:
    if not raw:
        return None
    items = [x.strip() for x in str(raw).replace("，", ",").split(",") if x.strip()]
    return items or None


class AdminPrecomputeReq(BaseModel):
    asof_date: Optional[str] = None
    boards: List[str] = ["MAIN", "SZ_SME", "CYB", "KCB"]
    min_score: float = 40.0
    max_results: int = 1000


@router.get("/status")
def get_admin_turnaround_status(
    db: Session = Depends(get_db),
    _: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    return {
        "success": True,
        "running": _PRECOMPUTE_RUNNING,
        "latest_run": latest_precompute_run(db),
        "risk_snapshot_coverage": get_risk_snapshot_coverage(db),
        "veto_summary": get_veto_summary(db),
    }


@router.get("/veto-summary")
def get_admin_veto_summary(
    trade_date: Optional[str] = Query(None, description="基准日 YYYY-MM-DD，留空取最新"),
    db: Session = Depends(get_db),
    _: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    return {
        "success": True,
        **get_veto_summary(db, trade_date=trade_date),
    }


@router.get("/veto-stocks")
def list_admin_veto_stocks(
    trade_date: Optional[str] = Query(None, description="基准日 YYYY-MM-DD，留空取最新"),
    keyword: Optional[str] = Query(None, description="代码 / 名称 / 行业 / 原因关键词"),
    category: Optional[str] = Query(None, description="否决分类标签"),
    board_segments: Optional[str] = Query(None, description="逗号分隔：MAIN,SZ_SME,CYB,KCB,BJ"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    data = query_turnaround_vetoes(
        db,
        trade_date=trade_date,
        keyword=keyword,
        category=category,
        board_segments=_parse_csv(board_segments),
        page=page,
        page_size=page_size,
    )
    return {"success": True, **data}


@router.post("/precompute")
def trigger_admin_precompute(
    req: AdminPrecomputeReq,
    _: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    global _PRECOMPUTE_RUNNING
    with _PRECOMPUTE_LOCK:
        if _PRECOMPUTE_RUNNING:
            return {"success": False, "running": True, "message": "已有预计算任务正在执行中，请稍候"}
        _PRECOMPUTE_RUNNING = True

    def _worker() -> None:
        global _PRECOMPUTE_RUNNING
        try:
            run_turnaround_precompute(
                asof_date=req.asof_date,
                boards=req.boards or ["MAIN", "SZ_SME", "CYB", "KCB"],
                min_score=req.min_score,
                max_results=req.max_results,
            )
        finally:
            with _PRECOMPUTE_LOCK:
                _PRECOMPUTE_RUNNING = False

    t = threading.Thread(target=_worker, name="turnaround-admin-precompute", daemon=True)
    t.start()
    return {
        "success": True,
        "running": True,
        "message": "已启动困境反转预计算与垃圾股排雷刷新任务（预计约 40~60 秒）",
    }


# ---------------------------------------------------------------------------
# 全市场财务排雷快照直查（非标审计 / 有息负债 / 现金短债比 / 质押率实时查询）
# ---------------------------------------------------------------------------

_RISK_SNAPSHOT_BASE_CTE = """
WITH latest_snap AS (
    SELECT DISTINCT ON (code)
           code, report_date AS latest_report_date,
           revenue, deducted_net_profit, total_assets, net_assets,
           debt_to_asset_ratio, monetary_funds, short_term_debt,
           non_current_liab_due_1y, short_bond_payable, interest_bearing_debt,
           other_receivables, goodwill_to_net_assets_ratio, pledge_ratio AS snap_pledge_ratio
    FROM stock_financial_risk_snapshot
    ORDER BY code, report_date DESC
),
latest_annual AS (
    SELECT DISTINCT ON (code)
           code, report_date AS annual_report_date,
           audit_opinion, is_non_standard_audit, audit_ann_date,
           revenue AS annual_revenue, deducted_net_profit AS annual_deducted_profit
    FROM stock_financial_risk_snapshot
    WHERE SUBSTRING(report_date, 5, 4) = '1231'
    ORDER BY code, report_date DESC
),
latest_pledge AS (
    SELECT DISTINCT ON (code)
           code, trade_date AS pledge_trade_date, pledge_ratio AS hist_pledge_ratio
    FROM stock_pledge_ratio_history
    ORDER BY code, trade_date DESC
),
merged AS (
    SELECT
        s.code,
        COALESCE(b.name, '') AS name,
        COALESCE(b.industry, '') AS industry,
        a.annual_report_date,
        a.audit_opinion,
        a.is_non_standard_audit,
        a.audit_ann_date,
        s.latest_report_date,
        COALESCE(a.annual_revenue, s.revenue) AS revenue,
        COALESCE(a.annual_deducted_profit, s.deducted_net_profit) AS deducted_net_profit,
        s.net_assets,
        s.debt_to_asset_ratio,
        CASE WHEN s.total_assets > 0 AND s.interest_bearing_debt IS NOT NULL
             THEN ROUND((s.interest_bearing_debt / s.total_assets * 100.0)::numeric, 2)::double precision
             ELSE NULL END AS ib_debt_ratio,
        CASE WHEN (COALESCE(s.short_term_debt, 0) + COALESCE(s.non_current_liab_due_1y, 0) + COALESCE(s.short_bond_payable, 0)) > 0
                  AND s.monetary_funds IS NOT NULL
             THEN ROUND((s.monetary_funds / (COALESCE(s.short_term_debt, 0) + COALESCE(s.non_current_liab_due_1y, 0) + COALESCE(s.short_bond_payable, 0)))::numeric, 2)::double precision
             ELSE NULL END AS cash_to_short_debt,
        s.goodwill_to_net_assets_ratio,
        CASE WHEN s.total_assets > 0 AND s.other_receivables IS NOT NULL
             THEN ROUND((s.other_receivables / s.total_assets * 100.0)::numeric, 2)::double precision
             ELSE NULL END AS other_rece_ratio,
        COALESCE(p.hist_pledge_ratio, s.snap_pledge_ratio) AS pledge_ratio,
        p.pledge_trade_date
    FROM latest_snap s
    LEFT JOIN latest_annual a ON a.code = s.code
    LEFT JOIN stock_basic_info b ON b.code = s.code
    LEFT JOIN latest_pledge p ON p.code = s.code
)
"""


@router.get("/risk-snapshot-summary")
def get_admin_risk_snapshot_summary(
    db: Session = Depends(get_db),
    _: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    """全市场财务排雷快照实时汇总（非标审计 / 质押 / 偿债 / 商誉 / 疑似资金占用）。"""
    try:
        agg = db.execute(
            text(
                _RISK_SNAPSHOT_BASE_CTE
                + """
                SELECT
                    COUNT(*) AS total_stocks,
                    COUNT(*) FILTER (WHERE is_non_standard_audit IS TRUE) AS non_standard_audit_count,
                    COUNT(*) FILTER (WHERE pledge_ratio >= 30.0) AS high_pledge_count,
                    COUNT(*) FILTER (WHERE other_rece_ratio > 10.0) AS high_other_rece_count,
                    COUNT(*) FILTER (WHERE cash_to_short_debt < 0.5 AND ib_debt_ratio > 40.0) AS severe_cash_debt_count,
                    COUNT(*) FILTER (WHERE goodwill_to_net_assets_ratio > 30.0) AS high_goodwill_count,
                    COUNT(*) FILTER (WHERE net_assets < 0) AS neg_net_assets_count,
                    MAX(annual_report_date) AS latest_annual_report_date,
                    MAX(pledge_trade_date) AS pledge_latest_date
                FROM merged
                """
            )
        ).mappings().first()

        op_rows = db.execute(
            text(
                _RISK_SNAPSHOT_BASE_CTE
                + """
                SELECT COALESCE(audit_opinion, '未知') AS opinion, COUNT(*) AS cnt
                FROM merged
                WHERE is_non_standard_audit IS TRUE
                GROUP BY COALESCE(audit_opinion, '未知')
                ORDER BY cnt DESC
                """
            )
        ).mappings().all()

        return {
            "success": True,
            "total_stocks": int((agg or {}).get("total_stocks") or 0),
            "non_standard_audit_count": int((agg or {}).get("non_standard_audit_count") or 0),
            "high_pledge_count": int((agg or {}).get("high_pledge_count") or 0),
            "high_other_rece_count": int((agg or {}).get("high_other_rece_count") or 0),
            "severe_cash_debt_count": int((agg or {}).get("severe_cash_debt_count") or 0),
            "high_goodwill_count": int((agg or {}).get("high_goodwill_count") or 0),
            "neg_net_assets_count": int((agg or {}).get("neg_net_assets_count") or 0),
            "latest_annual_report_date": (agg or {}).get("latest_annual_report_date"),
            "pledge_latest_date": (agg or {}).get("pledge_latest_date"),
            "opinion_breakdown": [
                {"opinion": str(r["opinion"]), "count": int(r["cnt"])} for r in op_rows
            ],
        }
    except Exception as e:
        try:
            db.rollback()
        except Exception:
            pass
        return {
            "success": False,
            "error": str(e),
            "total_stocks": 0,
            "non_standard_audit_count": 0,
            "high_pledge_count": 0,
            "high_other_rece_count": 0,
            "severe_cash_debt_count": 0,
            "high_goodwill_count": 0,
            "neg_net_assets_count": 0,
            "opinion_breakdown": [],
        }


@router.get("/risk-snapshots")
def list_admin_risk_snapshots(
    only_non_standard_audit: bool = Query(False, description="仅看最新年报非标审计"),
    audit_opinion: Optional[str] = Query(None, description="按审计意见筛选"),
    risk_filter: Optional[str] = Query(
        None,
        description="快捷筛选：non_std_audit / high_pledge / high_other_rece / severe_cash_debt / high_goodwill / neg_net_assets",
    ),
    board_segments: Optional[str] = Query(None, description="逗号分隔：MAIN,SZ_SME,CYB,KCB,BJ"),
    keyword: Optional[str] = Query(None, description="代码 / 名称 / 行业 / 审计意见"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    """全市场财务排雷快照直查列表（含非标审计、有息负债、现金短债比、质押率）。"""
    where_clauses: List[str] = ["1=1"]
    params: Dict[str, Any] = {}

    if only_non_standard_audit or risk_filter == "non_std_audit":
        where_clauses.append("is_non_standard_audit IS TRUE")
    if risk_filter == "high_pledge":
        where_clauses.append("pledge_ratio >= 30.0")
    elif risk_filter == "high_other_rece":
        where_clauses.append("other_rece_ratio > 10.0")
    elif risk_filter == "severe_cash_debt":
        where_clauses.append("cash_to_short_debt < 0.5 AND ib_debt_ratio > 40.0")
    elif risk_filter == "high_goodwill":
        where_clauses.append("goodwill_to_net_assets_ratio > 30.0")
    elif risk_filter == "neg_net_assets":
        where_clauses.append("net_assets < 0")

    if audit_opinion and audit_opinion.strip():
        where_clauses.append("audit_opinion ILIKE :audit_op")
        params["audit_op"] = f"%{audit_opinion.strip()}%"

    if keyword and keyword.strip():
        where_clauses.append(
            "(code ILIKE :kw OR name ILIKE :kw OR industry ILIKE :kw OR COALESCE(audit_opinion, '') ILIKE :kw)"
        )
        params["kw"] = f"%{keyword.strip()}%"

    boards = _parse_csv(board_segments)
    if boards:
        b_conds: List[str] = []
        for b in [x.upper() for x in boards]:
            if b == "KCB":
                b_conds.append("(code LIKE '688%' OR code LIKE '689%')")
            elif b == "CYB":
                b_conds.append("(code LIKE '300%' OR code LIKE '301%' OR code LIKE '302%')")
            elif b == "SZ_SME":
                b_conds.append("code LIKE '002%'")
            elif b == "BJ":
                b_conds.append("(code LIKE '8%' OR code LIKE '4%' OR code LIKE '920%')")
            elif b == "MAIN":
                b_conds.append("(code LIKE '60%' OR code LIKE '000%' OR code LIKE '001%' OR code LIKE '003%')")
        if b_conds:
            where_clauses.append(f"({' OR '.join(b_conds)})")

    where_sql = " AND ".join(where_clauses)
    offset = (page - 1) * page_size
    params["limit"] = page_size
    params["offset"] = offset

    total = db.execute(
        text(_RISK_SNAPSHOT_BASE_CTE + f" SELECT COUNT(*) FROM merged WHERE {where_sql}"),
        params,
    ).scalar() or 0

    rows = db.execute(
        text(
            _RISK_SNAPSHOT_BASE_CTE
            + f"""
            SELECT *
            FROM merged
            WHERE {where_sql}
            ORDER BY
                CASE WHEN is_non_standard_audit IS TRUE THEN 0 ELSE 1 END,
                COALESCE(pledge_ratio, -1) DESC,
                COALESCE(ib_debt_ratio, -1) DESC,
                code ASC
            LIMIT :limit OFFSET :offset
            """
        ),
        params,
    ).mappings().all()

    items: List[Dict[str, Any]] = []
    for r in rows:
        code = str(r["code"] or "").strip()
        rev = r.get("revenue")
        ded = r.get("deducted_net_profit")
        na = r.get("net_assets")
        items.append(
            {
                "code": code,
                "name": str(r.get("name") or ""),
                "industry": str(r.get("industry") or ""),
                "board_segment": cn_board_segment_of(code),
                "annual_report_date": r.get("annual_report_date"),
                "audit_opinion": r.get("audit_opinion"),
                "is_non_standard_audit": r.get("is_non_standard_audit"),
                "audit_ann_date": r.get("audit_ann_date"),
                "latest_report_date": r.get("latest_report_date"),
                "revenue_yi": round(float(rev) / 1e8, 2) if rev is not None else None,
                "deducted_net_profit_yi": round(float(ded) / 1e8, 2) if ded is not None else None,
                "net_assets_yi": round(float(na) / 1e8, 2) if na is not None else None,
                "debt_to_asset_ratio": round(float(r["debt_to_asset_ratio"]), 1) if r.get("debt_to_asset_ratio") is not None else None,
                "ib_debt_ratio": r.get("ib_debt_ratio"),
                "cash_to_short_debt": r.get("cash_to_short_debt"),
                "goodwill_to_net_assets_ratio": round(float(r["goodwill_to_net_assets_ratio"]), 1) if r.get("goodwill_to_net_assets_ratio") is not None else None,
                "other_rece_ratio": r.get("other_rece_ratio"),
                "pledge_ratio": round(float(r["pledge_ratio"]), 1) if r.get("pledge_ratio") is not None else None,
                "pledge_trade_date": r.get("pledge_trade_date"),
            }
        )

    return {
        "success": True,
        "total": int(total),
        "page": page,
        "page_size": page_size,
        "items": items,
    }
