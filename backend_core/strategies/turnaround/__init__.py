# -*- coding: utf-8 -*-
"""困境反转（Turnaround）独立策略包。

与 SMC / CSB / URT / DBLB 等现有策略完全解耦：
- config.py: 参数与信号阶段常量
- fundamental_filter.py: 硬排雷 + 基本面造血能力/拐点评估
- wyckoff_smc_detector.py: 威科夫量价 + SMC 结构（Spring/CHoCH/OB）+ 近似筹码收敛
- data_loader.py: 只读本地数据库加载与点时前复权
- screener.py: 四层漏斗编排、打分、排序与可解释报告
"""

from .config import (
    DEFAULT_TURNAROUND_CONFIG,
    SIGNAL_CHOCH_CONFIRM,
    SIGNAL_OB_RETEST,
    SIGNAL_SPRING,
    SIGNAL_STAGE_LABELS_ZH,
    SIGNAL_WATCH,
    STRATEGY_CODE,
    merge_turnaround_config,
    signal_stage_label_zh,
)
from .fundamental_filter import evaluate_turnaround_fundamentals
from .screener import TurnaroundScreener, run_turnaround_screen
from .wyckoff_smc_detector import detect_wyckoff_smc_structure

__all__ = [
    "DEFAULT_TURNAROUND_CONFIG",
    "SIGNAL_CHOCH_CONFIRM",
    "SIGNAL_OB_RETEST",
    "SIGNAL_SPRING",
    "SIGNAL_STAGE_LABELS_ZH",
    "SIGNAL_WATCH",
    "STRATEGY_CODE",
    "TurnaroundScreener",
    "detect_wyckoff_smc_structure",
    "evaluate_turnaround_fundamentals",
    "merge_turnaround_config",
    "run_turnaround_screen",
    "signal_stage_label_zh",
]
