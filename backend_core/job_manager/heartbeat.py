"""节点心跳与常驻线程状态上报。"""

from __future__ import annotations

import logging
import os
import socket
import threading
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, Optional, Union

from backend_core.models.scheduled_job import ScheduledJob, SchedulerNode

logger = logging.getLogger(__name__)

HEARTBEAT_INTERVAL = 30
OFFLINE_AFTER_SECONDS = 90
_DISPLAY = {
    "core-scheduler": "采集/策略调度节点 (stock-quote-core)",
    "notify-scheduler": "推送调度节点 (stock-quote-notify)",
    "api-daemon": "API 常驻节点 (stock-quote-api)",
}
_STARTED: Dict[str, datetime] = {}


def _factory(session_factory: Optional[Callable]):
    if session_factory is not None:
        return session_factory
    from backend_core.database.db import SessionLocal

    return SessionLocal


def beat(
    node_code: str,
    session_factory: Optional[Callable] = None,
    meta: Optional[Dict[str, Any]] = None,
    status: str = "online",
) -> None:
    """上报一次心跳（upsert）。失败仅记录日志，不影响业务。"""
    now = datetime.now()
    started = _STARTED.setdefault(f"{node_code}:{os.getpid()}", now)
    db = _factory(session_factory)()
    try:
        node = db.get(SchedulerNode, node_code)
        if node is None:
            node = SchedulerNode(node_code=node_code)
            db.add(node)
        node.display_name = _DISPLAY.get(node_code, node_code)
        node.host = socket.gethostname()
        node.pid = os.getpid()
        node.status = status
        node.started_at = started
        node.last_heartbeat_at = now
        node.meta = dict(meta or {})
        db.commit()
    except Exception as e:
        db.rollback()
        logger.warning("节点心跳上报失败 %s: %s", node_code, e)
    finally:
        db.close()


def start_heartbeat_thread(
    node_code: str,
    session_factory: Optional[Callable] = None,
    meta_fn: Optional[Callable[[], Dict[str, Any]]] = None,
    interval: int = HEARTBEAT_INTERVAL,
) -> threading.Event:
    """启动心跳守护线程，返回 stop 事件。"""
    stop = threading.Event()

    def _loop() -> None:
        while not stop.is_set():
            try:
                beat(node_code, session_factory, meta_fn() if meta_fn else None)
            except Exception as e:  # meta_fn 异常也不能让线程退出
                logger.warning("心跳线程异常: %s", e)
            stop.wait(interval)

    threading.Thread(target=_loop, daemon=True, name=f"job-heartbeat-{node_code}").start()
    return stop


def report_daemon_status(
    job_keys: Union[str, Iterable[str]],
    status: str,
    summary: str = "",
    session_factory: Optional[Callable] = None,
) -> None:
    """常驻线程每轮循环结束后调用，更新对应 daemon 任务的最近状态。"""
    keys = [job_keys] if isinstance(job_keys, str) else list(job_keys)
    db = _factory(session_factory)()
    try:
        for job in db.query(ScheduledJob).filter(ScheduledJob.job_key.in_(keys)).all():
            job.last_run_at = datetime.now()
            job.last_status = status
            params = dict(job.params or {})
            params["last_summary"] = (summary or "")[:500]
            job.params = params
        db.commit()
    except Exception as e:
        db.rollback()
        logger.warning("常驻任务状态上报失败 %s: %s", keys, e)
    finally:
        db.close()
