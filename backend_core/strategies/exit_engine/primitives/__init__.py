# -*- coding: utf-8 -*-
"""L2 标准化通用出场积木库。"""

from .atr_stop import calc_atr_initial_stop, calc_chandelier_stop, calc_historical_atr
from .partial_tp import evaluate_partial_take_profit
from .regime_scaler import MarketRegime, resolve_market_regime, scale_exit_params_by_regime
from .time_manager import evaluate_time_stop, should_extend_horizon
from .trailing_protect import (
    resolve_tiered_drawdown_pct,
    step_r_multiple_protection,
    step_tiered_ratchet_stop,
)

__all__ = [
    "calc_historical_atr",
    "calc_atr_initial_stop",
    "calc_chandelier_stop",
    "evaluate_partial_take_profit",
    "MarketRegime",
    "resolve_market_regime",
    "scale_exit_params_by_regime",
    "evaluate_time_stop",
    "should_extend_horizon",
    "resolve_tiered_drawdown_pct",
    "step_r_multiple_protection",
    "step_tiered_ratchet_stop",
]
