"""热同步（APScheduler ↔ DB）、手动触发指令轮询、外部推送任务同步。"""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional, Set, Tuple

from sqlalchemy.orm import Session

from backend_core.job_manager import executor as ex
from backend_core.job_manager import heartbeat, schedule_util
from backend_core.models.scheduled_job import (
    NODE_CORE,
    NODE_NOTIFY,
    ScheduledJob,
    ScheduledJobRun,
)

logger = logging.getLogger(__name__)

JOB_PREFIX = "sjob_"
SYNC_INTERVAL = 15
POLL_INTERVAL = 3
INTERNAL_JOB_IDS = ("job_manager_sync", "job_manager_poll", "job_manager_heartbeat")

ExternalRunner = Callable[[str], Optional[Callable[[], object]]]


def _signature(job: ScheduledJob) -> str:
    return "|".join([
        str(job.trigger_type),
        json.dumps(job.cron_expr or {}, sort_keys=True, default=str),
        str(job.interval_seconds or ""),
    ])


class JobSyncer:
    def __init__(
        self,
        scheduler,
        node_code: str,
        session_factory: Optional[Callable] = None,
        project_root: Optional[Path] = None,
        poll_interval: float = 3.0,
        max_workers: int = 16,
        external_runner: Optional[ExternalRunner] = None,
    ) -> None:
        if session_factory is None:
            from backend_core.database.db import SessionLocal as session_factory
        self.scheduler = scheduler
        self.node_code = node_code
        self.session_factory = session_factory
        self.project_root = project_root
        self.poll_interval = poll_interval
        self.external_runner = external_runner
        self._sigs: Dict[int, str] = {}
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="job-exec")
        self._inflight: Set[str] = set()
        self._lock = threading.Lock()

    # ───────── 定时规则热同步 ─────────

    def sync_jobs(self) -> Tuple[int, int, int]:
        """返回 (added, updated, removed)；仅签名变化才重建 APScheduler job，并回写 next_run_at。"""
        db = self.session_factory()
        added = updated = removed = 0
        try:
            rows = (
                db.query(ScheduledJob)
                .filter(ScheduledJob.owner_node == self.node_code, ScheduledJob.job_mode == "scheduled")
                .all()
            )
            desired: Dict[int, ScheduledJob] = {
                j.id: j for j in rows
                if j.enabled and j.trigger_type != "manual" and j.handler_type != "readonly"
            }
            for jid in [i for i in self._sigs if i not in desired]:
                self._remove(jid)
                removed += 1
            for jid, job in desired.items():
                sig = _signature(job)
                if self._sigs.get(jid) == sig:
                    continue
                try:
                    trigger = schedule_util.build_trigger(job)
                except Exception as e:
                    logger.error("任务 %s 调度规则非法，跳过: %s", job.job_key, e)
                    continue
                existed = jid in self._sigs
                self._remove(jid, forget=False)
                self.scheduler.add_job(
                    self._fire, trigger, args=[jid], id=f"{JOB_PREFIX}{jid}",
                    name=job.name, coalesce=True, max_instances=3, misfire_grace_time=300,
                    replace_existing=True,
                )
                self._sigs[jid] = sig
                updated, added = (updated + 1, added) if existed else (updated, added + 1)
            self._refresh_next_run(db, rows, desired)
            return added, updated, removed
        finally:
            db.close()

    def _remove(self, jid: int, forget: bool = True) -> None:
        try:
            if self.scheduler.get_job(f"{JOB_PREFIX}{jid}"):
                self.scheduler.remove_job(f"{JOB_PREFIX}{jid}")
        except Exception as e:
            logger.warning("移除任务 %s 失败: %s", jid, e)
        if forget:
            self._sigs.pop(jid, None)

    def _refresh_next_run(self, db: Session, rows, desired) -> None:
        now = datetime.now().astimezone()
        for job in rows:
            nxt = None
            if job.id in desired and job.id in self._sigs:
                try:
                    t = schedule_util.build_trigger(job).get_next_fire_time(None, now)
                    nxt = t.astimezone().replace(tzinfo=None) if t else None
                except Exception:
                    nxt = None
            if job.next_run_at != nxt:
                job.next_run_at = nxt
        db.commit()

    # ───────── 触发与执行 ─────────

    def _fire(self, job_id: int) -> None:
        """APScheduler 到点回调：落一条 pending 记录并交给执行线程池。"""
        db = self.session_factory()
        try:
            job = db.get(ScheduledJob, job_id)
            if job is None or not job.enabled:
                return
            run = ex.create_run(db, job, job.trigger_type)
            run_id = run.run_id
        finally:
            db.close()
        self._submit(run_id)

    def _submit(self, run_id: str, external: Optional[Callable[[], object]] = None) -> None:
        with self._lock:
            if run_id in self._inflight:
                return
            self._inflight.add(run_id)

        def _work() -> None:
            try:
                if external is not None:
                    ex.execute_external(run_id, external, self.session_factory)
                else:
                    ex.execute_run(run_id, self.session_factory, self.project_root, self.poll_interval)
            except Exception:
                logger.exception("执行 run_id=%s 异常", run_id)
            finally:
                with self._lock:
                    self._inflight.discard(run_id)

        self._pool.submit(_work)

    def poll_commands(self) -> int:
        """拉取本节点 pending 的手动触发记录并提交执行，返回本次新提交数。"""
        db = self.session_factory()
        submitted = 0
        try:
            runs = (
                db.query(ScheduledJobRun)
                .filter(ScheduledJobRun.owner_node == self.node_code,
                        ScheduledJobRun.status == "pending",
                        ScheduledJobRun.trigger_source == "manual")
                .order_by(ScheduledJobRun.created_at)
                .all()
            )
            for r in runs:
                with self._lock:
                    if r.run_id in self._inflight:
                        continue
                job = db.get(ScheduledJob, r.job_id)
                runner_fn = None
                if job is not None and job.handler_type == "readonly" and self.external_runner:
                    runner_fn = self.external_runner(job.job_key)
                self._submit(r.run_id, runner_fn)
                submitted += 1
        finally:
            db.close()
        return submitted

    def wait_idle(self, timeout: float = 30) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            with self._lock:
                if not self._inflight:
                    return True
            time.sleep(0.05)
        return False

    # ───────── 安装到调度器 ─────────

    def _meta(self) -> Dict[str, object]:
        with self._lock:
            running = len(self._inflight)
        return {"registered_jobs": len(self._sigs), "running": running}

    def install(self) -> None:
        """注册 15s 热同步 / 3s 指令轮询 / 30s 心跳三个内部任务，并立即执行一次。"""
        def _safe(fn: Callable, label: str) -> Callable[[], None]:
            def _w() -> None:
                try:
                    fn()
                except Exception:
                    logger.exception("job_manager %s 异常", label)
            return _w

        sync, poll = _safe(self.sync_jobs, "sync"), _safe(self.poll_commands, "poll")
        beat = _safe(lambda: heartbeat.beat(self.node_code, self.session_factory, self._meta()), "heartbeat")
        for fn, secs, jid in ((sync, SYNC_INTERVAL, "job_manager_sync"),
                              (poll, POLL_INTERVAL, "job_manager_poll"),
                              (beat, heartbeat.HEARTBEAT_INTERVAL, "job_manager_heartbeat")):
            self.scheduler.add_job(fn, "interval", seconds=secs, id=jid, replace_existing=True,
                                   max_instances=1, coalesce=True)
        sync()
        beat()
        logger.info("job_manager 已安装到节点 %s（已注册 %s 个任务）", self.node_code, len(self._sigs))


