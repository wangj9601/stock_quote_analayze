"""定时任务与节点管理 REST API（区别于采集流程模块）。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_core.job_manager import alert as job_alert
from backend_core.job_manager import executor as job_executor
from backend_core.job_manager import heartbeat as job_heartbeat
from backend_core.job_manager import registry as job_registry
from backend_core.job_manager import schedule_util, whitelist
from backend_core.models.scheduled_job import (
    NODE_CORE,
    ScheduledJob,
    ScheduledJobRun,
    SchedulerNode,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/admin/scheduled-jobs",
    tags=["定时任务与节点管理"],
    dependencies=[Depends(get_current_admin)],
)


# ───────────────────────── Pydantic Schemas ─────────────────────────


class JobCreateIn(BaseModel):
    job_key: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=120)
    category: str = "maintain"
    description: Optional[str] = None
    owner_node: str = NODE_CORE
    handler_type: str = "builtin"  # builtin | script
    handler_target: str = Field(..., min_length=1, max_length=255)
    params: Dict[str, Any] = Field(default_factory=dict)
    execution_mode: str = "subprocess"  # subprocess | thread
    enabled: bool = True
    trigger_type: str = "manual"  # cron | interval | manual
    cron_expr: Optional[Dict[str, Any]] = None
    interval_seconds: Optional[int] = None
    skip_on_holiday: str = "NONE"
    timeout_seconds: int = 3600
    max_instances: int = 1
    mutex_key: Optional[str] = None
    alert_enabled: bool = False
    alert_channels: List[str] = Field(default_factory=list)
    alert_config: Dict[str, Any] = Field(default_factory=dict)
    workflow_node_key: Optional[str] = None


class JobUpdateIn(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    description: Optional[str] = None
    handler_type: Optional[str] = None
    handler_target: Optional[str] = None
    params: Optional[Dict[str, Any]] = None
    execution_mode: Optional[str] = None
    enabled: Optional[bool] = None
    trigger_type: Optional[str] = None
    cron_expr: Optional[Dict[str, Any]] = None
    interval_seconds: Optional[int] = None
    skip_on_holiday: Optional[str] = None
    timeout_seconds: Optional[int] = None
    max_instances: Optional[int] = None
    mutex_key: Optional[str] = None
    alert_enabled: Optional[bool] = None
    alert_channels: Optional[List[str]] = None
    alert_config: Optional[Dict[str, Any]] = None
    workflow_node_key: Optional[str] = None


class ToggleIn(BaseModel):
    enabled: bool


class RunTriggerIn(BaseModel):
    override_params: Optional[Dict[str, Any]] = None


# ───────────────────────── Helpers ─────────────────────────


def is_node_online(node: Optional[SchedulerNode], now: Optional[datetime] = None) -> bool:
    if node is None or node.last_heartbeat_at is None:
        return False
    if node.status == "offline":
        return False
    now = now or datetime.now()
    return (now - node.last_heartbeat_at).total_seconds() <= job_heartbeat.OFFLINE_AFTER_SECONDS


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(sep=" ", timespec="seconds") if dt else None


def _run_out(r: ScheduledJobRun, include_log: bool = False) -> Dict[str, Any]:
    d: Dict[str, Any] = {
        "run_id": r.run_id,
        "job_id": r.job_id,
        "job_key": r.job_key,
        "job_name": r.job_name,
        "owner_node": r.owner_node,
        "trigger_source": r.trigger_source,
        "status": r.status,
        "cancel_requested": bool(r.cancel_requested),
        "worker_pid": r.worker_pid,
        "params_snapshot": r.params_snapshot or {},
        "created_at": _iso(r.created_at),
        "started_at": _iso(r.started_at),
        "finished_at": _iso(r.finished_at),
        "duration_ms": r.duration_ms,
        "summary": r.summary,
        "error_message": r.error_message,
        "alert_sent": bool(r.alert_sent),
    }
    if include_log:
        d["log_tail"] = r.log_tail or ""
    return d


def _load_workflow_refs(db: Session) -> Dict[str, List[Dict[str, Any]]]:
    """查询采集流程中各 node_key 被哪些流程引用。"""
    refs: Dict[str, List[Dict[str, Any]]] = {}
    try:
        from backend_core.models.collection_workflow import (
            CollectionWorkflow,
            CollectionWorkflowNode,
        )

        rows = (
            db.query(
                CollectionWorkflowNode.node_key,
                CollectionWorkflow.id,
                CollectionWorkflow.name,
                CollectionWorkflow.enabled,
                CollectionWorkflow.trigger_type,
                CollectionWorkflowNode.enabled.label("node_enabled"),
            )
            .join(CollectionWorkflow, CollectionWorkflow.id == CollectionWorkflowNode.workflow_id)
            .all()
        )
        seen: set[tuple[str, int]] = set()
        for node_key, wf_id, wf_name, wf_enabled, wf_trigger, node_enabled in rows:
            if not node_key or (node_key, wf_id) in seen:
                continue
            seen.add((node_key, wf_id))
            refs.setdefault(node_key, []).append(
                {
                    "id": wf_id,
                    "name": wf_name,
                    "enabled": bool(wf_enabled and node_enabled),
                    "trigger_type": wf_trigger,
                }
            )
    except Exception as e:
        logger.debug("查询采集流程交叉引用失败（忽略）: %s", e)
        try:
            db.rollback()
        except Exception:
            pass
    return refs


def _has_conflict(job: ScheduledJob, wf_refs: List[Dict[str, Any]]) -> bool:
    if not job.enabled or job.trigger_type == "manual":
        return False
    return any(w.get("enabled") and w.get("trigger_type") == "cron" for w in wf_refs)


def _job_out(
    job: ScheduledJob,
    wf_refs_map: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    active_run: Optional[ScheduledJobRun] = None,
) -> Dict[str, Any]:
    refs = (wf_refs_map or {}).get(job.workflow_node_key or "", []) if job.workflow_node_key else []
    return {
        "id": job.id,
        "job_key": job.job_key,
        "name": job.name,
        "category": job.category,
        "description": job.description,
        "owner_node": job.owner_node,
        "job_mode": job.job_mode,
        "handler_type": job.handler_type,
        "handler_target": job.handler_target,
        "params": job.params or {},
        "execution_mode": job.execution_mode,
        "enabled": bool(job.enabled),
        "is_builtin": bool(job.is_builtin),
        "trigger_type": job.trigger_type,
        "cron_expr": job.cron_expr,
        "interval_seconds": job.interval_seconds,
        "schedule_text": schedule_util.describe_schedule(job),
        "skip_on_holiday": job.skip_on_holiday or "NONE",
        "timeout_seconds": job.timeout_seconds,
        "max_instances": job.max_instances,
        "mutex_key": job.mutex_key,
        "alert_enabled": bool(job.alert_enabled),
        "alert_channels": job.alert_channels or [],
        "alert_config": job.alert_config or {},
        "workflow_node_key": job.workflow_node_key,
        "referenced_by_workflows": refs,
        "has_workflow_conflict": _has_conflict(job, refs),
        "next_run_at": _iso(job.next_run_at),
        "last_run_at": _iso(job.last_run_at),
        "last_status": job.last_status,
        "last_duration_ms": job.last_duration_ms,
        "active_run": _run_out(active_run) if active_run else None,
        "created_at": _iso(job.created_at),
        "updated_at": _iso(job.updated_at),
    }


def _validate_handler_and_schedule(
    handler_type: str,
    handler_target: Optional[str],
    trigger_type: str,
    cron_expr: Optional[Dict[str, Any]],
    interval_seconds: Optional[int],
    execution_mode: str,
    params: Optional[Dict[str, Any]],
) -> None:
    if execution_mode not in ("subprocess", "thread"):
        raise HTTPException(status_code=400, detail="execution_mode 仅支持 subprocess | thread")
    if handler_type == "builtin":
        if not handler_target or handler_target not in job_registry.BUILTIN_HANDLERS:
            raise HTTPException(status_code=400, detail=f"未知内置处理器: {handler_target}")
    elif handler_type == "script":
        try:
            whitelist.validate_handler_target(handler_target or "")
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        args = (params or {}).get("args")
        if args is not None and (not isinstance(args, list) or not all(isinstance(a, str) for a in args)):
            raise HTTPException(status_code=400, detail="params.args 必须是字符串数组")
    elif handler_type != "readonly":
        raise HTTPException(status_code=400, detail=f"不支持的 handler_type: {handler_type}")

    try:
        schedule_util.validate_schedule(trigger_type, cron_expr, interval_seconds)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ───────────────────────── Routes ─────────────────────────


@router.get("/summary")
def get_summary(db: Session = Depends(get_db)):
    now = datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    nodes = db.query(SchedulerNode).all()
    nodes_online = sum(1 for n in nodes if is_node_online(n, now))
    jobs = db.query(ScheduledJob).all()
    wf_refs = _load_workflow_refs(db)

    running_count = (
        db.query(ScheduledJobRun)
        .filter(ScheduledJobRun.status.in_(("pending", "running")))
        .count()
    )
    today_rows = (
        db.query(ScheduledJobRun.status, func.count(ScheduledJobRun.run_id))
        .filter(ScheduledJobRun.created_at >= today_start)
        .group_by(ScheduledJobRun.status)
        .all()
    )
    today_map = {s: c for s, c in today_rows}
    conflict_count = sum(
        1 for j in jobs if _has_conflict(j, wf_refs.get(j.workflow_node_key or "", []))
    )
    return {
        "nodes_total": len(nodes),
        "nodes_online": nodes_online,
        "nodes_offline": len(nodes) - nodes_online,
        "jobs_total": len(jobs),
        "jobs_enabled": sum(1 for j in jobs if j.enabled),
        "running_count": running_count,
        "today_completed": today_map.get("completed", 0),
        "today_failed": today_map.get("failed", 0) + today_map.get("timeout", 0),
        "today_skipped": today_map.get("skipped", 0),
        "workflow_conflict_count": conflict_count,
    }


@router.get("/nodes")
def list_nodes(db: Session = Depends(get_db)):
    now = datetime.now()
    nodes = db.query(SchedulerNode).order_by(SchedulerNode.node_code.asc()).all()
    running_by_node = dict(
        db.query(ScheduledJobRun.owner_node, func.count(ScheduledJobRun.run_id))
        .filter(ScheduledJobRun.status.in_(("pending", "running")))
        .group_by(ScheduledJobRun.owner_node)
        .all()
    )
    items = []
    for n in nodes:
        online = is_node_online(n, now)
        age = int((now - n.last_heartbeat_at).total_seconds()) if n.last_heartbeat_at else None
        items.append(
            {
                "node_code": n.node_code,
                "display_name": n.display_name or n.node_code,
                "host": n.host,
                "pid": n.pid,
                "status": "online" if online else "offline",
                "is_online": online,
                "heartbeat_age_seconds": age,
                "started_at": _iso(n.started_at),
                "last_heartbeat_at": _iso(n.last_heartbeat_at),
                "running_count": running_by_node.get(n.node_code, 0),
                "meta": n.meta or {},
            }
        )
    return {"items": items}


@router.get("/handlers")
def list_handlers():
    builtins = [
        {
            "key": h.key,
            "name": h.name,
            "category": h.category,
            "description": h.description,
            "param_schema": h.param_schema,
            "default_params": h.default_params,
            "workflow_node_key": h.workflow_node_key,
            "default_timeout_seconds": h.default_timeout_seconds,
            "default_cron": h.default_cron,
            "interval_seconds": h.interval_seconds,
        }
        for h in job_registry.BUILTIN_HANDLERS.values()
    ]
    return {
        "builtin_handlers": builtins,
        "whitelisted_scripts": whitelist.list_whitelisted_scripts(),
        "whitelist_dirs": whitelist._whitelist_dirs(),
        "whitelist_module_prefixes": whitelist._module_prefixes(),
    }


@router.get("/jobs")
def list_jobs(
    owner_node: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    enabled: Optional[bool] = Query(None),
    conflict_only: bool = Query(False),
    keyword: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    q = db.query(ScheduledJob)
    if owner_node:
        q = q.filter(ScheduledJob.owner_node == owner_node)
    if category:
        q = q.filter(ScheduledJob.category == category)
    if enabled is not None:
        q = q.filter(ScheduledJob.enabled.is_(enabled))
    rows = q.order_by(ScheduledJob.owner_node.asc(), ScheduledJob.category.asc(), ScheduledJob.id.asc()).all()

    wf_refs = _load_workflow_refs(db)
    active_runs = (
        db.query(ScheduledJobRun)
        .filter(ScheduledJobRun.status.in_(("pending", "running")))
        .order_by(ScheduledJobRun.created_at.desc())
        .all()
    )
    active_map: Dict[int, ScheduledJobRun] = {}
    for r in active_runs:
        active_map.setdefault(r.job_id, r)

    kw = (keyword or "").strip().lower()
    items = []
    for j in rows:
        out = _job_out(j, wf_refs, active_map.get(j.id))
        if conflict_only and not out["has_workflow_conflict"]:
            continue
        if kw and kw not in (j.name or "").lower() and kw not in (j.job_key or "").lower() and kw not in (j.description or "").lower():
            continue
        items.append(out)
    return {"items": items, "total": len(items)}


@router.post("/jobs")
def create_job(body: JobCreateIn, db: Session = Depends(get_db)):
    if db.query(ScheduledJob).filter(ScheduledJob.job_key == body.job_key).first():
        raise HTTPException(status_code=400, detail=f"job_key 已存在: {body.job_key}")
    if body.handler_type not in ("builtin", "script"):
        raise HTTPException(status_code=400, detail="新建任务仅支持 builtin 或 script 类型")

    _validate_handler_and_schedule(
        body.handler_type,
        body.handler_target,
        body.trigger_type,
        body.cron_expr,
        body.interval_seconds,
        body.execution_mode,
        body.params,
    )
    wf_node_key = body.workflow_node_key
    if not wf_node_key and body.handler_type == "builtin":
        wf_node_key = job_registry.BUILTIN_HANDLERS[body.handler_target].workflow_node_key

    job = ScheduledJob(
        job_key=body.job_key.strip(),
        name=body.name.strip(),
        category=body.category,
        description=body.description,
        owner_node=body.owner_node or NODE_CORE,
        job_mode="scheduled",
        handler_type=body.handler_type,
        handler_target=body.handler_target,
        params=body.params or {},
        execution_mode="subprocess" if body.handler_type == "script" else body.execution_mode,
        enabled=body.enabled,
        is_builtin=False,
        trigger_type=body.trigger_type,
        cron_expr=body.cron_expr if body.trigger_type == "cron" else None,
        interval_seconds=body.interval_seconds if body.trigger_type == "interval" else None,
        skip_on_holiday=body.skip_on_holiday or "NONE",
        timeout_seconds=max(0, int(body.timeout_seconds)),
        max_instances=max(1, int(body.max_instances)),
        mutex_key=(body.mutex_key or "").strip() or None,
        alert_enabled=body.alert_enabled,
        alert_channels=body.alert_channels or [],
        alert_config=body.alert_config or {},
        workflow_node_key=wf_node_key,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return _job_out(job, _load_workflow_refs(db))


@router.put("/jobs/{job_id}")
def update_job(job_id: int, body: JobUpdateIn, db: Session = Depends(get_db)):
    job = db.get(ScheduledJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    data = body.model_dump(exclude_unset=True)
    if job.job_mode == "daemon":
        allowed = {"description", "alert_enabled", "alert_channels", "alert_config"}
        disallowed = set(data) - allowed
        if disallowed:
            raise HTTPException(
                status_code=400,
                detail=f"常驻线程任务仅允许修改描述与告警配置，禁止修改: {sorted(disallowed)}",
            )
    elif job.job_mode == "external_sync":
        allowed = {"description", "enabled", "alert_enabled", "alert_channels", "alert_config"}
        disallowed = set(data) - allowed
        if disallowed:
            raise HTTPException(
                status_code=400,
                detail=f"外部同步任务时间规则由源模块维护，此处禁止修改: {sorted(disallowed)}",
            )
    else:
        new_ht = data.get("handler_type", job.handler_type)
        new_target = data.get("handler_target", job.handler_target)
        new_tt = data.get("trigger_type", job.trigger_type)
        new_cron = data.get("cron_expr", job.cron_expr)
        new_int = data.get("interval_seconds", job.interval_seconds)
        new_exec = data.get("execution_mode", job.execution_mode)
        new_params = data.get("params", job.params)
        _validate_handler_and_schedule(new_ht, new_target, new_tt, new_cron, new_int, new_exec, new_params)

    for k, v in data.items():
        if k == "mutex_key":
            v = (v or "").strip() or None
        setattr(job, k, v)
    if job.trigger_type != "cron":
        job.cron_expr = None
    if job.trigger_type != "interval":
        job.interval_seconds = None
    job.updated_at = datetime.now()
    db.commit()
    db.refresh(job)
    return _job_out(job, _load_workflow_refs(db))


@router.patch("/jobs/{job_id}/toggle")
def toggle_job(job_id: int, body: ToggleIn, db: Session = Depends(get_db)):
    job = db.get(ScheduledJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job.job_mode == "daemon":
        raise HTTPException(status_code=400, detail="常驻监控线程不支持通过此开关启停")
    job.enabled = bool(body.enabled)
    if not job.enabled:
        job.next_run_at = None
    job.updated_at = datetime.now()
    db.commit()
    db.refresh(job)
    return _job_out(job, _load_workflow_refs(db))


@router.delete("/jobs/{job_id}")
def delete_job(job_id: int, db: Session = Depends(get_db)):
    job = db.get(ScheduledJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job.is_builtin:
        raise HTTPException(status_code=400, detail="内置任务不可删除，可通过禁用开关停用")
    active = (
        db.query(ScheduledJobRun.run_id)
        .filter(
            ScheduledJobRun.job_id == job_id,
            ScheduledJobRun.status.in_(("pending", "running")),
        )
        .first()
    )
    if active is not None:
        raise HTTPException(status_code=409, detail="任务存在运行中或待执行的记录，请先终止后再删除")
    db.delete(job)
    db.commit()
    return {"deleted": True, "id": job_id}


@router.post("/jobs/{job_id}/run")
def trigger_job_run(job_id: int, body: Optional[RunTriggerIn] = None, db: Session = Depends(get_db)):
    job = db.get(ScheduledJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job.job_mode == "daemon":
        raise HTTPException(status_code=400, detail="常驻监控线程不支持手动触发")
    node = db.get(SchedulerNode, job.owner_node)
    if not is_node_online(node):
        raise HTTPException(
            status_code=409,
            detail=f"归属调度节点 {job.owner_node} 当前离线，无法下发执行指令，请先检查服务状态",
        )
    override = body.override_params if body else None
    run = job_executor.create_run(db, job, trigger_source="manual", override_params=override, status="pending")
    return {"run_id": run.run_id, "status": run.status}


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str, db: Session = Depends(get_db)):
    run = db.get(ScheduledJobRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    if run.status in ("completed", "failed", "cancelled", "timeout", "skipped"):
        return _run_out(run)
    if run.status == "pending":
        updated = (
            db.query(ScheduledJobRun)
            .filter(ScheduledJobRun.run_id == run_id, ScheduledJobRun.status == "pending")
            .update(
                {
                    "status": "cancelled",
                    "cancel_requested": True,
                    "finished_at": datetime.now(),
                    "error_message": "启动前已被管理员取消",
                },
                synchronize_session=False,
            )
        )
        db.commit()
        db.refresh(run)
        if updated == 1:
            return _run_out(run)
    run.cancel_requested = True
    db.commit()
    db.refresh(run)
    return _run_out(run)


@router.get("/runs")
def list_runs(
    job_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    trigger_source: Optional[str] = Query(None),
    owner_node: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    q = db.query(ScheduledJobRun)
    if job_id is not None:
        q = q.filter(ScheduledJobRun.job_id == job_id)
    if status:
        q = q.filter(ScheduledJobRun.status == status)
    if trigger_source:
        q = q.filter(ScheduledJobRun.trigger_source == trigger_source)
    if owner_node:
        q = q.filter(ScheduledJobRun.owner_node == owner_node)
    total = q.count()
    rows = q.order_by(ScheduledJobRun.created_at.desc()).offset(offset).limit(limit).all()
    return {"items": [_run_out(r, include_log=False) for r in rows], "total": total}


@router.get("/runs/{run_id}")
def get_run_detail(run_id: str, db: Session = Depends(get_db)):
    run = db.get(ScheduledJobRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    return _run_out(run, include_log=True)


@router.post("/jobs/{job_id}/test-alert")
def test_job_alert(job_id: int, db: Session = Depends(get_db)):
    job = db.get(ScheduledJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not (job.alert_channels or []):
        raise HTTPException(status_code=400, detail="请先勾选至少一个告警通道（企微或邮件）并保存")
    return job_alert.send_test_alert(job)
