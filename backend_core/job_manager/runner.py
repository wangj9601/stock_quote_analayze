"""任务子进程入口与内置处理器调用。

子进程用法：python -m backend_core.job_manager.runner --run-id <run_id>
"""

from __future__ import annotations

import argparse
import sys
import traceback
from typing import Any, Callable, Dict, Optional

from backend_core.job_manager.registry import resolve_callable


def invoke_builtin(handler_key: str, params: Optional[Dict[str, Any]]) -> str:
    """调用内置处理器，返回结果摘要文本（线程模式与 runner 共用）。"""
    fn = resolve_callable(handler_key)
    result = fn(**(params or {}))
    return "执行完成" if result is None else str(result)[:2000]


def run_job(run_id: str, session_factory: Optional[Callable] = None) -> int:
    """读取运行记录并执行；成功返回 0，失败返回 1。结果摘要写回 summary。"""
    from backend_core.models.scheduled_job import ScheduledJob, ScheduledJobRun

    if session_factory is None:
        from backend_core.database.db import SessionLocal as session_factory
    db = session_factory()
    try:
        run = db.get(ScheduledJobRun, run_id)
        if run is None:
            print(f"运行记录不存在: {run_id}", file=sys.stderr)
            return 1
        job = db.get(ScheduledJob, run.job_id)
        key, params = job.handler_target, dict(run.params_snapshot or {})
    finally:
        db.close()
    try:
        summary = invoke_builtin(key, params)
    except BaseException:  # noqa: BLE001 - 需要捕获 SystemExit 等并如实回写
        traceback.print_exc()
        return 1
    db = session_factory()
    try:
        run = db.get(ScheduledJobRun, run_id)
        if run is not None:
            run.summary = summary
            db.commit()
    finally:
        db.close()
    return 0


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="job_manager 子进程执行入口")
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)
    return run_job(args.run_id)


if __name__ == "__main__":
    sys.exit(main())