# ───────── notify 进程：推送时间点同步为外部任务行 ─────────


def sync_external_push_jobs(db: Session, push_times: Iterable[str], weekend: bool = False) -> None:
    """把 user_push_configs 中的推送时间点镜像为 push_job_HHMM 外部任务行（只读展示）。"""
    from apscheduler.triggers.cron import CronTrigger

    dow = "*" if weekend else "mon-fri"
    wanted: Dict[str, Tuple[int, int]] = {}
    for t in push_times:
        try:
            h, m = (int(x) for x in str(t).split(":"))
        except ValueError:
            continue
        wanted[f"push_job_{h:02d}{m:02d}"] = (h, m)
    existing = {j.job_key: j for j in db.query(ScheduledJob).filter(ScheduledJob.job_key.like("push_job_%")).all()}
    now = datetime.now().astimezone()
    for key, (h, m) in wanted.items():
        cron = {"day_of_week": dow, "hour": h, "minute": m}
        nxt = CronTrigger(timezone="Asia/Shanghai", **cron).get_next_fire_time(None, now)
        nxt = nxt.astimezone().replace(tzinfo=None) if nxt else None
        job = existing.get(key)
        if job is None:
            job = ScheduledJob(
                job_key=key, name=f"推送任务 {h:02d}:{m:02d}", category="notify",
                owner_node=NODE_NOTIFY, job_mode="external_sync", handler_type="readonly",
                trigger_type="cron", is_builtin=False, execution_mode="thread", timeout_seconds=0,
                description="由「推送配置」页的推送时间点生成；时间点在推送配置页维护",
            )
            db.add(job)
        job.cron_expr, job.next_run_at, job.enabled = cron, nxt, True
    for key, job in existing.items():
        if key not in wanted:
            db.delete(job)
    db.commit()


def start_core_job_manager(scheduler) -> "JobSyncer":
    """core 进程启动入口：建表 → seed → 收口残留 running → 安装热同步。失败直接抛出。"""
    from backend_core.database.db import SessionLocal
    from backend_core.job_manager.seed import ensure_tables_and_seed

    ensure_tables_and_seed()
    db = SessionLocal()
    try:
        n = ex.recover_stale_running(db, NODE_CORE)
        if n:
            logger.warning("已收口 %s 条上次中断的 running 记录", n)
    finally:
        db.close()
    syncer = JobSyncer(scheduler, NODE_CORE)
    syncer.install()
    return syncer
