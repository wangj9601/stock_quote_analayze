# -*- coding: utf-8 -*-
"""L2 双向时间管理积木：中途时间止损 + CSB 式浮盈延展持有期。"""

from __future__ import annotations

from typing import Optional, Sequence


def evaluate_time_stop(
    *,
    bars_held: int,
    entry_price: float,
    last_close: float,
    max_hold_without_progress: int = 15,
    min_gain_pct: float = 0.03,
    recent_closes: Optional[Sequence[float]] = None,
    consecutive_down_days: int = 0,
    down_streak_min_loss_pct: float = 0.04,
) -> Optional[str]:
    """中途时间止损判定（支持两种正交触发方式）：

    1. **滞涨时间止损**：持仓满 ``max_hold_without_progress`` 日且当前浮盈 <= ``min_gain_pct``；
    2. **连跌衰减止损**（复用 URT 口径）：连续下跌 ``consecutive_down_days`` 日且浮亏 >= ``down_streak_min_loss_pct``。
    """
    if entry_price <= 0:
        return None
    cur_gain = float(last_close) / float(entry_price) - 1.0

    if int(max_hold_without_progress or 0) > 0 and int(bars_held) >= int(max_hold_without_progress):
        if cur_gain <= float(min_gain_pct):
            return "time_stop"

    down_n = int(consecutive_down_days or 0)
    if down_n > 0 and recent_closes and len(recent_closes) >= down_n + 1:
        streak = 0
        for i in range(len(recent_closes) - 1, 0, -1):
            if float(recent_closes[i]) < float(recent_closes[i - 1]):
                streak += 1
            else:
                break
        if streak >= down_n and cur_gain <= -abs(float(down_streak_min_loss_pct or 0.0)):
            return "time_stop_down_streak"

    return None


def should_extend_horizon(
    *,
    bars_held: int,
    base_horizon_days: int,
    extend_horizon_days: int,
    entry_price: float,
    last_close: float,
    trail_armed: bool = False,
    extend_min_gain_pct: float = 0.03,
) -> bool:
    """CSB 式浮盈延展持有期：到达基础观察期时，若已武装跟踪或浮盈 >= 阈值则延展。"""
    if int(extend_horizon_days or 0) <= int(base_horizon_days or 0):
        return False
    if int(bars_held) != int(base_horizon_days):
        return False
    cur_gain = (float(last_close) / float(entry_price) - 1.0) if entry_price > 0 else 0.0
    return bool(trail_armed) or cur_gain >= float(extend_min_gain_pct)
