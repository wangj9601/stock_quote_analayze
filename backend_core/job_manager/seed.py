"""按现网 .env 幂等初始化内置任务（已存在 job_key 绝不覆盖）。"""

from __future__ import annotations

import os
from typing import Any, Dict, Mapping, Optional

from sqlalchemy.orm import Session

from backend_core.job_manager.registry import BUILTIN_HANDLERS, BuiltinHandler
from backend_core.models.scheduled_job import (
    NODE_API,
    NODE_CORE,
    NODE_NOTIFY,
    ScheduledJob,
)

_FIELD_ENV = {"day_of_week": "DOW", "hour": "HOUR", "minute": "MINUTE", "day": "DAY", "month": "MONTH"}
_TRUE = ("1", "true", "yes", "y", "on")


def _env_bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    v = (env.get(key) or "").strip().lower()
    return default if not v else v in _TRUE


def _coerce(default: Any, raw: str) -> Any:
    raw = raw.strip()
    if isinstance(default, int) and not isinstance(default, bool):
        try:
            return int(raw)
        except ValueError:
            return raw
    return raw


def _cron_from_env(h: BuiltinHandler, env: Mapping[str, str]) -> Optional[Dict[str, Any]]:
    if h.key == "stock_shares_update":
        return _stock_shares_cron(env)
    if not h.default_cron:
        return None
    cron = dict(h.default_cron)
    if h.env_cron_prefix:
        for field, default in list(cron.items()):
            raw = env.get(f"{h.env_cron_prefix}_{_FIELD_ENV.get(field, field.upper())}")
            if raw not in (None, ""):
                cron[field] = _coerce(default, raw)
    return cron


def _stock_shares_cron(env: Mapping[str, str]) -> Dict[str, Any]:
    """股本同步：weekly(默认 sat) / monthly / quarterly，与 main.py 的 _register_stock_shares_job 一致。"""
    mode = (env.get("SCHED_STOCK_SHARES_MODE") or "weekly").strip().lower()
    hour = env.get("SCHED_STOCK_SHARES_HOUR") or "10"
    minute = env.get("SCHED_STOCK_SHARES_MINUTE") or "0"
    try:
        day = min(31, max(1, int(env.get("SCHED_STOCK_SHARES_DAY") or 1)))
    except ValueError:
        day = 1
    if mode == "monthly":
        return {"day": day, "hour": hour, "minute": minute}
    if mode == "quarterly":
        months = env.get("SCHED_STOCK_SHARES_QUARTER_MONTHS") or "1,4,7,10"
        return {"month": months, "day": day, "hour": hour, "minute": minute}
    return {"day_of_week": env.get("SCHED_STOCK_SHARES_DOW") or "sat", "hour": hour, "minute": minute}


def _enabled(h: BuiltinHandler, env: Mapping[str, str]) -> bool:
    if not h.default_enabled:
        return False
    if h.requires_legacy and not _env_bool(env, "ENABLE_LEGACY_COLLECTION_CRON", True):
        return False
    if h.env_enable_flag and not _env_bool(env, h.env_enable_flag, h.flag_default):
        return False
    return True


def seed_builtin_jobs(db: Session, env: Optional[Mapping[str, str]] = None) -> int:
    """插入尚不存在的内置任务，返回新插入条数。"""
    env = os.environ if env is None else env
    existing = {k for (k,) in db.query(ScheduledJob.job_key).all()}
    added = 0
    for h in BUILTIN_HANDLERS.values():
        if h.key in existing:
            continue
        cron = _cron_from_env(h, env)
        trigger = "cron" if cron else ("interval" if h.interval_seconds else "manual")
        db.add(ScheduledJob(
            job_key=h.key, name=h.name, category=h.category, description=h.description or None,
            owner_node=NODE_CORE, job_mode="scheduled", handler_type="builtin",
            handler_target=h.key, params=dict(h.default_params),
            execution_mode="subprocess", enabled=_enabled(h, env), is_builtin=True,
            trigger_type=trigger, cron_expr=cron, interval_seconds=h.interval_seconds,
            skip_on_holiday="NONE", timeout_seconds=h.default_timeout_seconds,
            max_instances=1, workflow_node_key=h.workflow_node_key,
        ))
        added += 1
    db.commit()
    return added


def seed_daemon_and_notify_jobs(db: Session, env: Optional[Mapping[str, str]] = None) -> int:
    """登记 api 常驻线程与 notify 推送刷新（只读/状态类任务）。"""
    env = os.environ if env is None else env
    try:
        mon_sec = int(env.get("SYSTEM_MONITOR_INTERVAL_SEC") or 1800)
    except ValueError:
        mon_sec = 1800
    specs = [
        dict(job_key="system_monitor", name="系统监控采样线程", category="daemon", owner_node=NODE_API,
             job_mode="daemon", handler_type="readonly", trigger_type="interval", interval_seconds=mon_sec,
             description="api 进程内常驻线程，周期采样 CPU/内存等指标，仅展示状态"),
        dict(job_key="pvfrs_monitor", name="PVFRS后台监控线程", category="daemon", owner_node=NODE_API,
             job_mode="daemon", handler_type="readonly", trigger_type="manual",
             description="api 进程内 PVFRS 后台监控线程，仅展示状态"),
        dict(job_key="push_config_refresh", name="推送时间配置刷新", category="notify",
             owner_node=NODE_NOTIFY, job_mode="external_sync", handler_type="readonly",
             trigger_type="interval", interval_seconds=300,
             description="notify 进程每隔数分钟按 user_push_configs 同步 push_job_HHMM；推送时间在「推送配置」页维护"),
    ]
    existing = {k for (k,) in db.query(ScheduledJob.job_key).all()}
    added = 0
    for s in specs:
        if s["job_key"] in existing:
            continue
        db.add(ScheduledJob(is_builtin=True, enabled=True, execution_mode="thread",
                            timeout_seconds=0, **s))
        added += 1
    db.commit()
    return added

def ensure_tables_and_seed(seed_builtin: bool = True) -> None:
    """建表并幂等 seed；多进程并发首次 seed 的唯一键冲突会被吞掉（对方已写入）。"""
    from sqlalchemy.exc import IntegrityError

    from backend_core.database.db import SessionLocal, engine
    from backend_core.models.scheduled_job import create_tables

    create_tables(engine)
    for fn in ((seed_builtin_jobs, seed_daemon_and_notify_jobs) if seed_builtin else (seed_daemon_and_notify_jobs,)):
        db = SessionLocal()
        try:
            fn(db)
        except IntegrityError:
            db.rollback()
        finally:
            db.close()
