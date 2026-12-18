"""观察/正式交易用的结构价位计划（禁止固定百分比止损）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .filters import structure_break


EXIT_HARD = "structure_break"
EXIT_HINTS = ("z_reversion_exit", "resistance_hit", "time_stop")
EXIT_ALL = (EXIT_HARD,) + EXIT_HINTS + ("horizon", "exit_blocked")


def build_structure_plan(
    *,
    entry_price: float,
    nearest_support: Optional[float],
    nearest_resistance: Optional[float],
) -> Dict[str, Any]:
    return {
        "entry_price": float(entry_price),
        "structure_support": nearest_support,
        "structure_resistance": nearest_resistance,
        "exit_rule": "structure_break",
        "hint_rules": list(EXIT_HINTS),
        "auto_close_on_hint": False,
        "note": "硬离场仅依据收盘跌破结构支撑；比价回归/阻力触及/时间为提示，不使用固定百分比止损",
    }


def evaluate_exit_hints(
    *,
    close: float,
    high: Optional[float] = None,
    structure_support: Optional[float] = None,
    structure_resistance: Optional[float] = None,
    entry_price: Optional[float] = None,
    z_score: Optional[float] = None,
    hold_days: Optional[int] = None,
    exit_rules: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """同一套离场枚举：硬止损 + 三类提示。缺持仓上下文时只判定 structure_break。"""
    rules = exit_rules or {}
    z_target = float(rules.get("z_reversion_target", 0.0))
    require_pnl = bool(rules.get("require_positive_pnl_for_z_exit", True))
    max_hold = int(rules.get("max_hold_days", 15) or 15)
    time_min_ret = float(rules.get("time_stop_min_return", 0.03))
    time_max_z = float(rules.get("time_stop_max_z", -1.0))

    breached = structure_break(close, structure_support)
    hints: List[str] = []
    pnl = None
    if entry_price is not None and float(entry_price) > 0:
        pnl = float(close) / float(entry_price) - 1.0

    if (
        entry_price is not None
        and z_score is not None
        and float(z_score) >= z_target
        and ((not require_pnl) or (pnl is not None and pnl > 0))
    ):
        hints.append("z_reversion_exit")

    res = structure_resistance
    px_high = float(high) if high is not None else float(close)
    if res is not None and float(res) > 0:
        band_lo = 0.98 * float(res)
        band_hi = 1.00 * float(res)
        if (band_lo <= px_high <= band_hi * 1.0000001) or (
            band_lo <= float(close) <= band_hi * 1.0000001
        ):
            hints.append("resistance_hit")

    if (
        hold_days is not None
        and int(hold_days) >= max_hold
        and pnl is not None
        and pnl <= time_min_ret
        and z_score is not None
        and float(z_score) <= time_max_z
    ):
        hints.append("time_stop")

    return {
        "structure_break": breached,
        "hard_exit": EXIT_HARD if breached else None,
        "exit_hints": hints,
        "pnl": pnl,
        "auto_close_on_hint": bool(rules.get("auto_close_on_hint", False)),
    }
