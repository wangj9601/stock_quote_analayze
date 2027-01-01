# -*- coding: utf-8 -*-
"""
PostgreSQL 原生轻量异步任务队列（Batch 3 双云通用底座）。

设计目标：
- 零新增中间件（无需 Redis/ARQ），在阿里云 3.5GiB 无 Swap（Ubuntu）与百度云（Windows）100% 原生一致；
- 基于 PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` 实现多消费者原子抢占，无重复执行；
- API 侧调用 `enqueue_task()` 毫秒级返回 `task_id`，前端通过 `/api/admin/async-tasks/{task_id}` 轮询进度；
- 消费者并发度按环境 `.env` 控制（阿里云 S 档锁并发=1，百度云按规格配置）。
"""

from __future__ import annotations

import json
import logging
import os
import socket
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

VALID_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


def _json_dumps(obj: Any) -> Optional[str]:
    if obj is None:
        return None
    return json.dumps(obj, ensure_ascii=False, default=str)


def _json_loads(raw: Optional[str]) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return raw


def _row_to_dict(row) -> Dict[str, Any]:
    m = row._mapping
    return {
        "task_id": m["task_id"],
        "task_type": m["task_type"],
        "status": m["status"],
        "payload": _json_loads(m["payload_json"]),
        "result": _json_loads(m["result_json"]),
        "error_message": m["error_message"],
        "progress": int(m["progress"] or 0),
        "progress_message": m["progress_message"],
        "created_by": m["created_by"],
        "worker_id": m["worker_id"],
        "priority": int(m["priority"] or 100),
        "max_retries": int(m["max_retries"] or 0),
        "retry_count": int(m["retry_count"] or 0),
        "created_at": str(m["created_at"]) if m["created_at"] else None,
        "started_at": str(m["started_at"]) if m["started_at"] else None,
        "finished_at": str(m["finished_at"]) if m["finished_at"] else None,
        "updated_at": str(m["updated_at"]) if m["updated_at"] else None,
    }


def enqueue_task(
    db: Session,
    task_type: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    created_by: Optional[str] = None,
    priority: int = 100,
    max_retries: int = 0,
    task_id: Optional[str] = None,
) -> str:
    """将异步任务入队至 PostgreSQL async_task_queue，立即返回 task_id。"""
    tid = task_id or f"{task_type}_{uuid.uuid4().hex[:16]}"
    db.execute(
        text(
            """
            INSERT INTO async_task_queue (
                task_id, task_type, status, payload_json, progress,
                created_by, priority, max_retries, retry_count,
                created_at, updated_at
            ) VALUES (
                :task_id, :task_type, 'queued', :payload_json, 0,
                :created_by, :priority, :max_retries, 0,
                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
            """
        ),
        {
            "task_id": tid,
            "task_type": str(task_type).strip()[:64],
            "payload_json": _json_dumps(payload or {}),
            "created_by": (created_by or "")[:64] or None,
            "priority": int(priority),
            "max_retries": max(0, int(max_retries)),
        },
    )
    db.commit()
    return tid


