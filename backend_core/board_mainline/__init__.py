# -*- coding: utf-8 -*-
"""近期主线板块雷达（v2.0）包入口。"""

from .config import MODEL_VERSION, MainlineConfig
from .state_machine import StageInput, StageOutput, classify_board_stage
from .storage import (
    ensure_mainline_tables,
    load_top_mainlines,
    upsert_mainline_rows,
)
from .compute import compute_and_save_daily_mainline

__all__ = [
    "MODEL_VERSION",
    "MainlineConfig",
    "StageInput",
    "StageOutput",
    "classify_board_stage",
    "ensure_mainline_tables",
    "load_top_mainlines",
    "upsert_mainline_rows",
    "compute_and_save_daily_mainline",
]
