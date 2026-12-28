"""定时任务与节点管理 REST API 集成测试。"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"

from backend_api.admin.scheduled_jobs_routes import router as scheduled_jobs_router
from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_core.models.collection_workflow import (
    CollectionWorkflow,
    CollectionWorkflowNode,
)
from backend_core.models.scheduled_job import (
    NODE_API,
    NODE_CORE,
    ScheduledJob,
    ScheduledJobRun,
    SchedulerNode,
    create_tables,
)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "demo.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.setattr("backend_core.job_manager.whitelist.PROJECT_ROOT", root)

    engine = create_engine(f"sqlite:///{tmp_path / 'api.db'}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    create_tables(engine)
    # 同时建采集流程表用于交叉引用测试
    CollectionWorkflow.__table__.create(engine, checkfirst=True)
    CollectionWorkflowNode.__table__.create(engine, checkfirst=True)

    Session = sessionmaker(bind=engine, expire_on_commit=False)

    app = FastAPI()
    app.include_router(scheduled_jobs_router)

    def _override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_admin] = lambda: SimpleNamespace(id=1, username="admin")

    return SimpleNamespace(
        app=app,
        client=TestClient(app),
        Session=Session,
        root=root,
    )


def _seed_node(Session, code=NODE_CORE, age_sec=5):
    db = Session()
    db.merge(
        SchedulerNode(
            node_code=code,
            display_name=code,
            host="localhost",
            pid=1234,
            status="online",
            started_at=datetime.now() - timedelta(minutes=10),
            last_heartbeat_at=datetime.now() - timedelta(seconds=age_sec),
            meta={"registered_jobs": 2},
        )
    )
    db.commit()
    db.close()


def test_requires_admin(env):
    env.app.dependency_overrides.pop(get_current_admin, None)
    resp = env.client.get("/api/admin/scheduled-jobs/summary")
    assert resp.status_code in (401, 403)


def test_create_script_job_validates_whitelist(env):
    # 拒绝路径穿越
    r_bad = env.client.post(
        "/api/admin/scheduled-jobs/jobs",
        json={
            "job_key": "bad_script",
            "name": "非法脚本",
            "handler_type": "script",
            "handler_target": "../evil.py",
            "trigger_type": "manual",
        },
    )
    assert r_bad.status_code == 400

    # 接受白名单内脚本
    r_ok = env.client.post(
        "/api/admin/scheduled-jobs/jobs",
        json={
            "job_key": "good_script",
            "name": "白名单脚本",
            "category": "script",
            "handler_type": "script",
            "handler_target": "scripts/demo.py",
            "params": {"args": ["--dry-run"]},
            "trigger_type": "cron",
            "cron_expr": {"day_of_week": "mon-fri", "hour": 16, "minute": 30},
            "skip_on_holiday": "CN",
        },
    )
    assert r_ok.status_code == 200
    data = r_ok.json()
    assert data["job_key"] == "good_script"
    assert data["is_builtin"] is False
    assert "16:30" in data["schedule_text"]


def test_invalid_schedule_rejected(env):
    r1 = env.client.post(
        "/api/admin/scheduled-jobs/jobs",
        json={
            "job_key": "bad_cron",
            "name": "非法cron",
            "handler_type": "script",
            "handler_target": "scripts/demo.py",
            "trigger_type": "cron",
            "cron_expr": {"hour": "99", "minute": 0},
        },
    )
    assert r1.status_code == 400

    r2 = env.client.post(
        "/api/admin/scheduled-jobs/jobs",
        json={
            "job_key": "bad_int",
            "name": "非法间隔",
            "handler_type": "script",
            "handler_target": "scripts/demo.py",
            "trigger_type": "interval",
            "interval_seconds": 10,
        },
    )
    assert r2.status_code == 400


def test_run_offline_node_409_and_online_ok(env):
    # 创建任务（此时 core-scheduler 未上报心跳 -> 离线）
    r_create = env.client.post(
        "/api/admin/scheduled-jobs/jobs",
        json={
            "job_key": "run_test",
            "name": "运行测试",
            "handler_type": "script",
            "handler_target": "scripts/demo.py",
            "trigger_type": "manual",
        },
    )
    jid = r_create.json()["id"]

    # 离线节点 -> 409
    r_off = env.client.post(f"/api/admin/scheduled-jobs/jobs/{jid}/run", json={})
    assert r_off.status_code == 409

    # 超时心跳(>90s) -> 仍 409
    _seed_node(env.Session, NODE_CORE, age_sec=120)
    r_stale = env.client.post(f"/api/admin/scheduled-jobs/jobs/{jid}/run", json={})
    assert r_stale.status_code == 409

    # 在线节点 -> 200 返回 run_id 且写入 pending
    _seed_node(env.Session, NODE_CORE, age_sec=5)
    r_on = env.client.post(
        f"/api/admin/scheduled-jobs/jobs/{jid}/run",
        json={"override_params": {"args": ["--once"]}},
    )
    assert r_on.status_code == 200
    run_id = r_on.json()["run_id"]
    db = env.Session()
    run = db.get(ScheduledJobRun, run_id)
    assert run.status == "pending" and run.trigger_source == "manual"
    assert run.params_snapshot["args"] == ["--once"]
    db.close()


def test_cancel_pending_and_running(env):
    _seed_node(env.Session, NODE_CORE, age_sec=2)
    jid = env.client.post(
        "/api/admin/scheduled-jobs/jobs",
        json={
            "job_key": "cancel_t",
            "name": "取消测试",
            "handler_type": "script",
            "handler_target": "scripts/demo.py",
            "trigger_type": "manual",
        },
    ).json()["id"]

    # pending 直接置 cancelled
    rid1 = env.client.post(f"/api/admin/scheduled-jobs/jobs/{jid}/run", json={}).json()["run_id"]
    c1 = env.client.post(f"/api/admin/scheduled-jobs/runs/{rid1}/cancel")
    assert c1.status_code == 200 and c1.json()["status"] == "cancelled"

    # running 置 cancel_requested=True
    db = env.Session()
    r2 = ScheduledJobRun(
        run_id="run_running_1",
        job_id=jid,
        job_key="cancel_t",
        job_name="取消测试",
        owner_node=NODE_CORE,
        trigger_source="manual",
        status="running",
        started_at=datetime.now(),
    )
    db.add(r2)
    db.commit()
    db.close()

    c2 = env.client.post("/api/admin/scheduled-jobs/runs/run_running_1/cancel")
    assert c2.status_code == 200 and c2.json()["cancel_requested"] is True
    db = env.Session()
    assert db.get(ScheduledJobRun, "run_running_1").cancel_requested is True
    db.close()


def test_delete_builtin_and_active_blocked(env):
    db = env.Session()
    builtin_job = ScheduledJob(
        job_key="builtin_1", name="内置", owner_node=NODE_CORE, is_builtin=True,
        handler_type="builtin", handler_target="akshare_realtime", trigger_type="manual",
    )
    custom_job = ScheduledJob(
        job_key="custom_1", name="自定义", owner_node=NODE_CORE, is_builtin=False,
        handler_type="script", handler_target="scripts/demo.py", trigger_type="manual",
    )
    db.add_all([builtin_job, custom_job])
    db.commit()
    bid, cid = builtin_job.id, custom_job.id
    db.add(
        ScheduledJobRun(
            run_id="active_r", job_id=cid, job_key="custom_1", job_name="自定义",
            owner_node=NODE_CORE, trigger_source="manual", status="running",
        )
    )
    db.commit()
    db.close()

    # 内置不可删
    assert env.client.delete(f"/api/admin/scheduled-jobs/jobs/{bid}").status_code == 400
    # 有 running 不可删
    assert env.client.delete(f"/api/admin/scheduled-jobs/jobs/{cid}").status_code == 409

    # 结束后可删
    db = env.Session()
    db.get(ScheduledJobRun, "active_r").status = "completed"
    db.commit()
    db.close()
    assert env.client.delete(f"/api/admin/scheduled-jobs/jobs/{cid}").status_code == 200


def test_daemon_job_only_description_alert_editable(env):
    db = env.Session()
    d = ScheduledJob(
        job_key="system_monitor", name="系统监控", owner_node=NODE_API,
        job_mode="daemon", handler_type="readonly", trigger_type="interval",
        interval_seconds=1800, is_builtin=True,
    )
    db.add(d)
    db.commit()
    did = d.id
    db.close()

    # 改描述和告警允许
    r_ok = env.client.put(
        f"/api/admin/scheduled-jobs/jobs/{did}",
        json={"description": "新说明", "alert_enabled": True, "alert_channels": ["wechat"]},
    )
    assert r_ok.status_code == 200 and r_ok.json()["description"] == "新说明"

    # 改触发规则被拒
    r_bad = env.client.put(
        f"/api/admin/scheduled-jobs/jobs/{did}",
        json={"trigger_type": "cron", "cron_expr": {"hour": 10, "minute": 0}},
    )
    assert r_bad.status_code == 400


def test_conflict_detection_and_toggle(env):
    db = env.Session()
    wf = CollectionWorkflow(
        name="盘后采集", enabled=True, trigger_type="cron",
        cron_dow="mon-fri", cron_hour="15", cron_minute=35,
    )
    db.add(wf)
    db.flush()
    db.add(CollectionWorkflowNode(workflow_id=wf.id, order_index=1, node_key="cn_realtime", enabled=True))
    job = ScheduledJob(
        job_key="akshare_realtime", name="A股实时", owner_node=NODE_CORE,
        handler_type="builtin", handler_target="akshare_realtime",
        trigger_type="cron", cron_expr={"day_of_week": "mon-fri", "hour": "15", "minute": 31},
        enabled=True, is_builtin=True, workflow_node_key="cn_realtime",
    )
    db.add(job)
    db.commit()
    jid = job.id
    db.close()

    res = env.client.get("/api/admin/scheduled-jobs/jobs?conflict_only=true").json()
    assert len(res["items"]) == 1
    item = res["items"][0]
    assert item["has_workflow_conflict"] is True
    assert item["referenced_by_workflows"][0]["name"] == "盘后采集"

    # 禁用任务后不再冲突
    t = env.client.patch(f"/api/admin/scheduled-jobs/jobs/{jid}/toggle", json={"enabled": False})
    assert t.status_code == 200 and t.json()["enabled"] is False
    res2 = env.client.get("/api/admin/scheduled-jobs/jobs?conflict_only=true").json()
    assert len(res2["items"]) == 0


def test_runs_summary_nodes_handlers_and_test_alert(env, monkeypatch):
    _seed_node(env.Session, NODE_CORE, age_sec=5)
    jid = env.client.post(
        "/api/admin/scheduled-jobs/jobs",
        json={
            "job_key": "hist_j",
            "name": "历史任务",
            "handler_type": "script",
            "handler_target": "scripts/demo.py",
            "trigger_type": "manual",
            "alert_enabled": True,
            "alert_channels": ["wechat"],
        },
    ).json()["id"]

    db = env.Session()
    db.add(
        ScheduledJobRun(
            run_id="r_hist_1", job_id=jid, job_key="hist_j", job_name="历史任务",
            owner_node=NODE_CORE, trigger_source="manual", status="completed",
            started_at=datetime.now(), finished_at=datetime.now(), duration_ms=120,
            log_tail="line1\nline2",
        )
    )
    db.commit()
    db.close()

    # runs 列表与详情
    runs = env.client.get(f"/api/admin/scheduled-jobs/runs?job_id={jid}").json()
    assert runs["total"] == 1 and runs["items"][0]["run_id"] == "r_hist_1"
    detail = env.client.get("/api/admin/scheduled-jobs/runs/r_hist_1").json()
    assert "line2" in detail["log_tail"]

    # nodes & summary & handlers
    nodes = env.client.get("/api/admin/scheduled-jobs/nodes").json()
    assert len(nodes["items"]) == 1 and nodes["items"][0]["is_online"] is True

    summary = env.client.get("/api/admin/scheduled-jobs/summary").json()
    assert summary["nodes_online"] == 1 and summary["today_completed"] == 1

    handlers = env.client.get("/api/admin/scheduled-jobs/handlers").json()
    assert len(handlers["builtin_handlers"]) >= 40
    assert "scripts/demo.py" in handlers["whitelisted_scripts"]

    # test-alert
    monkeypatch.setattr(
        "backend_core.job_manager.alert.send_test_alert",
        lambda job: {"wechat": True, "email": None, "errors": {}},
    )
    ta = env.client.post(f"/api/admin/scheduled-jobs/jobs/{jid}/test-alert")
    assert ta.status_code == 200 and ta.json()["wechat"] is True
