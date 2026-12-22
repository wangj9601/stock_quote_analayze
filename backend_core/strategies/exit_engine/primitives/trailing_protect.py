# -*- coding: utf-8 -*-
"""L2 阶梯与棘轮利润保护积木：R 倍数武装门槛、分档收紧回撤、只升不降棘轮。"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence


def step_r_multiple_protection(
    *,
    entry_price: float,
    initial_risk: float,
    running_high: float,
    current_stop: float,
    trail_pct: float = 0.08,
    trail_arm_r: float = 1.0,
    breakeven_trigger_r: float = 1.0,
    profit_lock_trigger_r: float = 2.0,
    profit_lock_r: float = 0.5,
    atr: Optional[float] = None,
    trail_atr_k: float = 0.0,
) -> Dict[str, Any]:
    """基于前序最高价更新下一交易日生效的 R 倍数移动止损线。

    核心改进：引入 ``trail_arm_r`` 武装门槛（默认 +1.0R），未达到武装门槛前不提前启用
    ``running_high * (1 - trail_pct)``，彻底解决未盈利即被盘中正常波动洗出的痛点。
    """
    stop_line = float(current_stop)
    mode = "initial"
    if entry_price <= 0 or initial_risk <= 0:
        return {"stop_price": stop_line, "mode": mode, "r_peak": 0.0, "trail_armed": False}

    r_peak = (float(running_high) - float(entry_price)) / float(initial_risk)
    if float(breakeven_trigger_r or 0) > 0 and r_peak >= float(breakeven_trigger_r):
        if entry_price > stop_line:
            stop_line = float(entry_price)
            mode = "breakeven"

    if float(profit_lock_trigger_r or 0) > 0 and r_peak >= float(profit_lock_trigger_r):
        lock_px = float(entry_price) + float(profit_lock_r or 0.0) * float(initial_risk)
        if lock_px > stop_line:
            stop_line = lock_px
            mode = "profit_lock"

    trail_armed = r_peak >= max(0.0, float(trail_arm_r or 0.0))
    if trail_armed:
        cands = []
        if float(trail_pct or 0.0) > 0:
            cands.append(float(running_high) * (1.0 - float(trail_pct)))
        if atr is not None and float(atr) > 0 and float(trail_atr_k or 0.0) > 0:
            cands.append(float(running_high) - float(trail_atr_k) * float(atr))
        if cands:
            best_trail = max(cands)
            if best_trail > stop_line:
                stop_line = best_trail
                mode = "trailing"

    return {
        "stop_price": stop_line,
        "mode": mode,
        "r_peak": round(r_peak, 4),
        "trail_armed": bool(trail_armed),
    }


def resolve_tiered_drawdown_pct(
    peak_gain: float,
    default_drawdown_pct: float = 0.05,
    tiers: Optional[Sequence[Dict[str, float]]] = None,
) -> float:
    """按浮盈档位动态收紧峰值回撤阈值（盈利越大回撤容忍越紧，融合 URT 分档设计）。"""
    if not tiers:
        return max(0.0, float(default_drawdown_pct))
    ordered = sorted(tiers, key=lambda x: float(x.get("min_gain", 0.0)), reverse=True)
    for item in ordered:
        if float(peak_gain) >= float(item.get("min_gain", 0.0)):
            return max(0.0, float(item.get("trail_pct", default_drawdown_pct)))
    return max(0.0, float(default_drawdown_pct))


def step_tiered_ratchet_stop(
    *,
    entry_price: float,
    running_high: float,
    current_stop: float,
    arm_gain_pct: float = 0.065,
    default_drawdown_pct: float = 0.05,
    tiers: Optional[Sequence[Dict[str, float]]] = None,
    ma_level: Optional[float] = None,
    swing_low: Optional[float] = None,
    last_close: Optional[float] = None,
) -> Dict[str, Any]:
    """融合 URT 分档回撤与 CSB 棘轮（只升不降）的通用利润保护。"""
    stop_line = float(current_stop)
    if entry_price <= 0:
        return {"stop_price": stop_line, "armed": False, "peak_gain": 0.0}
    peak_gain = float(running_high) / float(entry_price) - 1.0
    armed = peak_gain >= float(arm_gain_pct)
    if not armed:
        return {"stop_price": stop_line, "armed": False, "peak_gain": round(peak_gain, 4)}

    eff_dd = resolve_tiered_drawdown_pct(peak_gain, default_drawdown_pct, tiers)
    cands = [float(entry_price), float(running_high) * (1.0 - eff_dd)]
    for lvl in (ma_level, swing_low):
        if lvl is not None and float(lvl) > 0:
            if last_close is None or float(lvl) < float(last_close):
                cands.append(float(lvl))
    proposed = max(cands)
    if proposed > stop_line:
        stop_line = proposed
    return {
        "stop_price": stop_line,
        "armed": True,
        "peak_gain": round(peak_gain, 4),
        "effective_drawdown_pct": round(eff_dd, 4),
    }
