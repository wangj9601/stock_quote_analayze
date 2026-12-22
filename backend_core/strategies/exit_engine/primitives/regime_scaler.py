# -*- coding: utf-8 -*-
"""L2 市场状态（Regime）动态出场参数调节器：牛市放宽跟踪让利润奔跑，熊市收紧止损与提前兑现。"""

from __future__ import annotations

from typing import Any, Dict, Literal, Sequence

MarketRegime = Literal["bull", "neutral", "bear"]


def resolve_market_regime(
    index_closes: Sequence[float],
    *,
    ma_fast: int = 20,
    ma_slow: int = 60,
) -> MarketRegime:
    """基于大盘指数收盘价相对快/慢均线位置判定市场状态（严格只使用历史收盘，无前视）。"""
    vals = [float(x) for x in (index_closes or []) if x is not None and float(x) > 0]
    if len(vals) < max(ma_fast, ma_slow):
        return "neutral"
    last = vals[-1]
    fast = sum(vals[-ma_fast:]) / float(ma_fast)
    slow = sum(vals[-ma_slow:]) / float(ma_slow)
    if last >= fast and fast >= slow:
        return "bull"
    if last < fast and last < slow:
        return "bear"
    return "neutral"


def scale_exit_params_by_regime(
    params: Dict[str, Any],
    regime: MarketRegime,
) -> Dict[str, Any]:
    """按市场状态对通用出场参数做保守缩放（不修改入参 dict）。"""
    out = dict(params or {})
    rg = str(regime or "neutral").strip().lower()
    out["market_regime"] = rg
    if rg == "bear":
        if "stop_loss_pct" in out and out["stop_loss_pct"] is not None:
            out["stop_loss_pct"] = min(float(out["stop_loss_pct"]), 0.05)
        if "trail_pct" in out and out["trail_pct"] is not None:
            out["trail_pct"] = min(float(out["trail_pct"]), 0.05)
        if "breakeven_trigger_r" in out and out["breakeven_trigger_r"] is not None:
            out["breakeven_trigger_r"] = min(float(out["breakeven_trigger_r"]), 0.8)
        if "partial_take_profit_r" in out and out["partial_take_profit_r"] is not None:
            out["partial_take_profit_r"] = min(float(out["partial_take_profit_r"]), 1.2)
        if "partial_take_ratio" in out and out["partial_take_ratio"] is not None:
            out["partial_take_ratio"] = max(float(out["partial_take_ratio"]), 0.5)
        if "time_stop_bars" in out and int(out["time_stop_bars"] or 0) > 0:
            out["time_stop_bars"] = min(int(out["time_stop_bars"]), 10)
    elif rg == "bull":
        if "trail_pct" in out and out["trail_pct"] is not None:
            out["trail_pct"] = max(float(out["trail_pct"]), 0.09)
        if "partial_take_profit_r" in out and out["partial_take_profit_r"] is not None:
            out["partial_take_profit_r"] = max(float(out["partial_take_profit_r"]), 2.0)
    return out
