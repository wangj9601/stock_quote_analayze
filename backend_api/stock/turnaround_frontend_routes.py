# -*- coding: utf-8 -*-
"""困境反转（Turnaround）独立策略前台 API。

路由前缀：`/api/stock/turnaround`
完全独立于其他策略 API，不共享状态或配置表。
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend_api.database import get_db
from backend_core.strategies.turnaround.config import (
    SIGNAL_STAGE_LABELS_ZH,
    STRATEGY_CODE,
)
from backend_core.strategies.turnaround.scheduled_precompute import (
    run_turnaround_precompute,
)
from backend_core.strategies.turnaround.screener import TurnaroundScreener
from backend_core.strategies.turnaround.signal_storage import (
    get_risk_snapshot_coverage,
    latest_precompute_run,
    list_available_trade_dates,
    query_turnaround_traces,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/stock/turnaround", tags=["Turnaround Strategy Frontend"])

_PRECOMPUTE_LOCK = threading.Lock()
_PRECOMPUTE_RUNNING = False


def _parse_csv(raw: Optional[str]) -> Optional[List[str]]:
    if not raw:
        return None
    items = [x.strip() for x in str(raw).replace("，", ",").split(",") if x.strip()]
    return items or None


class PrecomputeRequest(BaseModel):
    asof_date: Optional[str] = None
    boards: List[str] = ["MAIN"]
    min_score: float = 40.0
    max_results: int = 500


@router.get("/status")
def get_turnaround_status(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """返回预计算任务状态、可用日期与财务扩展字段覆盖率。"""
    return {
        "success": True,
        "strategy_code": STRATEGY_CODE,
        "running": _PRECOMPUTE_RUNNING,
        "latest_run": latest_precompute_run(db),
        "available_dates": list_available_trade_dates(db, limit=20),
        "risk_snapshot_coverage": get_risk_snapshot_coverage(db),
        "stage_labels": SIGNAL_STAGE_LABELS_ZH,
    }


@router.get("/dates")
def get_turnaround_dates(
    limit: int = Query(30, ge=1, le=120),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    dates = list_available_trade_dates(db, limit=limit)
    return {"success": True, "dates": dates}


@router.get("/screen")
def screen_turnaround_strategy(
    trade_date: Optional[str] = Query(None, description="基准日 YYYY-MM-DD，留空取最新"),
    stage: Optional[str] = Query(None, description="信号阶段过滤"),
    min_score: float = Query(45.0, ge=0.0, le=100.0),
    cn_board_segments: Optional[str] = Query("MAIN", description="逗号分隔：MAIN,SZ_SME,CYB,KCB,BJ 或 ALL"),
    stock_codes: Optional[str] = Query(None, description="逗号分隔股票代码"),
    trace_only: bool = Query(True, description="优先仅读预计算缓存表"),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    boards = _parse_csv(cn_board_segments) or ["MAIN"]
    codes = _parse_csv(stock_codes)

    if trace_only:
        cached = query_turnaround_traces(
            db,
            trade_date=trade_date,
            stage=stage,
            min_score=min_score,
            board_segments=boards,
            stock_codes=codes,
            limit=limit,
        )
        return {
            "success": True,
            "source": "cache",
            "strategy_code": STRATEGY_CODE,
            "asof_date": cached["trade_date"],
            "total": cached["total"],
            "results": cached["results"],
            "latest_run": latest_precompute_run(db),
            "risk_snapshot_coverage": get_risk_snapshot_coverage(db),
        }

    # 现算模式（建议仅用于单股或少量子集，或用户明确取消“优先读预计算”）
    cfg = {
        "cn_board_segments": boards,
        "min_total_score": min_score,
        "max_results": limit,
    }
    if stage:
        cfg["min_stage"] = stage.strip().upper()
    report = TurnaroundScreener(config=cfg).screen_db(
        db,
        asof_date=trade_date,
        stock_codes=codes,
    )
    items = report.get("results") or []
    if stage:
        st_u = stage.strip().upper()
        items = [x for x in items if str(x.get("stage") or "").upper() == st_u]
    return {
        "success": True,
        "source": "live",
        "strategy_code": STRATEGY_CODE,
        "asof_date": report.get("asof_date"),
        "total": len(items),
        "funnel_stats": report.get("funnel_stats"),
        "results": items,
        "risk_snapshot_coverage": get_risk_snapshot_coverage(db),
    }


@router.post("/precompute")
def trigger_turnaround_precompute(req: PrecomputeRequest) -> Dict[str, Any]:
    """后台线程触发一次困境反转预计算落表（防重入）。"""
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
                boards=req.boards or ["MAIN"],
                min_score=req.min_score,
                max_results=req.max_results,
            )
        finally:
            with _PRECOMPUTE_LOCK:
                _PRECOMPUTE_RUNNING = False

    t = threading.Thread(target=_worker, name="turnaround-precompute", daemon=True)
    t.start()
    return {
        "success": True,
        "running": True,
        "message": f"已启动困境反转预计算任务（板型：{','.join(req.boards or ['MAIN'])}）",
    }
