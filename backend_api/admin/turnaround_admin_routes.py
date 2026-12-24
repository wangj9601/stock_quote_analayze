# -*- coding: utf-8 -*-
"""困境反转策略（Turnaround）管理端 API：垃圾股排雷明细查询 / 分类统计 / 触发预计算。"""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_api.models import Admin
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
