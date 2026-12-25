# -*- coding: utf-8 -*-
"""CSB 纯函数指标（可单测）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence


def _f(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        x = float(v)
        if x != x:
            return None
        return x
    except (TypeError, ValueError):
        return None


def sma(values: Sequence[float], period: int) -> Optional[float]:
    if len(values) < period or period <= 0:
        return None
    chunk = list(values[-period:])
    if any(x is None or x <= 0 for x in chunk):
        return None
    return sum(chunk) / period


def sma_series(closes: Sequence[float], period: int) -> List[Optional[float]]:
    n = len(closes)
    if period <= 0:
        return [None] * n
    if n < period:
        return [None] * n
    # O(N) 滑动窗口（与逐点 sma(closes[:i+1], period) 严格等价：窗口内任一元素 None 或 <=0 则为 None）
    out: List[Optional[float]] = [None] * n
    window_sum = 0.0
    bad_count = 0
    vals: List[float] = [0.0] * n
    is_bad: List[bool] = [False] * n
    for i, x in enumerate(closes):
        if x is None or x <= 0:
            is_bad[i] = True
            bad_count += 1
        else:
            fx = float(x)
            vals[i] = fx
            window_sum += fx
        if i >= period:
            old_idx = i - period
            if is_bad[old_idx]:
                bad_count -= 1
            else:
                window_sum -= vals[old_idx]
        if i + 1 >= period and bad_count == 0:
            out[i] = window_sum / period
    return out


def slope_norm(values: Sequence[Optional[float]], lookback: int = 20) -> Optional[float]:
    """近 lookback 日斜率 / 均值（归一化）。"""
    seq = [v for v in values if v is not None]
    if len(seq) < lookback:
        return None
    chunk = seq[-lookback:]
    if not chunk or chunk[0] == 0:
        return None
    return (chunk[-1] - chunk[0]) / (len(chunk) - 1) / chunk[0] if len(chunk) > 1 else 0.0


def avg_turnover(bars: Sequence[Dict[str, Any]], lookback: int) -> Optional[float]:
    if len(bars) < lookback:
        return None
    vals = [_f(b.get("turnover_rate")) for b in bars[-lookback:]]
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    return sum(vals) / len(vals)


def avg_volume(bars: Sequence[Dict[str, Any]], lookback: int) -> Optional[float]:
    if len(bars) < lookback:
        return None
    vals = [_f(b.get("volume")) or 0.0 for b in bars[-lookback:]]
    if not vals or all(v <= 0 for v in vals):
        return None
    return sum(vals) / len(vals)


def bar_body_pct(bar: Dict[str, Any]) -> Optional[float]:
    o = _f(bar.get("open"))
    c = _f(bar.get("close"))
    if o is None or c is None or o <= 0:
        return None
    return (c - o) / o


def upper_shadow_ratio(bar: Dict[str, Any]) -> Optional[float]:
    o = _f(bar.get("open"))
    h = _f(bar.get("high"))
    c = _f(bar.get("close"))
    if o is None or h is None or c is None:
        return None
    body = abs(c - o)
    upper = h - max(o, c)
    if body <= 1e-9:
        return 0.0 if upper <= 0 else 999.0
    return upper / body
