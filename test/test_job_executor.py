"""任务执行器测试（SQLite 文件库 + 真实子进程）。"""

from __future__ import annotations

import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import psutil
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend_core.job_manager import executor as ex
from backend_core.job_manager import registry, runner
from backend_core.models.scheduled_job import ScheduledJob, ScheduledJobRun, create_tables


@pytest.fixture()
def env(tmp_path):
    root = tmp_path / "proj"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "ok.py").write_text("print('hi')\n", encoding="utf-8")
    (root / "scripts" / "fail.py").write_text("import sys\nprint('boom')\nsys.exit(3)\n", encoding="utf-8")
    (root / "scripts" / "sleep.py").write_text("import time\nprint('start', flush=True)\ntime.sleep(30)\n", encoding="utf-8")
    (root / "scripts" / "big.py").write_text("print('x' * 100000)\nprint('END')\n", encoding="utf-8")
    engine = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    create_tables(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    class E:
        pass

    e = E()
    e.root, e.factory = root, factory
    return e


def _job(factory, key="j", **kw):
    base = dict(job_key=key, name=key, owner_node="core-scheduler", handler_type="script",
                handler_target="scripts/ok.py", execution_mode="subprocess", timeout_seconds=30)
    base.update(kw)
    db = factory()
    j = ScheduledJob(**base)
    db.add(j)
    db.commit()
    jid = j.id
    db.close()
    return jid


def _run(factory, job_id, trigger="manual", status="pending"):
    db = factory()
    job = db.get(ScheduledJob, job_id)
    r = ex.create_run(db, job, trigger, status=status)
    rid = r.run_id
    db.close()
    return rid


def _exec(e, rid):
    return ex.execute_run(rid, e.factory, project_root=e.root, poll_interval=0.1)


def _get(e, rid):
    db = e.factory()
    r = db.get(ScheduledJobRun, rid)
    db.close()
    return r


def test_claim_pending_atomic(env):
    jid = _job(env.factory)
    rid = _run(env.factory, jid)
    db1, db2 = env.factory(), env.factory()
    assert ex.claim_run(db1, rid) is True
    assert ex.claim_run(db2, rid) is False


def test_execute_subprocess_success(env):
    jid = _job(env.factory)
    rid = _run(env.factory, jid)
    assert _exec(env, rid) == "completed"
    r = _get(env, rid)
    assert "hi" in r.log_tail and r.worker_pid and r.duration_ms is not None and r.finished_at
    db = env.factory()
    j = db.get(ScheduledJob, jid)
    assert j.last_status == "completed" and j.last_run_at is not None


def test_execute_failed_captures_error(env):
    jid = _job(env.factory, handler_target="scripts/fail.py")
    rid = _run(env.factory, jid)
    assert _exec(env, rid) == "failed"
    r = _get(env, rid)
    assert "3" in r.error_message and "boom" in r.log_tail


def test_timeout_kills(env):
    jid = _job(env.factory, handler_target="scripts/sleep.py", timeout_seconds=1)
    rid = _run(env.factory, jid)
    t0 = time.time()
    assert _exec(env, rid) == "timeout"
    assert time.time() - t0 < 15
    r = _get(env, rid)
    assert "超时" in r.error_message
    assert not psutil.pid_exists(r.worker_pid)


def test_cancel_requested_kills(env):
    jid = _job(env.factory, handler_target="scripts/sleep.py")
    rid = _run(env.factory, jid)
    result = {}
    t = threading.Thread(target=lambda: result.update(s=_exec(env, rid)))
    t.start()
    deadline = time.time() + 15
    while time.time() < deadline:
        r = _get(env, rid)
        if r.status == "running" and r.worker_pid:
            break
        time.sleep(0.1)
    db = env.factory()
    db.get(ScheduledJobRun, rid).cancel_requested = True
    db.commit()
    t.join(20)
    assert result["s"] == "cancelled"
    assert not psutil.pid_exists(_get(env, rid).worker_pid)


def test_skip_on_mutex(env):
    a = _job(env.factory, "a", mutex_key="m1")
    b = _job(env.factory, "b", mutex_key="m1")
    ra = _run(env.factory, a, status="running")
    db = env.factory()
    db.get(ScheduledJobRun, ra).started_at = datetime.now()
    db.commit()
    rb = _run(env.factory, b)
    assert _exec(env, rb) == "skipped"
    assert "互斥" in _get(env, rb).summary


def test_skip_on_max_instances(env):
    a = _job(env.factory, "a")
    _run(env.factory, a, status="running")
    rb = _run(env.factory, a)
    assert _exec(env, rb) == "skipped"
    assert "并发" in _get(env, rb).summary


def test_readonly_job_skipped(env):
    a = _job(env.factory, "ro", handler_type="readonly", handler_target=None)
    r = _run(env.factory, a)
    assert _exec(env, r) == "skipped"


def test_not_pending_run_not_executed(env):
    jid = _job(env.factory)
    rid = _run(env.factory, jid, status="cancelled")
    assert _exec(env, rid) == "cancelled"
    assert _get(env, rid).worker_pid is None


def test_log_tail_truncated_32kb(env):
    jid = _job(env.factory, handler_target="scripts/big.py")
    rid = _run(env.factory, jid)
    assert _exec(env, rid) == "completed"
    r = _get(env, rid)
    assert len(r.log_tail.encode("utf-8")) <= ex.LOG_TAIL_MAX
    assert "END" in r.log_tail


def test_recover_stale_running(env):
    jid = _job(env.factory)
    r1 = _run(env.factory, jid, status="running")
    other = _job(env.factory, "o", owner_node="notify-scheduler")
    r2 = _run(env.factory, other, status="running")
    r3 = _run(env.factory, jid, status="pending")
    db = env.factory()
    assert ex.recover_stale_running(db, "core-scheduler") == 1
    assert _get(env, r1).status == "failed" and "重启" in _get(env, r1).error_message
    assert _get(env, r1).alert_sent is True  # 收口不触发告警
    assert _get(env, r2).status == "running"
    assert _get(env, r3).status == "pending"


def _ok_handler(x=0):
    return f"got {x}"


def _bad_handler():
    raise RuntimeError("kaboom")


@pytest.fixture()
def fake_handlers(monkeypatch):
    for key, fn in (("t_ok", "_ok_handler"), ("t_bad", "_bad_handler")):
        monkeypatch.setitem(registry.BUILTIN_HANDLERS, key,
                            registry.BuiltinHandler(key=key, name=key, category="maintain",
                                                    callable_ref=f"{__name__}:{fn}"))


def test_thread_mode_builtin(env, fake_handlers):
    jid = _job(env.factory, handler_type="builtin", handler_target="t_ok",
               execution_mode="thread", params={"x": 5})
    rid = _run(env.factory, jid)
    assert _exec(env, rid) == "completed"
    assert "got 5" in _get(env, rid).summary


def test_thread_mode_exception(env, fake_handlers):
    jid = _job(env.factory, handler_type="builtin", handler_target="t_bad", execution_mode="thread")
    rid = _run(env.factory, jid)
    assert _exec(env, rid) == "failed"
    assert "kaboom" in _get(env, rid).error_message


def test_runner_run_job(env, fake_handlers):
    jid = _job(env.factory, handler_type="builtin", handler_target="t_ok", params={"x": 7})
    rid = _run(env.factory, jid, status="running")
    assert runner.run_job(rid, env.factory) == 0
    assert "got 7" in _get(env, rid).summary
    jid2 = _job(env.factory, "bad", handler_type="builtin", handler_target="t_bad")
    rid2 = _run(env.factory, jid2, status="running")
    assert runner.run_job(rid2, env.factory) == 1
