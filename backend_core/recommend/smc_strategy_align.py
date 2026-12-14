"""URT、CSB、SBBR 与 SMC 价位对齐。GMS 仍走 gms_structure_align。

策略信号决定进不进清单。SMC 只改买区、止损和是否降为观察，不进打分。
突破类可以把止损收到更近的订单块或摆动高点；承接类不抬止损。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from backend_core.analysis.smc_price import combine_breakout_stop
from backend_core.recommend.context_layers import event_is_bearish
from backend_core.recommend.gms_structure_align import (
    apply_gms_structure_alignment,
    compare_close,
)
from backend_core.recommend.smc_sweep_align import (
    attach_sweep_to_evidence,
    join_sweep_summary,
)
from backend_core.recommend.structure_rules import BULL_EVENT_KEYS, assess_space, zone_from_levels


def _finalize_with_sweep(out: Dict[str, Any], pack: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """对齐结果附加近端看涨扫单证据与摘要，不改 action。"""
    sweep = None
    if isinstance(pack, dict):
        sweep = pack.get("recent_bull_sweep")
    out["evidence"] = attach_sweep_to_evidence(out.get("evidence"), sweep)
    if sweep:
        out["summary"] = join_sweep_summary(str(out.get("summary") or ""), sweep)
    return out


def _join(summary: str, clause: str) -> str:
    base = str(summary or "").strip().rstrip("；")
    bit = str(clause or "").strip()
    if not bit or bit in base:
        return base
    if not base:
        return bit
    return f"{base}；{bit}"


def _blank(action: str, summary: str, stop_zone: Any) -> Dict[str, Any]:
    return {
        "action": action,
        "summary": summary or "",
        "stop_zone": stop_zone if isinstance(stop_zone, dict) else None,
        "buy_zone": None,
        "reasons": [],
        "position_short": False,
        "evidence": {"tag": None},
    }


def _event_on(pack: Dict[str, Any], key: str) -> Optional[Dict[str, Any]]:
    event = pack.get(key)
    return event if isinstance(event, dict) else None


def _same_day_bear(pack: Dict[str, Any], asof: str) -> bool:
    latest = _event_on(pack, "latest_daily")
    if not latest or not event_is_bearish(latest):
        return False
    return str(latest.get("trade_date") or "")[:10] == str(asof or "")[:10]


def _zone_for(asof: str, close: Any, event: Optional[Dict[str, Any]], pack: Dict[str, Any]):
    if not event:
        return None
    factors = pack.get("factors") if isinstance(pack.get("factors"), dict) else {}
    px = compare_close(asof, quote_close=close, event=event, factors=factors)
    return zone_from_levels(
        px,
        event.get("ob_dir"),
        event.get("ob_low"),
        event.get("ob_high"),
        event.get("fvg_dir"),
        event.get("fvg_low"),
        event.get("fvg_high"),
    ), px


def _below_ob(asof: str, close: Any, event: Optional[Dict[str, Any]], pack: Dict[str, Any]) -> bool:
    if not event or str(event.get("ob_dir") or "") != "bullish" or event.get("ob_low") is None:
        return False
    located = _zone_for(asof, close, event, pack)
    if not located:
        return False
    _zone, px = located
    try:
        return float(px) < float(event["ob_low"])
    except (TypeError, ValueError):
        return False


def _room_watch(action: str, summary: str, close: Any, pack: Dict[str, Any]):
    space = assess_space({"raw_close": close, "prior_highs": list(pack.get("prior_highs") or [])})
    reasons = []
    if space.get("reason") == "room_tight":
        if action == "buy":
            action = "watch"
        reasons.append("room_tight")
        summary = _join(summary, "距前高不足5%，降为观察")
    return action, summary, reasons, space.get("room")


def _quote_band(
    asof: str,
    zone: Optional[Dict[str, Any]],
    event: Optional[Dict[str, Any]],
    pack: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """订单块或缺口换回今日未复权，才能和策略买区、均线比。"""
    from backend_core.recommend.gms_structure_align import _to_quote_price

    if not zone or not event:
        return None
    factors = pack.get("factors") if isinstance(pack.get("factors"), dict) else {}
    lo = _to_quote_price(asof, zone.get("low"), event, factors)
    hi = _to_quote_price(asof, zone.get("high"), event, factors)
    if lo is None or hi is None:
        return None
    if lo > hi:
        lo, hi = hi, lo
    return {"low": lo, "high": hi, "source": zone.get("source")}


def _tighten(
    stop_zone: Any,
    close: Any,
    event: Optional[Dict[str, Any]],
    asof: str,
    pack: Dict[str, Any],
) -> Any:
    from backend_core.recommend.gms_structure_align import _invalidation, _to_quote_price

    if not event:
        return stop_zone if isinstance(stop_zone, dict) else None
    raw, source = _invalidation(event)
    factors = pack.get("factors") if isinstance(pack.get("factors"), dict) else {}
    quote_stop = _to_quote_price(asof, raw, event, factors)
    existing = None
    if isinstance(stop_zone, dict):
        existing = stop_zone.get("price")
        if existing is None:
            existing = stop_zone.get("low")
    chosen = combine_breakout_stop(close, existing, quote_stop if quote_stop is not None else raw)
    if chosen is None:
        return stop_zone if isinstance(stop_zone, dict) else None
    try:
        old = float(existing) if existing is not None else None
    except (TypeError, ValueError):
        old = None
    if old is not None and chosen <= old + 1e-9:
        return stop_zone
    out = dict(stop_zone) if isinstance(stop_zone, dict) else {}
    out["price"] = chosen
    out["source"] = source or "smc_ob"
    out["label"] = "跌破看涨订单块下沿视为失效" if source != "smc_swing" else "跌回摆动高点下方视为失效"
    return out


def apply_urt_smc_alignment(
    *,
    action: str,
    summary: str,
    stop_zone: Any,
    close: Any,
    ma20: Any,
    pack: Optional[Dict[str, Any]],
    asof: str,
) -> Dict[str, Any]:
    """上升趋势：看涨 BOS 确认延续并可收紧止损；看跌结构改为观察。"""
    pack = pack or {}
    evidence: Dict[str, Any] = {"tag": None, "side": "breakout", "weekly_bear": False, "room": None}
    text = summary or ""
    zone = stop_zone if isinstance(stop_zone, dict) else None
    buy_zone = None
    reasons = []
    final = action
    recent = _event_on(pack, "recent_bull")
    weekly = _event_on(pack, "weekly")
    weekly_bear = event_is_bearish(weekly)
    evidence["weekly_bear"] = weekly_bear
    evidence["weekly_event_key"] = None if weekly is None else weekly.get("event_key")
    evidence["recent_bull_key"] = None if recent is None else recent.get("event_key")

    if _same_day_bear(pack, asof):
        if final == "buy":
            final = "watch"
        reasons.append("stock_smc_bear")
        text = _join(text, "当日结构看跌，与上升趋势相反，降为观察")
    elif _below_ob(asof, close, recent, pack):
        if final == "buy":
            final = "watch"
        reasons.append("below_bull_ob")
        text = _join(text, "收盘跌破看涨订单块，降为观察")
    elif recent and str(recent.get("event_key") or "") == "bos_bullish":
        evidence["tag"] = "urt_bos"
        text = _join(text, "趋势延续")
        zone = _tighten(zone, close, recent, asof, pack)
        held = _zone_for(asof, close, recent, pack)
        shown = _quote_band(asof, held[0], recent, pack) if held and held[0] else None
        if shown and _band_between_ma(shown, ma20, close):
            buy_zone = {
                "low": shown["low"],
                "high": shown["high"],
                "source": shown.get("source"),
                "label": "回踩看涨订单块或缺口",
            }
            text = _join(text, "买区改看订单块")
    elif recent and str(recent.get("event_key") or "") == "choch_bullish":
        evidence["tag"] = "urt_choch"
        text = _join(text, "结构转多")
        zone = _tighten(zone, close, recent, asof, pack)

    final, text, room_reasons, room = _room_watch(final, text, close, pack)
    reasons.extend(room_reasons)
    evidence["room"] = room
    position_short = bool(weekly_bear and final == "buy")
    if weekly_bear:
        text = _join(text, "周线看跌，仅短线")
    return _finalize_with_sweep(
        {
            "action": final,
            "summary": text,
            "stop_zone": zone,
            "buy_zone": buy_zone,
            "reasons": reasons,
            "position_short": position_short,
            "evidence": evidence,
        },
        pack,
    )


def _band_between_ma(zone: Dict[str, Any], ma20: Any, close: Any) -> bool:
    try:
        ma = float(ma20)
        px = float(close)
        lo = float(zone.get("low"))
    except (TypeError, ValueError):
        return False
    if px <= ma:
        return False
    return lo + 1e-9 >= ma


def _csb_kind(signal_type: Any) -> str:
    text = str(signal_type or "").upper()
    if "BREAKOUT" in text:
        return "breakout"
    if "PROBE" in text:
        return "probe"
    if "LPS" in text:
        return "lps"
    return ""


def apply_csb_smc_alignment(
    *,
    action: str,
    summary: str,
    stop_zone: Any,
    close: Any,
    signal_type: Any,
    channel_upper: Any,
    pack: Optional[Dict[str, Any]],
    asof: str,
) -> Dict[str, Any]:
    """通道仍决定买点。PROBE 不抬止损；BREAKOUT 只在摆动已破时收紧；LPS 守不住订单块则观察。"""
    pack = pack or {}
    kind = _csb_kind(signal_type)
    evidence: Dict[str, Any] = {
        "tag": None,
        "side": "breakout" if kind == "breakout" else "hold",
        "signal_kind": kind,
        "weekly_bear": False,
        "room": None,
    }
    text = summary or ""
    zone = stop_zone if isinstance(stop_zone, dict) else None
    buy_zone = None
    reasons = []
    final = action
    recent = _event_on(pack, "recent_bull")
    weekly = _event_on(pack, "weekly")
    weekly_bear = event_is_bearish(weekly)
    evidence["weekly_bear"] = weekly_bear
    evidence["weekly_event_key"] = None if weekly is None else weekly.get("event_key")
    evidence["recent_bull_key"] = None if recent is None else recent.get("event_key")
    bear = _same_day_bear(pack, asof)

    if kind == "probe":
        if bear:
            if final == "buy":
                final = "watch"
            reasons.append("stock_smc_bear")
            text = _join(text, "下轨试仓遇上看跌结构，降为观察")
        else:
            anchor = recent
            if anchor is None:
                latest = _event_on(pack, "latest_daily")
                if latest and str(latest.get("event_key") or "") in BULL_EVENT_KEYS:
                    anchor = latest
            held = _zone_for(asof, close, anchor, pack)
            shown = _quote_band(asof, held[0], anchor, pack) if held and held[0] and anchor else None
            if shown:
                evidence["tag"] = "csb_probe_ob"
                text = _join(text, "订单块承接")
                buy_zone = {
                    "low": shown["low"],
                    "high": shown["high"],
                    "source": shown.get("source"),
                    "label": "通道下轨与看涨订单块重合",
                }
    elif kind == "breakout":
        if bear:
            if final == "buy":
                final = "watch"
            reasons.append("stock_smc_bear")
            text = _join(text, "突破日看跌结构，按派发处理")
        elif recent and str(recent.get("event_key") or "") in BULL_EVENT_KEYS:
            evidence["tag"] = "csb_breakout"
            text = _join(text, "突破共振")
            zone = _tighten(zone, close, recent, asof, pack)
        else:
            evidence["tag"] = "csb_swing_open"
            text = _join(text, "摆动高点未破")
        final, text, room_reasons, room = _room_watch(final, text, close, pack)
        reasons.extend(room_reasons)
        evidence["room"] = room
    elif kind == "lps":
        if bear:
            if final == "buy":
                final = "watch"
            reasons.append("stock_smc_bear")
            text = _join(text, "回踩日看跌结构，降为观察")
        else:
            bos = recent if recent and str(recent.get("event_key") or "") == "bos_bullish" else None
            if bos is None:
                latest = _event_on(pack, "latest_daily")
                if latest and str(latest.get("event_key") or "") == "bos_bullish":
                    bos = latest
            above = _above(close, channel_upper)
            held = _zone_for(asof, close, bos, pack) if bos else None
            shown = _quote_band(asof, held[0], bos, pack) if held and held[0] and bos else None
            if bos and above and shown:
                evidence["tag"] = "csb_lps_ob"
                text = _join(text, "突破后回到看涨订单块")
                buy_zone = {
                    "low": shown["low"],
                    "high": shown["high"],
                    "source": shown.get("source"),
                    "label": "回踩看涨订单块，收盘仍在通道上轨之上",
                }
            elif bos and above and _below_ob(asof, close, bos, pack):
                if final == "buy":
                    final = "watch"
                reasons.append("csb_lps_below_ob")
                text = _join(text, "回踩未守住订单块，降为观察")

    position_short = bool(kind == "breakout" and weekly_bear and final == "buy" and not bear)
    if kind == "breakout" and weekly_bear:
        text = _join(text, "周线看跌，突破仅短线")
    return _finalize_with_sweep(
        {
            "action": final,
            "summary": text,
            "stop_zone": zone,
            "buy_zone": buy_zone,
            "reasons": reasons,
            "position_short": position_short,
            "evidence": evidence,
        },
        pack,
    )


def _still_above_defense(close: Any, defense_low: Any) -> bool:
    """收盘尚未跌破冻结支撑约 3% 时，只提示减仓。"""
    try:
        px = float(close)
        floor = float(defense_low)
    except (TypeError, ValueError):
        return False
    if floor <= 0:
        return False
    return px + 1e-9 >= floor * 0.97


def _above(close: Any, level: Any) -> bool:
    try:
        return float(close) + 1e-9 >= float(level)
    except (TypeError, ValueError):
        return False


def _overlaps(low: Any, high: Any, other_low: Any, other_high: Any) -> bool:
    try:
        a0 = float(low)
        a1 = float(high)
        b0 = float(other_low)
        b1 = float(other_high if other_high is not None else other_low)
    except (TypeError, ValueError):
        return False
    if a0 > a1:
        a0, a1 = a1, a0
    if b0 > b1:
        b0, b1 = b1, b0
    return a0 <= b1 and b0 <= a1


def apply_sbbr_smc_alignment(
    *,
    action: str,
    summary: str,
    stop_zone: Any,
    close: Any,
    defense_low: Any,
    defense_high: Any,
    box_support: Any,
    box_resistance: Any,
    pack: Optional[Dict[str, Any]],
    asof: str,
) -> Dict[str, Any]:
    """做底不把止损抬到订单块。结构转多只作标签；看跌转换提示减仓。"""
    pack = pack or {}
    evidence: Dict[str, Any] = {"tag": None, "side": "hold", "weekly_bear": False}
    text = summary or ""
    zone = stop_zone if isinstance(stop_zone, dict) else None
    buy_zone = None
    recent = _event_on(pack, "recent_bull")
    latest = _event_on(pack, "latest_daily")
    anchor = defense_low if defense_low is not None else box_support
    anchor_high = defense_high if defense_high is not None else box_resistance

    if recent and str(recent.get("event_key") or "") == "choch_bullish":
        evidence["tag"] = "sbbr_turn"
        text = _join(text, "箱体内结构转多")
    held_event = recent or (
        latest if latest and str(latest.get("event_key") or "") in BULL_EVENT_KEYS else None
    )
    held = _zone_for(asof, close, held_event, pack)
    shown = _quote_band(asof, held[0], held_event, pack) if held and held[0] and held_event else None
    if shown and _overlaps(shown.get("low"), shown.get("high"), anchor, anchor_high):
        evidence["tag"] = evidence["tag"] or "sbbr_ob"
        text = _join(text, "订单块与防守区重合")
        buy_zone = {
            "low": shown["low"],
            "high": shown["high"],
            "source": shown.get("source"),
            "label": "与冻结支撑重叠的看涨订单块",
        }
    if _same_day_bear(pack, asof) and _still_above_defense(close, anchor):
        evidence["tag"] = "sbbr_scale_out"
        text = _join(text, "看跌性质转换，先减仓；防守仍看原防守带")
    ref = recent or latest
    try:
        level = float(ref.get("level")) if ref else None
        resist = float(box_resistance) if box_resistance is not None else None
    except (TypeError, ValueError):
        level, resist = None, None
    if (
        ref
        and str(ref.get("event_key") or "") in BULL_EVENT_KEYS
        and level is not None
        and resist is not None
        and level > resist
    ):
        evidence["tag"] = evidence["tag"] or "sbbr_box_confirm"
        text = _join(text, f"结构确认箱体上沿，止盈可看摆动高点{level:.2f}")
    return _finalize_with_sweep(
        {
            "action": action,
            "summary": text,
            "stop_zone": zone,
            "buy_zone": buy_zone,
            "reasons": [],
            "position_short": False,
            "evidence": evidence,
        },
        pack,
    )


def apply_primary_smc_alignment(
    *,
    primary_strategy: str,
    strategy_row: Optional[Dict[str, Any]],
    gms_row: Optional[Dict[str, Any]],
    action: str,
    summary: str,
    stop_zone: Any,
    close: Any,
    flow_signal: Optional[str],
    role: Optional[str],
    pack: Optional[Dict[str, Any]],
    asof: str,
) -> Dict[str, Any]:
    row = strategy_row or {}
    primary = str(primary_strategy or "")
    if primary == "gms":
        out = apply_gms_structure_alignment(
            primary_strategy=primary,
            gms_row=gms_row,
            action=action,
            summary=summary,
            stop_zone=stop_zone,
            close=close,
            flow_signal=flow_signal,
            role=role,
            pack=pack,
            asof=asof,
        )
        out.setdefault("buy_zone", None)
        return _finalize_with_sweep(out, pack)
    if primary == "urt":
        return apply_urt_smc_alignment(
            action=action,
            summary=summary,
            stop_zone=stop_zone,
            close=close if close is not None else row.get("close"),
            ma20=row.get("ma20"),
            pack=pack,
            asof=asof,
        )
    if primary == "csb":
        return apply_csb_smc_alignment(
            action=action,
            summary=summary,
            stop_zone=stop_zone,
            close=close if close is not None else row.get("close"),
            signal_type=row.get("signal_type"),
            channel_upper=row.get("channel_upper"),
            pack=pack,
            asof=asof,
        )
    if primary == "sbbr":
        detail = row.get("detail") if isinstance(row.get("detail"), dict) else {}
        return apply_sbbr_smc_alignment(
            action=action,
            summary=summary,
            stop_zone=stop_zone,
            close=close if close is not None else row.get("close"),
            defense_low=row.get("defense_low"),
            defense_high=row.get("defense_high"),
            box_support=row.get("box_support", detail.get("support")),
            box_resistance=row.get("box_resistance", detail.get("resistance")),
            pack=pack,
            asof=asof,
        )
    return _finalize_with_sweep(_blank(action, summary, stop_zone), pack)
