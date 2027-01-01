# -*- coding: utf-8 -*-
"""L1 统一 A 股执行与撮合规则：薄封装 backend_core/strategies/execution.py，避免造第二套涨跌停实现。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from backend_core.strategies.execution import (
    board_bucket,
    cap_loss_stop,
    cap_signals_by_board,
    gap_up_exceeds,
    limit_up_ratio as _base_limit_up_ratio,
    simulate_slot_book,
    stop_fill_price,
    target_fill_price,
    unfillable_limit_up as _base_unfillable_limit_up,
)

__all__ = [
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
]


def is_st_stock(name: Optional[str]) -> bool:
    """判断是否为 ST/*ST/退市整理标的。"""
    if not name:
        return False
    upper = str(name).upper().replace(" ", "")
    return ("ST" in upper) or ("退" in str(name))


def is_suspended_bar(bar: Optional[Dict[str, Any]]) -> bool:
    """判断当日是否为停牌 bar（按显式停牌标记或成交量<=0判定，避免仅凭 OHLC 相等误判）。"""
    if not bar:
        return True
    if bar.get("is_suspended") is True:
        return True
    if "volume" in bar and bar.get("volume") is not None:
        try:
            return float(bar["volume"]) <= 0.0
        except (TypeError, ValueError):
            return False
    return False


def resolve_limit_ratio(code: str, name: Optional[str] = None) -> float:
    """分板块涨跌幅上限（薄封装 execution.limit_up_ratio，补充 ST 5% 口径）。

    - 港股（<=5 位数字）：0.0（无涨跌停）
    - 主板 ST：0.05（创业板/科创板 ST 仍为 20%）
    - 创业板/科创板：0.20
    - 北交所：0.30
    - 沪深主板：0.10
    """
    base = _base_limit_up_ratio(code)
    if base <= 0:
        return 0.0
    if is_st_stock(name) and base <= 0.10 + 1e-9:
        return 0.05
    return base


def unfillable_limit_up(
    code: str,
    prev_close: Any,
    bar: Optional[Dict[str, Any]],
    name: Optional[str] = None,
) -> bool:
    """一字涨停无法买入（薄封装 execution.unfillable_limit_up，并兼容 ST 5%）。"""
    if not bar or prev_close is None:
        return False
    if not is_st_stock(name):
        return _base_unfillable_limit_up(code, prev_close, bar)
    ratio = resolve_limit_ratio(code, name)
    if ratio <= 0:
        return False
    try:
        prev = float(prev_close)
        op = float(bar.get("open"))
    except (TypeError, ValueError):
        return False
    if prev <= 0 or op <= 0:
        return False
    limit_px = prev * (1.0 + ratio)
    if op < limit_px * 0.998:
        return False
    try:
        lo = bar.get("low")
        if lo is None:
            return True
        return float(lo) >= op * 0.999
    except (TypeError, ValueError):
        return True


def unfillable_limit_down(
    code: str,
    prev_close: Any,
    bar: Optional[Dict[str, Any]],
    name: Optional[str] = None,
) -> bool:
    """分板块一字跌停无法卖出：开盘封死在跌停板且最高价未打开。

    港股（ratio == 0）始终返回 False；缺前收或开盘价时不拦截。
    """
    if not bar or prev_close is None:
        return False
    ratio = resolve_limit_ratio(code, name)
    if ratio <= 0:
        return False
    try:
        prev = float(prev_close)
        op = float(bar.get("open"))
    except (TypeError, ValueError):
        return False
    if prev <= 0 or op <= 0:
        return False
    limit_px = prev * (1.0 - ratio)
    # 留 0.2% 浮点/最小变动价位容差，与 unfillable_limit_up 对称
    if op > limit_px * 1.002:
        return False
    try:
        hi = bar.get("high")
        if hi is None:
            return True
        return float(hi) <= op * 1.001
    except (TypeError, ValueError):
        return True
