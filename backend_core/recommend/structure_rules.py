"""结构资金四条思路的纯规则。

不读库。生成器把行情、事件和板块信号收成行，再交给这里筛选、降级和截断。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

IDEA_ROTATION = "rotation_repair"
IDEA_TURN = "structure_turn"
IDEA_PULLBACK = "trend_pullback"
IDEA_WEEKLY = "weekly_hold"

IDEA_NAMES = {
    IDEA_ROTATION: "轮动修复",
    IDEA_TURN: "结构转折",
    IDEA_PULLBACK: "主升回踩",
    IDEA_WEEKLY: "周线承接",
}

SHORT_IDEAS = frozenset({IDEA_ROTATION, IDEA_TURN})
MEDIUM_IDEAS = frozenset({IDEA_PULLBACK, IDEA_WEEKLY})

BULL_EVENT_KEYS = frozenset({"choch_bullish", "bos_bullish"})
BLOCKED_FLOW_KEYS = frozenset({"ebb_exit", "bleeding"})

TOP_EXECUTABLE = 8
TOP_WATCH = 8
RS_REPAIR_MIN = 50
RS_PULLBACK_MIN = 80


def price_in_band(close: Any, low: Any, high: Any) -> bool:
    try:
        px = float(close)
        lo = float(low)
        hi = float(high)
    except (TypeError, ValueError):
        return False
    if lo > hi:
        lo, hi = hi, lo
    return lo <= px <= hi


def zone_from_levels(
    close: Any,
    ob_dir: Any,
    ob_low: Any,
    ob_high: Any,
    fvg_dir: Any,
    fvg_low: Any,
    fvg_high: Any,
) -> Optional[Dict[str, Any]]:
    """看涨订单块优先，其次看涨未回补缺口。"""
    if str(ob_dir or "") == "bullish" and price_in_band(close, ob_low, ob_high):
        lo, hi = _ordered(ob_low, ob_high)
        return {"low": lo, "high": hi, "source": "smc_ob", "stop": round(lo * 0.99, 4)}
    if str(fvg_dir or "") == "bullish" and price_in_band(close, fvg_low, fvg_high):
        lo, hi = _ordered(fvg_low, fvg_high)
        return {"low": lo, "high": hi, "source": "smc_fvg", "stop": round(lo * 0.99, 4)}
    return None


def _ordered(low: Any, high: Any) -> Tuple[float, float]:
    lo = float(low)
    hi = float(high)
    if lo > hi:
        lo, hi = hi, lo
    return round(lo, 4), round(hi, 4)


def rs_gate(idea_key: str, rating: Any) -> str:
    """keep / drop / watch_only。"""
    if idea_key == IDEA_ROTATION:
        if rating is None:
            return "keep"
        try:
            return "drop" if float(rating) < RS_REPAIR_MIN else "keep"
        except (TypeError, ValueError):
            return "keep"
    if idea_key == IDEA_PULLBACK:
        if rating is None:
            return "watch_only"
        try:
            return "keep" if float(rating) >= RS_PULLBACK_MIN else "drop"
        except (TypeError, ValueError):
            return "watch_only"
    return "keep"


def _watch(action: str, reasons: List[str], reason: str) -> str:
    reasons.append(reason)
    return "watch" if action == "buy" else action


def screen_row(idea_key: str, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """返回带初步 action 的行。不符合思路则 None。"""
    gate = rs_gate(idea_key, row.get("rs_rating"))
    if gate == "drop":
        return None
    reasons: List[str] = []
    action = "buy"
    if gate == "watch_only":
        action = "watch"
        reasons.append("rs_missing")

    signal_key = str(row.get("signal_key") or "")
    event_key = str(row.get("event_key") or "")
    role = str(row.get("role") or "")
    close = row.get("compare_close")

    if idea_key == IDEA_ROTATION:
        if signal_key not in ("improve_bid", "left_ambush"):
            return None
        qualified = role in ("leader", "mid") or event_key in BULL_EVENT_KEYS
        if not qualified:
            return None
        if signal_key == "left_ambush":
            action = "watch"
            reasons.append("left_ambush")
        zone = zone_from_levels(
            close,
            row.get("ob_dir"),
            row.get("ob_low"),
            row.get("ob_high"),
            row.get("fvg_dir"),
            row.get("fvg_low"),
            row.get("fvg_high"),
        )
        if zone is None:
            action = _watch(action, reasons, "away_from_zone")
    elif idea_key == IDEA_TURN:
        if event_key != "choch_bullish":
            return None
        if signal_key in BLOCKED_FLOW_KEYS:
            return None
        level = row.get("level")
        try:
            held = close is not None and level is not None and float(close) >= float(level)
        except (TypeError, ValueError):
            held = False
        if not held:
            return None
        zone = zone_from_levels(
            close,
            row.get("ob_dir"),
            row.get("ob_low"),
            row.get("ob_high"),
            row.get("fvg_dir"),
            row.get("fvg_low"),
            row.get("fvg_high"),
        )
        if zone is None and level is not None:
            try:
                lv = float(level)
                zone = {
                    "low": round(lv, 4),
                    "high": round(float(close), 4),
                    "source": "smc_level",
                    "stop": round(lv * 0.99, 4),
                }
            except (TypeError, ValueError):
                zone = None
    elif idea_key == IDEA_PULLBACK:
        if signal_key != "main_uptrend":
            return None
        if event_key not in BULL_EVENT_KEYS:
            return None
        zone = zone_from_levels(
            close,
            row.get("ob_dir"),
            row.get("ob_low"),
            row.get("ob_high"),
            row.get("fvg_dir"),
            row.get("fvg_low"),
            row.get("fvg_high"),
        )
        if zone is None:
            action = _watch(action, reasons, "away_from_zone")
    elif idea_key == IDEA_WEEKLY:
        weekly_key = str(row.get("weekly_event_key") or "")
        if weekly_key not in BULL_EVENT_KEYS:
            return None
        zone = zone_from_levels(
            close,
            row.get("ob_dir"),
            row.get("ob_low"),
            row.get("ob_high"),
            row.get("fvg_dir"),
            row.get("fvg_low"),
            row.get("fvg_high"),
        )
        if zone is None:
            zone = zone_from_levels(
                close,
                row.get("daily_ob_dir"),
                row.get("daily_ob_low"),
                row.get("daily_ob_high"),
                row.get("daily_fvg_dir"),
                row.get("daily_fvg_low"),
                row.get("daily_fvg_high"),
            )
        if zone is None:
            action = _watch(action, reasons, "away_from_zone")
        if row.get("daily_bearish"):
            action = _watch(action, reasons, "stock_smc_bear")
    else:
        return None

    if row.get("is_limit_up"):
        action = _watch(action, reasons, "limit_up")

    return {
        "action": action,
        "reasons": reasons,
        "zone": zone,
        "weekly_bear": bool(row.get("weekly_bear")),
    }


def apply_environment(
    idea_key: str,
    action: str,
    decision: Dict[str, Any],
    *,
    weekly_bear: bool = False,
) -> Tuple[str, List[str], Optional[str]]:
    """环境层降级。短线两条在「仅短线」时保留买入，中线两条改为观察。"""
    reasons = [str(r) for r in (decision.get("reasons") or []) if r]
    position: Optional[str] = None
    if decision.get("downgrade") and action == "buy":
        action = "watch"
    if decision.get("short_only"):
        if idea_key in MEDIUM_IDEAS and action == "buy":
            action = "watch"
            reasons.append("midlong_avoid_medium")
        elif idea_key in SHORT_IDEAS and action == "buy":
            position = "仅短线"
    if weekly_bear and idea_key == IDEA_TURN and action == "buy":
        position = "仅短线"
    return action, reasons, position


def cap_idea_items(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ordered = sorted(items, key=_sort_key)
    buys = [row for row in ordered if row.get("action") == "buy"][:TOP_EXECUTABLE]
    watches = [row for row in ordered if row.get("action") != "buy"][:TOP_WATCH]
    return buys + watches


def _sort_key(row: Dict[str, Any]) -> tuple:
    rating = row.get("rs_rating")
    try:
        rs_missing = rating is None
        rs_val = -float(rating) if rating is not None else 0.0
    except (TypeError, ValueError):
        rs_missing = True
        rs_val = 0.0
    role = {"leader": 0, "mid": 1}.get(str(row.get("role") or ""), 2)
    return (
        0 if row.get("action") == "buy" else 1,
        rs_missing,
        rs_val,
        role,
        str(row.get("code") or ""),
    )
