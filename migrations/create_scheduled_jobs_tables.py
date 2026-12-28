"""创建定时任务管理相关表（幂等）。

用法（项目根目录）：python migrations/create_scheduled_jobs_tables.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend_core.database.db import engine  # noqa: E402
from backend_core.models.scheduled_job import create_tables  # noqa: E402


def main() -> None:
    create_tables(engine)
    print("scheduler_nodes / scheduled_jobs / scheduled_job_runs 已就绪")


if __name__ == "__main__":
    main()
