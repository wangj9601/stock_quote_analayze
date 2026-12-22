# -*- coding: utf-8 -*-
"""L2 波动率自适应止损积木：严格仅用入场前历史 K 线计算 ATR，严禁读未来 bar。"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def calc_historical_atr(
    prior_bars: Sequence[Dict[str, Any]],
    *,
    period: int = 14,
) -> Optional[float]:
    """基于入场前历史 K 线（时间正序，不含未来 K 线）计算简单移动 ATR。"""
    p = max(1, int(period or 14))
    if not prior_bars or len(prior_bars) < p + 1:
        return None
    tail = list(prior_bars[-(p + 1) :])
    trs = []
    for i in range(1, len(tail)):
        h = _f(tail[i].get("high"))
        l = _f(tail[i].get("low"))
        pc = _f(tail[i - 1].get("close"))
        if h is None or l is None or pc is None or pc <= 0:
            continue
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if not trs:
        return None
    return sum(trs) / float(len(trs))


def calc_atr_initial_stop(
    *,
    entry_price: float,
    atr: Optional[float],
    atr_k: float = 2.0,
    fallback_stop: Optional[float] = None,
    max_loss_pct: float = 0.08,
    min_loss_pct: float = 0.02,
) -> Optional[float]:
    """计算波动率自适应初始止损：在 [min_loss_pct, max_loss_pct] 安全带内应用 ATR 止损。"""
    if entry_price <= 0:
        return fallback_stop
    floor_px = float(entry_price) * (1.0 - max(0.0, float(max_loss_pct)))
    ceil_px = float(entry_price) * (1.0 - max(0.0, float(min_loss_pct)))
    if atr is None or float(atr) <= 0 or float(atr_k) <= 0:
        if fallback_stop is None:
            return floor_px
        return max(float(fallback_stop), floor_px)
    raw_atr_stop = float(entry_price) - float(atr_k) * float(atr)
    clamped = max(floor_px, min(ceil_px, raw_atr_stop))
    if fallback_stop is not None and 0 < float(fallback_stop) < float(entry_price):
        return max(float(fallback_stop), clamped)
    return clamped


def calc_chandelier_stop(
    *,
    running_high: float,
    atr: Optional[float],
    atr_k: float = 2.5,
) -> Optional[float]:
    """吊灯（Chandelier）移动跟踪止损：前序最高价 - k * ATR。"""
    if running_high <= 0 or atr is None or float(atr) <= 0 or float(atr_k) <= 0:
        return None
    val = float(running_high) - float(atr_k) * float(atr)
    return val if val > 0 else None
