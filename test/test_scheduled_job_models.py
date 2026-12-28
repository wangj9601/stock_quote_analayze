"""定时任务管理 ORM 模型测试（SQLite 内存库）。"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from backend_core.models.scheduled_job import (
    NODE_API,
    NODE_CORE,
    NODE_NOTIFY,
    ScheduledJob,
    ScheduledJobRun,
    SchedulerNode,
    create_tables,
)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    create_tables(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def test_node_constants():
    assert NODE_CORE == "core-scheduler"
    assert NODE_NOTIFY == "notify-scheduler"
    assert NODE_API == "api-daemon"


def test_models_create_and_defaults(db):
    job = ScheduledJob(job_key="x", name="x", owner_node=NODE_CORE)
    db.add(job)
    db.commit()
    db.refresh(job)
    assert job.enabled is True
    assert job.max_instances == 1
    assert job.timeout_seconds == 3600
    assert job.alert_enabled is False
    assert job.is_builtin is False
    assert job.execution_mode == "subprocess"

    run = ScheduledJobRun(
        run_id="r1", job_id=job.id, job_key="x", job_name="x",
        owner_node=NODE_CORE, trigger_source="manual",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    assert run.status == "pending"
    assert run.cancel_requested is False
    assert run.alert_sent is False


def test_cascade_delete_runs(db):
    job = ScheduledJob(job_key="y", name="y", owner_node=NODE_CORE)
    db.add(job)
    db.commit()
    db.add(ScheduledJobRun(run_id="r2", job_id=job.id, job_key="y", job_name="y",
                           owner_node=NODE_CORE, trigger_source="cron"))
    db.commit()
    db.delete(job)
    db.commit()
    assert db.query(ScheduledJobRun).count() == 0


def test_scheduler_node_pk(db):
    db.add(SchedulerNode(node_code=NODE_CORE, display_name="core"))
    db.commit()
    assert db.query(SchedulerNode).get(NODE_CORE).display_name == "core"
