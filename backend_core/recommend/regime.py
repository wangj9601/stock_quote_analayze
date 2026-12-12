"""场景 regime：range（蓄势）/ trend（主升）。"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from backend_core.recommend.config import (
    REGIME_TREND_SLOPE_MIN,
    strategy_priority_for_regime,
)


def classify_regime(
    *,
    market_slope_20: Optional[float],
    board_slope_20: Optional[float] = None,
) -> Dict[str, Any]:
    """用指数 20 日斜率划分 range / trend。斜率缺失为 unknown，不用板块斜率抬成主升。"""
    ref = None
    if market_slope_20 is not None:
        try:
            ref = float(market_slope_20)
        except (TypeError, ValueError):
            ref = None
    if ref is None:
        regime = "unknown"
        note = "指数斜率缺失 → unknown"
    elif ref >= float(REGIME_TREND_SLOPE_MIN):
        regime = "trend"
        note = f"指数20日斜率 {ref:.6f} ≥ {REGIME_TREND_SLOPE_MIN:g} → trend"
    else:
        regime = "range"
        note = f"指数20日斜率 {ref:.6f} → range"
    return {
        "regime": regime,
        "market_slope_20": market_slope_20,
        "board_slope_20": board_slope_20,
        "ref_slope": ref,
        "note": note,
    }


def regime_quality_weights(regime: str) -> Dict[str, float]:
    """质量加权：不删策略，仅倾斜 CSB/GMS。环境未知时各策略权重都是 1。"""
    if regime == "unknown":
        return {"gms": 1.0, "csb": 1.0, "urt": 1.0, "sbbr": 1.0, "rpe": 1.0, "zhab": 1.0}
    if regime == "trend":
        return {"gms": 1.25, "csb": 0.75, "urt": 1.0, "sbbr": 1.0, "rpe": 1.0, "zhab": 1.15}
    return {"csb": 1.25, "gms": 0.75, "urt": 1.0, "sbbr": 1.0, "rpe": 1.0, "zhab": 1.1}


def pick_primary_strategy(strategies: list, regime: str) -> Optional[str]:
    order = strategy_priority_for_regime(regime)
    for s in order:
        if s in (strategies or []):
            return s
    return (strategies or [None])[0]
