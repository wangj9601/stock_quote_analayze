# -*- coding: utf-8 -*-
"""L2 分批止盈积木（Scaling Out）：TP1 / 阻力位 / 2R 减仓锁利，余仓抬保本转移动跟踪。"""

from __future__ import annotations

from typing import Optional

from ..types import ExitDecision, PositionState


def evaluate_partial_take_profit(
    pos: PositionState,
    *,
    bar_high: float,
    target_price: Optional[float],
    partial_ratio: float = 0.50,
    move_stop_to_breakeven: bool = True,
    breakeven_lock_pct: float = 0.0,
    reason: str = "tp1_partial",
    signal_type: Optional[str] = None,
) -> ExitDecision:
    """判定是否触发首目标分批止盈：

    - 仅在尚未分批（``len(pos.legs) == 0``）且 ``bar_high >= target_price`` 时触发；
    - 触发后自动将余仓 ``pos.stop_price`` 抬升至保本（或 ``entry_price * (1 + lock_pct)``）；
    - 返回 ``ExitDecision(action="partial", fraction=partial_ratio, price=target_price)``。
    """
    if target_price is None or float(target_price) <= 0:
        return ExitDecision(action="hold")
    if pos.legs or pos.remaining_fraction <= 1e-9:
        return ExitDecision(action="hold")
    ratio = min(1.0, max(0.0, float(partial_ratio or 0.0)))
    if ratio <= 0.0:
        return ExitDecision(action="hold")
    if float(bar_high) < float(target_price):
        return ExitDecision(action="hold")

    if move_stop_to_breakeven and pos.entry_price > 0:
        be_px = float(pos.entry_price) * (1.0 + max(0.0, float(breakeven_lock_pct or 0.0)))
        if pos.stop_price is None or be_px > float(pos.stop_price):
            pos.stop_price = be_px

    action = "full" if ratio >= 0.999 else "partial"
    return ExitDecision(
        action=action,
        reason=reason,
        price=float(target_price),
        fraction=ratio,
        signal_type=signal_type,
    )