def claim_next_task(
    db: Session,
    *,
    task_types: Optional[Sequence[str]] = None,
    worker_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    原子抢占一条优先级最高、最早入队的 queued 任务（PostgreSQL FOR UPDATE SKIP LOCKED）。
    若队列为空返回 None。
    """
    wid = worker_id or f"{socket.gethostname()}:{os.getpid()}"
    if task_types:
        types_list = [str(t).strip() for t in task_types if str(t).strip()]
        row = db.execute(
            text(
                """
                WITH picked AS (
                    SELECT task_id
                    FROM async_task_queue
                    WHERE status = 'queued' AND task_type = ANY(:types)
                    ORDER BY priority ASC, created_at ASC
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                UPDATE async_task_queue q
                SET status = 'running',
                    worker_id = :worker_id,
                    started_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                FROM picked
                WHERE q.task_id = picked.task_id
                RETURNING q.*
                """
            ),
            {"types": types_list, "worker_id": wid[:64]},
        ).first()
    else:
        row = db.execute(
            text(
                """
                WITH picked AS (
                    SELECT task_id
                    FROM async_task_queue
                    WHERE status = 'queued'
                    ORDER BY priority ASC, created_at ASC
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                UPDATE async_task_queue q
                SET status = 'running',
                    worker_id = :worker_id,
                    started_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                FROM picked
                WHERE q.task_id = picked.task_id
                RETURNING q.*
                """
            ),
            {"worker_id": wid[:64]},
        ).first()

    db.commit()
    return _row_to_dict(row) if row is not None else None


def update_task_progress(
    db: Session,
    task_id: str,
    progress: int,
    message: Optional[str] = None,
) -> None:
    """更新运行中任务进度（0–100）。"""
    pct = max(0, min(100, int(progress)))
    db.execute(
        text(
            """
            UPDATE async_task_queue
            SET progress = :pct,
                progress_message = COALESCE(:msg, progress_message),
                updated_at = CURRENT_TIMESTAMP
            WHERE task_id = :tid
            """
        ),
        {"pct": pct, "msg": (message[:255] if message else None), "tid": task_id},
    )
    db.commit()


def complete_task(db: Session, task_id: str, result: Any = None) -> None:
    """标记任务成功完成并写入结果 JSON。"""
    db.execute(
        text(
            """
            UPDATE async_task_queue
            SET status = 'succeeded',
                progress = 100,
                result_json = :res,
                finished_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE task_id = :tid
            """
        ),
        {"res": _json_dumps(result), "tid": task_id},
    )
    db.commit()


def fail_task(db: Session, task_id: str, error_message: str) -> None:
    """标记任务失败；若未超过 max_retries 则自动重新入队（retry_count + 1）。"""
    db.execute(
        text(
            """
            UPDATE async_task_queue
            SET status = CASE
                    WHEN retry_count < max_retries THEN 'queued'
                    ELSE 'failed'
                END,
                retry_count = CASE
                    WHEN retry_count < max_retries THEN retry_count + 1
                    ELSE retry_count
                END,
                error_message = :err,
                finished_at = CASE
                    WHEN retry_count < max_retries THEN NULL
                    ELSE CURRENT_TIMESTAMP
                END,
                updated_at = CURRENT_TIMESTAMP
            WHERE task_id = :tid
            """
        ),
        {"err": str(error_message)[:4000], "tid": task_id},
    )
    db.commit()


def cancel_queued_task(db: Session, task_id: str) -> bool:
    """取消尚未开始执行的 queued 任务；成功取消返回 True。"""
    res = db.execute(
        text(
            """
            UPDATE async_task_queue
            SET status = 'cancelled',
                finished_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE task_id = :tid AND status = 'queued'
            """
        ),
        {"tid": task_id},
    )
    db.commit()
    return (res.rowcount or 0) > 0


def get_task_status(db: Session, task_id: str) -> Optional[Dict[str, Any]]:
    """查询单个任务状态与结果。"""
    row = db.execute(
        text("SELECT * FROM async_task_queue WHERE task_id = :tid LIMIT 1"),
        {"tid": task_id},
    ).first()
    return _row_to_dict(row) if row is not None else None


def list_tasks(
    db: Session,
    *,
    status: Optional[str] = None,
    task_type: Optional[str] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """按状态或类型查询最近任务列表。"""
    clauses = []
    params: Dict[str, Any] = {"lim": max(1, min(200, int(limit)))}
    if status:
        clauses.append("status = :status")
        params["status"] = status
    if task_type:
        clauses.append("task_type = :task_type")
        params["task_type"] = task_type
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = db.execute(
        text(f"SELECT * FROM async_task_queue {where_sql} ORDER BY created_at DESC LIMIT :lim"),
        params,
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


class PgAsyncTaskWorker:
    """轻量单线程/低内存 PG 异步任务消费者（阿里云 S 档默认并发=1）。"""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        handlers: Optional[Dict[str, Callable[[Dict[str, Any], Callable[[int, str], None]], Any]]] = None,
        worker_id: Optional[str] = None,
    ):
        self.session_factory = session_factory
        self.handlers: Dict[str, Callable] = dict(handlers or {})
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"

    def register(self, task_type: str, handler: Callable[[Dict[str, Any], Callable[[int, str], None]], Any]) -> None:
        self.handlers[task_type] = handler

    def run_once(self) -> Optional[str]:
        """抢占并执行一条任务；无任务返回 None，有任务返回 task_id。"""
        task_types = list(self.handlers.keys()) if self.handlers else None
        db = self.session_factory()
        try:
            task = claim_next_task(db, task_types=task_types, worker_id=self.worker_id)
        finally:
            db.close()

        if task is None:
            return None

        tid = task["task_id"]
        ttype = task["task_type"]
        handler = self.handlers.get(ttype)
        if handler is None:
            db_err = self.session_factory()
            try:
                fail_task(db_err, tid, f"未注册任务处理器: {ttype}")
            finally:
                db_err.close()
            return tid

        def _report_progress(pct: int, msg: str = "") -> None:
            db_p = self.session_factory()
            try:
                update_task_progress(db_p, tid, pct, msg)
            finally:
                db_p.close()

        try:
            result = handler(task.get("payload") or {}, _report_progress)
            db_ok = self.session_factory()
            try:
                complete_task(db_ok, tid, result)
            finally:
                db_ok.close()
        except Exception as exc:
            logger.exception("异步任务执行失败 task_id=%s type=%s: %s", tid, ttype, exc)
            db_fail = self.session_factory()
            try:
                fail_task(db_fail, tid, str(exc))
            finally:
                db_fail.close()
        return tid

    def run_forever(self, poll_interval_sec: float = 2.0, stop_event=None) -> None:
        """持续轮询消费队列，直到 stop_event 置位。"""
        while stop_event is None or not stop_event.is_set():
            tid = self.run_once()
            if tid is None:
                time.sleep(poll_interval_sec)
