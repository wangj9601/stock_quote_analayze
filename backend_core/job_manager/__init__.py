"""定时任务与节点管理（job_manager）。"""

import os


def job_manager_enabled() -> bool:
    """JOB_MANAGER_ENABLED 总开关（默认开启）；置 false 回退到旧的硬编码定时注册。"""
    return (os.getenv("JOB_MANAGER_ENABLED") or "true").strip().lower() in ("1", "true", "yes", "y", "on")
