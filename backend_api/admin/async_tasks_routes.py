# -*- coding: utf-8 -*-
"""管理端 PostgreSQL 异步任务队列查询与管理 API（/api/admin/async-tasks）。"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_core.services.pg_async_queue import (
    VALID_STATUSES,
    cancel_queued_task,
    get_task_status,
    list_tasks,
)

router = APIRouter(
    prefix="/api/admin/async-tasks",
    tags=["异步任务队列管理"],
    dependencies=[Depends(get_current_admin)],
)


@router.get("")
def admin_list_async_tasks(
    status: Optional[str] = Query(None, description="按状态筛选: queued/running/succeeded/failed/cancelled"),
    task_type: Optional[str] = Query(None, description="按任务类型筛选"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    if status and status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail=f"无效状态: {status}")
    items = list_tasks(db, status=status, task_type=task_type, limit=limit)
    return {"success": True, "total": len(items), "data": items}


@router.get("/{task_id}")
def admin_get_async_task(
    task_id: str,
    db: Session = Depends(get_db),
):
    item = get_task_status(db, task_id)
    if item is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"success": True, "data": item}


@router.post("/{task_id}/cancel")
def admin_cancel_async_task(
    task_id: str,
    db: Session = Depends(get_db),
):
    ok = cancel_queued_task(db, task_id)
    if not ok:
        raise HTTPException(status_code=409, detail="仅支持取消处于 queued 状态的任务")
    return {"success": True, "message": "任务已取消", "task_id": task_id}
