"""任务执行器：互斥/休市/并发判定、子进程或线程执行、强制终止、超时、收口。"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from backend_core.job_manager import schedule_util, whitelist
from backend_core.models.scheduled_job import ScheduledJob, ScheduledJobRun

logger = logging.getLogger(__name__)

LOG_TAIL_MAX = 32 * 1024
LOG_FLUSH_INTERVAL = 5.0
KILL_GRACE_SECONDS = 5.0
PROJECT_ROOT = Path(__file__).resolve().parents[2]
TERMINAL = ("completed", "failed", "cancelled", "timeout", "skipped")


# ───────────────────────── 运行记录 ─────────────────────────


def create_run(
    db,
    job: ScheduledJob,
    trigger_source: str,
    override_params: Optional[Dict[str, Any]] = None,
    status: str = "pending",
) -> ScheduledJobRun:
    params = dict(job.params or {})
    params.update(override_params or {})
    run = ScheduledJobRun(
        run_id=uuid.uuid4().hex,
        job_id=job.id,
        job_key=job.job_key,
        job_name=job.name,
        owner_node=job.owner_node,
        trigger_source=trigger_source,
        status=status,
        params_snapshot=params,
        created_at=datetime.now(),
        started_at=datetime.now() if status == "running" else None,
    )
    db.add(run)
    db.commit()
    return run


def claim_run(db, run_id: str) -> bool:
    """原子抢占：仅 pending → running 成功一次。"""
    n = (
        db.query(ScheduledJobRun)
        .filter(ScheduledJobRun.run_id == run_id, ScheduledJobRun.status == "pending")
        .update({"status": "running", "started_at": datetime.now()}, synchronize_session=False)
    )
    db.commit()
    return n == 1


def recover_stale_running(db, node_code: str) -> int:
    """节点启动时收口本节点残留的 running 记录（不触发告警）。"""
    now = datetime.now()
    rows = (
        db.query(ScheduledJobRun)
        .filter(ScheduledJobRun.owner_node == node_code, ScheduledJobRun.status == "running")
        .all()
    )
    for r in rows:
        r.status = "failed"
        r.error_message = "调度节点重启，任务中断"
        r.finished_at = now
        r.alert_sent = True
        job = db.get(ScheduledJob, r.job_id)
        if job is not None:
            job.last_status = "failed"
    db.commit()
    return len(rows)


# ───────────────────────── 进程控制 ─────────────────────────


def kill_process_tree(pid: int, grace: float = KILL_GRACE_SECONDS) -> None:
    """先温和终止，grace 秒后仍存活则强杀整棵进程树。"""
    try:
        import psutil
    except ImportError:  # pragma: no cover
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
        else:
            import signal

            os.killpg(os.getpgid(pid), signal.SIGKILL)
        return
    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    procs = parent.children(recursive=True) + [parent]
    for p in procs:
        try:
            p.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(procs, timeout=grace)
    for p in alive:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(alive, timeout=3)


class _TailBuffer:
    """线程安全的尾部日志缓冲，最多保留 LOG_TAIL_MAX 字节。"""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._lock = threading.Lock()

    def feed(self, chunk: bytes) -> None:
        with self._lock:
            self._buf += chunk
            if len(self._buf) > LOG_TAIL_MAX:
                del self._buf[: len(self._buf) - LOG_TAIL_MAX]

    def text(self) -> str:
        with self._lock:
            raw = bytes(self._buf)
        s = raw.decode("utf-8", errors="replace").lstrip("\ufffd")
        while len(s.encode("utf-8")) > LOG_TAIL_MAX:
            s = s[1:]
        return s


def _start_reader(proc: subprocess.Popen, buf: _TailBuffer) -> threading.Thread:
    def _read() -> None:
        stream = proc.stdout
        while stream is not None:
            chunk = stream.read1(8192) if hasattr(stream, "read1") else stream.read(8192)
            if not chunk:
                break
            buf.feed(chunk)

    t = threading.Thread(target=_read, daemon=True, name="job-log-reader")
    t.start()
    return t


# ───────────────────────── 跳过判定 ─────────────────────────


def _skip_reason(db, run: ScheduledJobRun, job: ScheduledJob) -> Optional[str]:
    if job.handler_type == "readonly":
        return "只读任务，不可由调度器执行"
    if run.trigger_source != "manual":
        skip, msg = schedule_util.should_skip_holiday(job.skip_on_holiday)
        if skip:
            return msg or "休市跳过"
    running = db.query(ScheduledJobRun).filter(
        ScheduledJobRun.status == "running", ScheduledJobRun.run_id != run.run_id
    )
    same_job = running.filter(ScheduledJobRun.job_id == job.id).count()
    if same_job >= max(1, job.max_instances or 1):
        return f"已达最大并发实例数 {job.max_instances or 1}，跳过"
    if job.mutex_key:
        clash = (
            running.join(ScheduledJob, ScheduledJob.id == ScheduledJobRun.job_id)
            .filter(ScheduledJob.mutex_key == job.mutex_key)
            .count()
        )
        if clash:
            return f"互斥键 {job.mutex_key} 下已有任务运行，跳过"
        if job.mutex_key == "collection_global" and _workflow_running(db):
            return "采集流程正在运行（互斥键 collection_global），跳过"
    return None


def _workflow_running(db) -> bool:
    try:
        from backend_core.models.collection_workflow import CollectionWorkflowRun

        return (
            db.query(CollectionWorkflowRun.run_id)
            .filter(CollectionWorkflowRun.status.in_(("pending", "running")))
            .first()
            is not None
        )
    except Exception as e:  # 表缺失等：不阻断任务
        db.rollback()
        logger.warning("查询采集流程运行状态失败，忽略互斥: %s", e)
        return False


# ───────────────────────── 执行 ─────────────────────────


def _supervise(
    db,
    run_id: str,
    is_done: Callable[[], bool],
    on_stop: Callable[[], None],
    flush: Callable[[], None],
    timeout: int,
    poll_interval: float,
) -> str:
    """监控执行：返回 done / cancelled / timeout。"""
    start = last_db = last_flush = time.time()
    tick = min(0.5, poll_interval)
    while True:
        if is_done():
            return "done"
        now = time.time()
        if timeout and now - start > timeout:
            on_stop()
            return "timeout"
        if now - last_db >= poll_interval:
            last_db = now
            db.rollback()  # 结束事务，读到其他连接已提交的 cancel_requested
            flag = db.query(ScheduledJobRun.cancel_requested).filter(
                ScheduledJobRun.run_id == run_id
            ).scalar()
            db.rollback()
            if flag:
                on_stop()
                return "cancelled"
        if now - last_flush >= LOG_FLUSH_INTERVAL:
            last_flush = now
            flush()
        time.sleep(tick)


def _build_env(root: Path) -> Dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONPATH"] = str(root) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def _exec_subprocess(db, run, job, root: Path, poll_interval: float):
    params = dict(run.params_snapshot or {})
    if job.handler_type == "script":
        cmd = whitelist.build_script_command(
            job.handler_target, params.get("args") or [], sys.executable, root
        )
    else:
        cmd = [sys.executable, "-m", "backend_core.job_manager.runner", "--run-id", run.run_id]
    kwargs: Dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(
        cmd, cwd=str(root), env=_build_env(root), shell=False,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kwargs,
    )
    run.worker_pid = proc.pid
    db.commit()
    buf = _TailBuffer()
    reader = _start_reader(proc, buf)

    def _flush() -> None:
        run.log_tail = buf.text()
        db.commit()

    outcome = _supervise(
        db, run.run_id, lambda: proc.poll() is not None,
        lambda: kill_process_tree(proc.pid), _flush, job.timeout_seconds or 0, poll_interval,
    )
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        kill_process_tree(proc.pid, grace=0)
    reader.join(timeout=5)
    return outcome, proc.returncode, buf.text(), None


def _exec_thread(db, run, job, poll_interval: float):
    from backend_core.job_manager.runner import invoke_builtin

    holder: Dict[str, Any] = {}

    def _target() -> None:
        try:
            holder["summary"] = invoke_builtin(job.handler_target, dict(run.params_snapshot or {}))
        except BaseException:  # noqa: BLE001
            holder["error"] = traceback.format_exc()

    t = threading.Thread(target=_target, daemon=True, name=f"job-{job.job_key}")
    t.start()
    outcome = _supervise(
        db, run.run_id, lambda: not t.is_alive(), lambda: None, lambda: None,
        job.timeout_seconds or 0, poll_interval,
    )
    err = holder.get("error")
    rc = 1 if err else 0
    return outcome, rc, err or "", holder.get("summary")


def _finish(db, run, job, status: str, *, error=None, summary=None, log_tail=None) -> str:
    now = datetime.now()
    run.status = status
    run.finished_at = now
    if run.started_at:
        run.duration_ms = int((now - run.started_at).total_seconds() * 1000)
    if error:
        run.error_message = error[:4000]
    if summary and not run.summary:
        run.summary = summary[:4000]
    if log_tail is not None:
        run.log_tail = log_tail
    if job is not None and status != "skipped":
        job.last_run_at = run.started_at or now
        job.last_status = status
        job.last_duration_ms = run.duration_ms
    db.commit()
    return status


def execute_run(
    run_id: str,
    session_factory: Optional[Callable] = None,
    project_root: Optional[Path] = None,
    poll_interval: float = 3.0,
) -> str:
    """抢占并执行一条 pending 记录，返回终态（未抢到则返回当前状态）。"""
    if session_factory is None:
        from backend_core.database.db import SessionLocal as session_factory
    root = Path(project_root or PROJECT_ROOT)
    db = session_factory()
    try:
        if not claim_run(db, run_id):
            cur = db.get(ScheduledJobRun, run_id)
            return cur.status if cur else "missing"
        run = db.get(ScheduledJobRun, run_id)
        job = db.get(ScheduledJob, run.job_id)
        if job is None:
            return _finish(db, run, None, "failed", error="任务定义已被删除")
        reason = _skip_reason(db, run, job)
        if reason:
            return _finish(db, run, job, "skipped", summary=reason)
        try:
            if job.execution_mode == "thread" and job.handler_type == "builtin":
                outcome, rc, log, summary = _exec_thread(db, run, job, poll_interval)
            else:
                outcome, rc, log, summary = _exec_subprocess(db, run, job, root, poll_interval)
        except Exception as e:  # 命令构造/启动失败（如白名单校验不通过）
            logger.exception("任务启动失败 run_id=%s", run_id)
            db.rollback()
            status = _finish(db, run, job, "failed", error=f"启动失败: {e}")
            _alert(db, run, job)
            return status
        db.refresh(run)  # 取回子进程 runner 写入的 summary
        if outcome == "cancelled":
            status = _finish(db, run, job, "cancelled", error="已被管理员强制终止", log_tail=log or None)
        elif outcome == "timeout":
            status = _finish(db, run, job, "timeout", error=f"执行超时（超过 {job.timeout_seconds} 秒），已强制终止",
                             log_tail=log or None)
        elif rc == 0:
            status = _finish(db, run, job, "completed", summary=summary or "执行完成", log_tail=log or None)
        else:
            last = next((ln for ln in reversed((log or "").splitlines()) if ln.strip()), "")
            status = _finish(db, run, job, "failed",
                             error=f"进程退出码 {rc}" + (f"：{last}" if last else ""),
                             log_tail=log or None)
        if status in ("failed", "timeout"):
            _alert(db, run, job)
        return status
    finally:
        db.close()


def execute_external(
    run_id: str,
    fn: Callable[[], Any],
    session_factory: Optional[Callable] = None,
) -> str:
    """执行由所属进程提供的外部可调用对象（如 notify 的推送），无子进程/强杀。"""
    if session_factory is None:
        from backend_core.database.db import SessionLocal as session_factory
    db = session_factory()
    try:
        if not claim_run(db, run_id):
            cur = db.get(ScheduledJobRun, run_id)
            return cur.status if cur else "missing"
        run = db.get(ScheduledJobRun, run_id)
        job = db.get(ScheduledJob, run.job_id)
        try:
            result = fn()
        except Exception:
            err = traceback.format_exc()
            status = _finish(db, run, job, "failed", error=err[-2000:])
            _alert(db, run, job)
            return status
        return _finish(db, run, job, "completed", summary="" if result is None else str(result)[:2000] or "执行完成")
    finally:
        db.close()


def _alert(db, run, job) -> None:
    try:
        from backend_core.job_manager.alert import send_failure_alert

        send_failure_alert(db, run, job)
    except Exception as e:
        logger.warning("发送失败告警出错（已忽略）: %s", e)
