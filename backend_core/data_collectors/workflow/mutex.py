"""采集任务 / 流程运行互斥：单任务槽 + 多流程并行，支持 PostgreSQL 跨 Worker 分布式 advisory lock。"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_active: Dict[str, str] = {}  # execution_id -> kind (task | workflow)

# 跨 Worker 分布式互斥锁连接池（key: execution_id -> raw sqlalchemy Connection，持会话级 advisory lock）
_pg_lock_conns: Dict[str, Any] = {}
# 固定 64-bit PostgreSQL advisory lock 键（用于全局单采集任务跨 Worker 互斥）
PG_COLLECTION_TASK_LOCK_KEY = 8421001


def _is_pg_distributed_lock_enabled() -> bool:
    raw = os.getenv("COLLECTION_DISTRIBUTED_LOCK", "true").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _try_acquire_pg_advisory_lock(execution_id: str) -> Tuple[bool, Optional[str]]:
    """尝试在独立 PG 连接上获取会话级 pg_try_advisory_lock；返回 (acquired, error_or_none)。"""
    if not _is_pg_distributed_lock_enabled():
        return True, None
    try:
        from backend_api.database import engine

        if not str(engine.url).startswith("postgresql"):
            return True, None
        conn = engine.connect()
        try:
            acquired = bool(
                conn.execute(
                    text("SELECT pg_try_advisory_lock(:k)"),
                    {"k": PG_COLLECTION_TASK_LOCK_KEY},
                ).scalar()
            )
            if acquired:
                _pg_lock_conns[execution_id] = conn
                return True, None
            conn.close()
            return False, None
        except Exception:
            conn.close()
            raise
    except Exception as e:
        # 降级容错：DB 不可用时回退进程内锁，不阻塞单机测试或降级运行
        logger.warning("获取 PG 分布式采集锁异常，回退进程内互斥锁: %s", e)
        return True, str(e)


def _release_pg_advisory_lock(execution_id: str) -> None:
    """释放 execution_id 持有的 PG advisory lock 并关闭对应连接。"""
    conn = _pg_lock_conns.pop(execution_id, None)
    if conn is None:
        return
    try:
        conn.execute(
            text("SELECT pg_advisory_unlock(:k)"),
            {"k": PG_COLLECTION_TASK_LOCK_KEY},
        )
    except Exception as e:
        logger.debug("释放 PG advisory lock 失败（连接关闭后 PG 会自动释放）: %s", e)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def try_acquire(kind: str, execution_id: str) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    尝试占用执行槽。
    - task：全局仅允许一个（含跨 Worker 的 PG advisory lock），且不能与任何 workflow 并发。
    - workflow：允许多个并行，但不能与 task 并发。
    返回 (ok, existing_kind, existing_id)。
    """
    with _lock:
        if kind == "task":
            if _active:
                eid, existing_kind = next(iter(_active.items()))
                return False, existing_kind, eid
            pg_ok, _ = _try_acquire_pg_advisory_lock(execution_id)
            if not pg_ok:
                return False, "task", "other_worker_active"
            _active[execution_id] = kind
            return True, None, None

        if kind == "workflow":
            for eid, existing_kind in _active.items():
                if existing_kind == "task":
                    return False, existing_kind, eid
            _active[execution_id] = kind
            return True, None, None

        raise ValueError(f"unknown kind: {kind}")


def release(execution_id: str) -> None:
    """释放指定 execution_id 占用的槽位（含跨 Worker PG advisory lock）。"""
    with _lock:
        _active.pop(execution_id, None)
        _release_pg_advisory_lock(execution_id)


def get_active() -> Tuple[Optional[str], Optional[str]]:
    """返回任意一个活跃执行（兼容旧接口）。"""
    with _lock:
        if not _active:
            return None, None
        eid, kind = next(iter(_active.items()))
        return kind, eid


def list_active() -> List[Dict[str, str]]:
    """返回所有活跃执行列表。"""
    with _lock:
        return [{"kind": k, "id": eid} for eid, k in _active.items()]


def is_busy() -> bool:
    with _lock:
        return bool(_active)


def workflow_count() -> int:
    with _lock:
        return sum(1 for k in _active.values() if k == "workflow")
