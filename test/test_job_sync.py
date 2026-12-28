"""热同步、指令轮询、心跳与外部同步测试。"""

from __future__ import annotations

import time
from datetime import datetime

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend_core.job_manager import executor as ex
from backend_core.job_manager import heartbeat
from backend_core.job_manager.sync import JobSyncer, sync_external_push_jobs
from backend_core.models.scheduled_job import (
    ScheduledJob,
    ScheduledJobRun,
    SchedulerNode,
    create_tables,
)


@pytest.fixture()
def env(tmp_path):
    root = tmp_path / "proj"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "ok.py").write_text("print('hi')\n", encoding="utf-8")
    engine = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    create_tables(engine)

    class E:
        pass

    e = E()
    e.root = root
    e.factory = sessionmaker(bind=engine, expire_on_commit=False)
    e.sched = BackgroundScheduler(timezone="Asia/Shanghai")
    e.syncer = JobSyncer(e.sched, "core-scheduler", e.factory, project_root=root, poll_interval=0.1)
    return e


def _job(e, key="j", **kw):
    base = dict(job_key=key, name=key, owner_node="core-scheduler", handler_type="script",
                handler_target="scripts/ok.py", trigger_type="cron",
                cron_expr={"day_of_week": "mon-fri", "hour": 16, "minute": 30}, timeout_seconds=30)
    base.update(kw)
    db = e.factory()
    j = ScheduledJob(**base)
    db.add(j)
    db.commit()
    jid = j.id
    db.close()
    return jid


def _upd(e, jid, **kw):
    db = e.factory()
    j = db.get(ScheduledJob, jid)
    for k, v in kw.items():
        setattr(j, k, v)
    db.commit()
    db.close()


def test_sync_add_update_remove(env):
    jid = _job(env)
    assert env.syncer.sync_jobs() == (1, 0, 0)
    assert env.sched.get_job(f"sjob_{jid}") is not None
    db = env.factory()
    assert db.get(ScheduledJob, jid).next_run_at is not None
    db.close()
    _upd(env, jid, cron_expr={"day_of_week": "mon-fri", "hour": 17, "minute": 0})
    assert env.syncer.sync_jobs() == (0, 1, 0)
    _upd(env, jid, enabled=False)
    assert env.syncer.sync_jobs() == (0, 0, 1)
    assert env.sched.get_job(f"sjob_{jid}") is None
    db = env.factory()
    assert db.get(ScheduledJob, jid).next_run_at is None
    db.close()


def test_sync_removes_deleted_job(env):
    jid = _job(env)
    env.syncer.sync_jobs()
    db = env.factory()
    db.delete(db.get(ScheduledJob, jid))
    db.commit()
    db.close()
    assert env.syncer.sync_jobs() == (0, 0, 1)


def test_sync_unchanged_noop(env):
    _job(env)
    env.syncer.sync_jobs()
    assert env.syncer.sync_jobs() == (0, 0, 0)


def test_sync_ignores_other_node_and_nonscheduled(env):
    _job(env, "other", owner_node="notify-scheduler")
    _job(env, "daemon", job_mode="daemon", handler_type="readonly")
    _job(env, "manual", trigger_type="manual", cron_expr=None)
    assert env.syncer.sync_jobs() == (0, 0, 0)


def test_sync_bad_schedule_does_not_break_others(env):
    _job(env, "bad", cron_expr={"hour": "99"})
    good = _job(env, "good")
    assert env.syncer.sync_jobs()[0] == 1
    assert env.sched.get_job(f"sjob_{good}") is not None


def test_fire_creates_run_and_executes(env):
    jid = _job(env)
    env.syncer._fire(jid)
    env.syncer.wait_idle(20)
    db = env.factory()
    runs = db.query(ScheduledJobRun).filter_by(job_id=jid).all()
    assert len(runs) == 1 and runs[0].status == "completed" and runs[0].trigger_source == "cron"
    db.close()


def test_poll_commands_runs_pending_manual(env):
    jid = _job(env, trigger_type="manual", cron_expr=None)
    db = env.factory()
    ex.create_run(db, db.get(ScheduledJob, jid), "manual")
    other = _job(env, "o", owner_node="notify-scheduler", trigger_type="manual", cron_expr=None)
    ex.create_run(db, db.get(ScheduledJob, other), "manual")
    db.close()
    assert env.syncer.poll_commands() == 1
    assert env.syncer.poll_commands() in (0, 1)  # 已提交的不会重复提交
    env.syncer.wait_idle(20)
    db = env.factory()
    st = {r.job_key: r.status for r in db.query(ScheduledJobRun).all()}
    assert st == {"j": "completed", "o": "pending"}
    db.close()


def test_poll_commands_external_runner(env):
    calls = []
    syncer = JobSyncer(env.sched, "notify-scheduler", env.factory, project_root=env.root,
                       poll_interval=0.1, external_runner=lambda key: (lambda: calls.append(key) or "ok")
                       if key.startswith("push_") else None)
    jid = _job(env, "push_config_refresh", owner_node="notify-scheduler", job_mode="external_sync",
               handler_type="readonly", trigger_type="manual", cron_expr=None)
    db = env.factory()
    ex.create_run(db, db.get(ScheduledJob, jid), "manual")
    db.close()
    assert syncer.poll_commands() == 1
    syncer.wait_idle(10)
    db = env.factory()
    r = db.query(ScheduledJobRun).one()
    assert r.status == "completed" and calls == ["push_config_refresh"]
    db.close()


def test_sync_external_push_jobs(env):
    db = env.factory()
    sync_external_push_jobs(db, ["09:30", "15:30"], weekend=False)
    rows = {j.job_key: j for j in db.query(ScheduledJob).all()}
    assert set(rows) == {"push_job_0930", "push_job_1530"}
    j = rows["push_job_0930"]
    assert j.owner_node == "notify-scheduler" and j.job_mode == "external_sync"
    assert j.cron_expr == {"day_of_week": "mon-fri", "hour": 9, "minute": 30}
    assert j.next_run_at is not None
    sync_external_push_jobs(db, ["15:30"], weekend=True)
    rows = {j.job_key: j for j in db.query(ScheduledJob).all()}
    assert set(rows) == {"push_job_1530"}
    assert rows["push_job_1530"].cron_expr["day_of_week"] == "*"
    db.close()


def test_beat_upserts_node(env):
    heartbeat.beat("core-scheduler", env.factory, meta={"n": 1})
    heartbeat.beat("core-scheduler", env.factory, meta={"n": 2})
    db = env.factory()
    node = db.query(SchedulerNode).one()
    assert node.status == "online" and node.meta == {"n": 2} and node.pid
    assert (datetime.now() - node.last_heartbeat_at).total_seconds() < 5
    db.close()


def test_report_daemon_status_updates_job(env):
    _job(env, "system_monitor", job_mode="daemon", handler_type="readonly", owner_node="api-daemon")
    heartbeat.report_daemon_status("system_monitor", "completed", "采样成功", env.factory)
    heartbeat.report_daemon_status("not_exist", "completed", "x", env.factory)  # 不抛错
    db = env.factory()
    j = db.query(ScheduledJob).filter_by(job_key="system_monitor").one()
    assert j.last_status == "completed" and j.last_run_at is not None
    assert j.params["last_summary"] == "采样成功"
    db.close()
