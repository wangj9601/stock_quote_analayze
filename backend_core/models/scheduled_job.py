"""定时任务与节点管理 ORM 模型（job_manager）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB

from backend_core.database.db import Base

NODE_CORE = "core-scheduler"
NODE_NOTIFY = "notify-scheduler"
NODE_API = "api-daemon"

# PostgreSQL 用 JSONB，其他方言（测试用 SQLite）回退通用 JSON
JSONType = JSON().with_variant(JSONB(), "postgresql")


class SchedulerNode(Base):
    __tablename__ = "scheduler_nodes"

    node_code = Column(String(64), primary_key=True)
    display_name = Column(String(120))
    host = Column(String(120))
    pid = Column(Integer)
    status = Column(String(20), default="online")  # online|degraded|offline
    started_at = Column(DateTime)
    last_heartbeat_at = Column(DateTime)
    meta = Column(JSONType, default=dict)


class ScheduledJob(Base):
    __tablename__ = "scheduled_jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_key = Column(String(80), nullable=False, unique=True)
    name = Column(String(120), nullable=False)
    category = Column(String(32), default="maintain")
    description = Column(Text)
    owner_node = Column(String(64), nullable=False)
    job_mode = Column(String(20), default="scheduled", nullable=False)  # scheduled|external_sync|daemon
    handler_type = Column(String(20), default="builtin", nullable=False)  # builtin|script|readonly
    handler_target = Column(String(255))
    params = Column(JSONType, default=dict)
    execution_mode = Column(String(20), default="subprocess", nullable=False)  # subprocess|thread
    enabled = Column(Boolean, default=True, nullable=False)
    is_builtin = Column(Boolean, default=False, nullable=False)
    trigger_type = Column(String(20), default="manual", nullable=False)  # cron|interval|manual
    cron_expr = Column(JSONType)
    interval_seconds = Column(Integer)
    skip_on_holiday = Column(String(10), default="NONE")  # NONE|CN|HK|BOTH
    timeout_seconds = Column(Integer, default=3600, nullable=False)
    max_instances = Column(Integer, default=1, nullable=False)
    mutex_key = Column(String(64))
    alert_enabled = Column(Boolean, default=False, nullable=False)
    alert_channels = Column(JSONType, default=list)
    alert_config = Column(JSONType, default=dict)
    workflow_node_key = Column(String(64))
    next_run_at = Column(DateTime)
    last_run_at = Column(DateTime)
    last_status = Column(String(20))
    last_duration_ms = Column(Integer)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class ScheduledJobRun(Base):
    __tablename__ = "scheduled_job_runs"
    __table_args__ = (
        Index("ix_sjr_node_status", "owner_node", "status"),
        Index("ix_sjr_job_started", "job_id", "started_at"),
    )

    run_id = Column(String(64), primary_key=True)
    job_id = Column(Integer, ForeignKey("scheduled_jobs.id", ondelete="CASCADE"), nullable=False)
    job_key = Column(String(80))
    job_name = Column(String(120))
    owner_node = Column(String(64), nullable=False)
    trigger_source = Column(String(20), nullable=False)  # cron|interval|manual
    status = Column(String(20), default="pending", nullable=False)
    # pending|running|completed|failed|cancelled|timeout|skipped
    cancel_requested = Column(Boolean, default=False, nullable=False)
    worker_pid = Column(Integer)
    params_snapshot = Column(JSONType, default=dict)
    created_at = Column(DateTime, default=datetime.now)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)
    duration_ms = Column(Integer)
    summary = Column(Text)
    error_message = Column(Text)
    log_tail = Column(Text)
    alert_sent = Column(Boolean, default=False, nullable=False)


_ALL_TABLES = [SchedulerNode.__table__, ScheduledJob.__table__, ScheduledJobRun.__table__]


def create_tables(engine) -> None:
    """幂等建表（仅本模块 3 张表）。"""
    Base.metadata.create_all(engine, tables=_ALL_TABLES, checkfirst=True)
