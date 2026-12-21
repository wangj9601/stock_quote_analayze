# -*- coding: utf-8 -*-
"""多策略统一出场执行与撮合底座（L1）。"""

from .cost_model import calc_blended_legs_return, calc_roundtrip_net_return, effective_stamp_duty_bps
from .execution_rules import (
    board_bucket,
    cap_loss_stop,
    cap_signals_by_board,
    gap_up_exceeds,
    is_st_stock,
    resolve_limit_ratio,
    simulate_slot_book,
    stop_fill_price,
    target_fill_price,
    unfillable_limit_down,
    unfillable_limit_up,
)
from .portfolio_book import simulate_mtm_portfolio
from .runner import simulate_position_lifecycle
from .types import CostConfig, ExitDecision, ExitLeg, PositionState, StopTrigger, TradeResult

__all__ = [
    "CostConfig",
    "ExitDecision",
    "ExitLeg",
    "PositionState",
    "StopTrigger",
    "TradeResult",
    "board_bucket",
    "cap_loss_stop",
    "cap_signals_by_board",
    "gap_up_exceeds",
    "is_st_stock",
    "resolve_limit_ratio",
    "unfillable_limit_up",
    "unfillable_limit_down",
    "stop_fill_price",
    "target_fill_price",
    "simulate_slot_book",
    "effective_stamp_duty_bps",
    "calc_roundtrip_net_return",
    "calc_blended_legs_return",
    "simulate_mtm_portfolio",
    "simulate_position_lifecycle",
]
