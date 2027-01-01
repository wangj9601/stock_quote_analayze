# -*- coding: utf-8 -*-
"""多策略统一出场执行与撮合底座（L1）。"""

from .cost_model import (
    calc_blended_legs_return,
    calc_roundtrip_net_return,
    effective_commission_rate,
    effective_stamp_duty_bps,
    effective_transfer_fee_bps,
)
from .execution_rules import (
    board_bucket,
    cap_loss_stop,
    cap_signals_by_board,
    gap_up_exceeds,
    is_st_stock,
    is_suspended_bar,
    resolve_limit_ratio,
    simulate_slot_book,
    stop_fill_price,
    target_fill_price,
    unfillable_limit_down,
    unfillable_limit_up,
)
from .portfolio_book import simulate_mtm_portfolio
from .qfq_gate import (
    QFQGateError,
    apply_qfq_to_bars,
    check_public_qfq_gate,
    load_adj_factors_batched,
)
from .runner import simulate_position_lifecycle
from .types import (
    DEFAULT_SURVIVORSHIP_BIAS_DISCLOSURE,
    CostConfig,
    ExitDecision,
    ExitLeg,
    PositionState,
    StopTrigger,
    TradeResult,
)

__all__ = [
    "DEFAULT_SURVIVORSHIP_BIAS_DISCLOSURE",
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
    "is_suspended_bar",
    "resolve_limit_ratio",
    "unfillable_limit_up",
    "unfillable_limit_down",
    "stop_fill_price",
    "target_fill_price",
    "simulate_slot_book",
    "effective_stamp_duty_bps",
    "effective_transfer_fee_bps",
    "effective_commission_rate",
    "calc_roundtrip_net_return",
    "calc_blended_legs_return",
    "simulate_mtm_portfolio",
    "simulate_position_lifecycle",
    "QFQGateError",
    "apply_qfq_to_bars",
    "check_public_qfq_gate",
    "load_adj_factors_batched",
]
