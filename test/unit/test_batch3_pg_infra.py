# -*- coding: utf-8 -*-
"""
Batch 3 PostgreSQL 原生多 Worker 底座与 RBAC 强校验自动化测试：
1. 跨 Worker JWT 吊销表（模拟清空本进程缓存后，另一 Worker 经 PG 表仍准确拦截已吊销 jti）；
2. PG 分布式采集互斥锁（pg_try_advisory_lock 跨连接真实互斥与释放）；
3. PG 原生异步任务队列（enqueue → FOR UPDATE SKIP LOCKED 抢占 → 进度更新 → 完成/重试/取消）；
4. /api/admin/async-tasks 管理接口鉴权与 /api/screening/* 的 channel.screening 后端强校验。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend_api.auth import _revoked_jtis, _revoked_lock, is_jti_revoked, revoke_token_jti
from backend_api.database import SessionLocal, engine
from backend_api.main import app
from backend_core.data_collectors.workflow import mutex as wf_mutex
from backend_core.services.pg_async_queue import (
    PgAsyncTaskWorker,
    cancel_queued_task,
    enqueue_task,
    get_task_status,
)


def test_pg_cross_worker_jwt_revocation():
    """在 Worker A 吊销 jti 后，清空进程内缓存模拟 Worker B，仍必须判定已吊销。"""
    jti = f"test-jti-{uuid.uuid4().hex}"
    exp = datetime.utcnow() + timedelta(minutes=30)
    db = SessionLocal()
    try:
        revoke_token_jti(jti, expires_at=exp, db=db)
        assert is_jti_revoked(jti, db=db) is True

        # 清空进程内缓存，模拟另一个独立 Worker 进程
        with _revoked_lock:
            _revoked_jtis.discard(jti)

        assert is_jti_revoked(jti, db=db) is True
    finally:
        with _revoked_lock:
            _revoked_jtis.discard(jti)
        db.execute(text("DELETE FROM auth_revoked_tokens WHERE jti = :jti"), {"jti": jti})
        db.commit()
        db.close()


def test_pg_distributed_collection_advisory_lock():
    """采集互斥锁获取后，另一条独立 PG 连接尝试获取同一 advisory lock 必须失败；释放后必须成功。"""
    eid = f"test_collect_{uuid.uuid4().hex[:8]}"
    ok, _, _ = wf_mutex.try_acquire("task", eid)
    assert ok is True
    try:
        with engine.connect() as other_conn:
            locked_by_other = bool(
                other_conn.execute(
                    text("SELECT pg_try_advisory_lock(:k)"),
                    {"k": wf_mutex.PG_COLLECTION_TASK_LOCK_KEY},
                ).scalar()
            )
            assert locked_by_other is False, "另一条独立连接不应在锁被持有时拿到 pg_try_advisory_lock"
    finally:
        wf_mutex.release(eid)

    with engine.connect() as other_conn:
        locked_after_release = bool(
            other_conn.execute(
                text("SELECT pg_try_advisory_lock(:k)"),
                {"k": wf_mutex.PG_COLLECTION_TASK_LOCK_KEY},
            ).scalar()
        )
        assert locked_after_release is True
        other_conn.execute(
            text("SELECT pg_advisory_unlock(:k)"),
            {"k": wf_mutex.PG_COLLECTION_TASK_LOCK_KEY},
        )


def test_pg_async_task_queue_lifecycle_and_retry():
    """验证入队、SKIP LOCKED 抢占、进度更新、成功完成、失败重试与取消全生命周期。"""
    prefix = f"ut_batch3_{uuid.uuid4().hex[:8]}"
    created_ids = []
    db = SessionLocal()
    try:
        # 1. 成功路径
        tid_ok = enqueue_task(
            db,
            task_type=f"{prefix}_ok",
            payload={"x": 21},
            created_by="pytest",
            priority=10,
        )
        created_ids.append(tid_ok)

        worker = PgAsyncTaskWorker(session_factory=SessionLocal, worker_id="pytest-worker")

        def _handle_ok(payload, progress_cb):
            progress_cb(50, "halfway")
            return {"double": payload["x"] * 2}

        worker.register(f"{prefix}_ok", _handle_ok)
        ran_id = worker.run_once()
        assert ran_id == tid_ok

        st = get_task_status(db, tid_ok)
        assert st is not None
        assert st["status"] == "succeeded"
        assert st["progress"] == 100
        assert st["result"] == {"double": 42}

        # 2. 失败重试路径（max_retries=1）
        tid_fail = enqueue_task(
            db,
            task_type=f"{prefix}_fail",
            payload={},
            created_by="pytest",
            priority=10,
            max_retries=1,
        )
        created_ids.append(tid_fail)

        def _handle_fail(_payload, _progress_cb):
            raise RuntimeError("boom-retry")

        worker.register(f"{prefix}_fail", _handle_fail)
        assert worker.run_once() == tid_fail
        st1 = get_task_status(db, tid_fail)
        assert st1["status"] == "queued"
        assert st1["retry_count"] == 1

        assert worker.run_once() == tid_fail
        st2 = get_task_status(db, tid_fail)
        assert st2["status"] == "failed"
        assert "boom-retry" in (st2["error_message"] or "")

        # 3. 取消路径
        tid_cancel = enqueue_task(db, task_type=f"{prefix}_cancel", payload={})
        created_ids.append(tid_cancel)
        assert cancel_queued_task(db, tid_cancel) is True
        st_c = get_task_status(db, tid_cancel)
        assert st_c["status"] == "cancelled"
    finally:
        for tid in created_ids:
            db.execute(text("DELETE FROM async_task_queue WHERE task_id = :tid"), {"tid": tid})
        db.commit()
        db.close()


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/admin/async-tasks"),
        ("GET", "/api/screening/gms-strategy"),
        ("GET", "/api/screening/urt-strategy"),
        ("POST", "/api/screening/pvfrs-params"),
    ],
)
def test_batch3_protected_routes_reject_unauthenticated(method: str, path: str):
    """新增的管理端任务队列路由与选股频道接口，未登录必须返回 401/403。"""
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.request(method, path)
    assert resp.status_code in (401, 403), (
        f"未登录调用 {method} {path} 预期 401/403，实际 {resp.status_code}: {resp.text[:200]}"
    )
