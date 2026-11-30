# -*- coding: utf-8 -*-
"""可选补齐：SMC 指数/板块工作流节点。

对应 alembic revision：0013_smc_events_index_board
优先使用: python scripts/db_migrate.py upgrade --yes
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

ALEMBIC_REVISION = "0013_smc_events_index_board"
logger = logging.getLogger(__name__)


def upgrade():
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(cfg, ALEMBIC_REVISION)
    logger.info("SMC index/board workflow nodes ready (alembic %s)", ALEMBIC_REVISION)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    upgrade()
