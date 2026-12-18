"""信号组装：catch_up / lead。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from .filters import trend_veto_ex


def detect_signal(
    *,
    z_score: Optional[float],
    sector_slope: Optional[float],
    structure_valid: bool,
    liquidity_ok: bool,
    config: Dict[str, Any],
    slope_r2: Optional[float] = None,
    slope_short: Optional[float] = None,
    quality_ok: bool = True,
) -> Dict[str, Any]:
    z_lead = float(config.get("z_lead", 2.0))
    z_catch = float(config.get("z_catch_up", -1.5))
    enable_veto = bool(config.get("enable_trend_veto", True))
    enable_lead_trade = bool(config.get("enable_lead_trade", False))

    veto_info = trend_veto_ex(
        enabled=enable_veto,
        slope_60=sector_slope,
        slope_r2=slope_r2,
        slope_short=slope_short,
        min_sector_slope_60=float(config.get("min_sector_slope_60", 0.0) or 0.0),
        min_sector_slope_r2=float(config.get("min_sector_slope_r2", 0.0) or 0.0),
        enable_short_slope_veto=bool(config.get("enable_short_slope_veto", False)),
        veto_on_missing_slope=bool(config.get("veto_on_missing_slope", False)),
    )
    veto = bool(veto_info.get("trend_veto"))

    signal_type = None
    entry_signal = False
    watch_only = False

    if z_score is None:
        return {
            "signal_type": None,
            "entry_signal": False,
            "watch_only": False,
            "trend_veto": veto,
            "reason": "no_z",
            "trend_veto_reason": veto_info.get("reason"),
        }

    z = float(z_score)
    if z <= z_catch:
        signal_type = "catch_up"
        if not veto and structure_valid and liquidity_ok and quality_ok:
            entry_signal = True
            reason = "catch_up_ok"
        else:
            reason = "catch_up_filtered"
            watch_only = True
    elif z >= z_lead:
        signal_type = "lead"
        if enable_lead_trade and not veto and structure_valid and liquidity_ok:
            entry_signal = True
            reason = "lead_trade_ok"
        else:
            watch_only = True
            reason = "lead_watch"
    else:
        reason = "in_band"

    return {
        "signal_type": signal_type,
        "entry_signal": entry_signal,
        "watch_only": watch_only,
        "trend_veto": veto,
        "reason": reason,
        "trend_veto_reason": veto_info.get("reason"),
    }
