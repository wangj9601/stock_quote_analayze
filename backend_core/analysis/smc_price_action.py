# -*- coding: utf-8 -*-
"""把一次价格行为收成可回答的事件链。

流动性扫单 → 同向失衡（FVG）→ 由这次失衡带动的 BOS/CHOCH
→ 离开该区域后再回踩且守住 → 沿该方向最近一处尚未被扫到的流动性。

只解释已经发生的 K 线，不改策略进出场。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

DISPLACEMENT_BARS = 6
STRUCTURE_LINK_BARS = 8
EQUAL_LEVEL_PCT = 0.0015
EQUAL_LEVEL_ATR_FRAC = 0.15
EQUAL_LEVEL_MAX_BARS = 40
SWEEP_MIN_PENETRATION_PCT = 0.002
SWEEP_MIN_PENETRATION_ATR_FRAC = 0.10
# 强位移实体 K 线替代 FVG 的判定门槛（适配 A 股连阳推进无三连 K 缺口场景）
IMPULSE_ATR_MULT = 1.2
IMPULSE_MIN_BODY_PCT = 0.03
IMPULSE_MIN_BODY_RATIO = 0.65
IMPULSE_MAX_CLOSE_GAP_RATIO = 0.25
# 交易计划（trade_plan）止损缓冲与风险上限
TRADE_PLAN_SL_MIN_BUF_PCT = 0.003
TRADE_PLAN_SL_ATR_FRAC = 0.15
TRADE_PLAN_MAX_RISK_PCT = 15.0
# 轻量级 IDM 软标签最小刺破比例（仅观测与离线统计，不阻断不硬筛）
IDM_MIN_PENETRATION_PCT = 0.001
IDM_MIN_PENETRATION_ATR_FRAC = 0.05
MAX_CHAINS = 5

_FVG_STATUS_ZH = {
    "open": "未回补",
    "partial": "部分回补",
    "filled": "已回补",
}
_POOL_KIND_ZH = {
    "swing_high": "摆动高点",
    "swing_low": "摆动低点",
    "equal_highs": "等高点",
    "equal_lows": "等低点",
}
_SIDE_ZH = {"buy_side": "买侧", "sell_side": "卖侧"}


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _px(v: Any) -> Optional[float]:
    x = _f(v)
    if x is None:
        return None
    return round(x, 2)


def _px_text(v: Any) -> str:
    x = _px(v)
    return f"{x:.2f}" if x is not None else "--"


def _answer(asked: str, value: str, text: str, **extra: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"asked": asked, "value": value, "text": text}
    out.update(extra)
    return out


def _eq_tol(price: float, atr: Optional[float]) -> float:
    atr_part = float(atr) * EQUAL_LEVEL_ATR_FRAC if atr and atr > 0 else 0.0
    return max(abs(price) * EQUAL_LEVEL_PCT, atr_part)


def _cluster_pools(labeled: Sequence[Dict[str, Any]], atr: Optional[float]) -> List[Dict[str, Any]]:
    """确认摆动点聚成买侧（高点上方）和卖侧（低点下方）流动性。"""
    highs = [p for p in labeled if p.get("kind") == "high" and _f(p.get("price")) is not None and p.get("index") is not None]
    lows = [p for p in labeled if p.get("kind") == "low" and _f(p.get("price")) is not None and p.get("index") is not None]
    return _cluster_side(highs, "buy_side", atr) + _cluster_side(lows, "sell_side", atr)


def _cluster_side(
    points: Sequence[Dict[str, Any]],
    side: str,
    atr: Optional[float],
) -> List[Dict[str, Any]]:
    ordered = sorted(points, key=lambda p: int(p["index"]))
    groups: List[List[Dict[str, Any]]] = []
    for point in ordered:
        if not groups:
            groups.append([point])
            continue
        prev = groups[-1][-1]
        anchor = float(prev["price"])
        near = abs(float(point["price"]) - anchor) <= _eq_tol(anchor, atr)
        close_in_time = int(point["index"]) - int(prev["index"]) <= EQUAL_LEVEL_MAX_BARS
        if near and close_in_time:
            groups[-1].append(point)
        else:
            groups.append([point])
    pools: List[Dict[str, Any]] = []
    for members in groups:
        prices = [float(m["price"]) for m in members]
        level = max(prices) if side == "buy_side" else min(prices)
        last = max(members, key=lambda m: int(m["index"]))
        if side == "buy_side":
            kind = "equal_highs" if len(members) >= 2 else "swing_high"
        else:
            kind = "equal_lows" if len(members) >= 2 else "swing_low"
        pools.append(
            {
                "side": side,
                "kind": kind,
                "price": _px(level),
                "date": last.get("date"),
                "index": int(last["index"]),
                "member_count": len(members),
            }
        )
    return pools


def _sweep_min_penetration(level: float, atr: Optional[float]) -> float:
    """最小刺破比例：max(0.2%, 0.1×ATR/价位)，过滤 1 分钱毛刺。"""
    pct = SWEEP_MIN_PENETRATION_PCT
    if atr is not None and atr > 0 and level > 0:
        pct = max(pct, float(atr) * SWEEP_MIN_PENETRATION_ATR_FRAC / level)
    return pct


def _detect_sweeps(
    ohlc: Sequence[Dict[str, Any]],
    pools: Sequence[Dict[str, Any]],
    *,
    confirm_right: int,
    atr: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """刺破流动性后收盘收回才算扫单。

    若此前已有 K 线收盘直接击穿该流动性位，说明流动性已被实盘消耗，后续不再触发扫单。
    同一根 K 只保留刺得更深的那一侧。
    """
    cr = max(0, int(confirm_right))
    found: List[Dict[str, Any]] = []
    for pool in pools:
        level = _f(pool.get("price"))
        if level is None or level <= 0:
            continue
        min_pen = _sweep_min_penetration(level, atr)
        start = int(pool["index"]) + cr + 1
        for bar in ohlc:
            i = int(bar["index"])
            if i < start:
                continue
            high = float(bar["high"])
            low = float(bar["low"])
            close = float(bar["close"])
            if pool["side"] == "sell_side":
                if close < level:
                    # 收盘跌破卖侧流动性：池子已失效，不再视为后续扫单目标
                    break
                if low < level and close > level:
                    penetration = (level - low) / level
                    if penetration < min_pen:
                        continue
                    direction = "bullish"
                    wick = low
                else:
                    continue
            elif pool["side"] == "buy_side":
                if close > level:
                    # 收盘突破买侧流动性：池子已失效
                    break
                if high > level and close < level:
                    penetration = (high - level) / level
                    if penetration < min_pen:
                        continue
                    direction = "bearish"
                    wick = high
                else:
                    continue
            else:
                continue
            found.append(
                {
                    "direction": direction,
                    "bar_index": i,
                    "bar_date": bar.get("date"),
                    "wick": _px(wick),
                    "close": _px(close),
                    "penetration": penetration,
                    "pool_side": pool["side"],
                    "pool_kind": pool["kind"],
                    "pool_price": pool["price"],
                    "pool_date": pool.get("date"),
                    "pool_index": pool["index"],
                }
            )
            break
    by_bar: Dict[int, Dict[str, Any]] = {}
    for sweep in found:
        prev = by_bar.get(sweep["bar_index"])
        if prev is None or float(sweep["penetration"]) > float(prev["penetration"]):
            by_bar[int(sweep["bar_index"])] = sweep
    return [by_bar[k] for k in sorted(by_bar)]


def _fvg_after(sweep: Dict[str, Any], fvgs: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    start = int(sweep["bar_index"])
    end = start + DISPLACEMENT_BARS
    direction = sweep["direction"]
    cands = []
    for gap in fvgs:
        if gap.get("direction") != direction:
            continue
        bi = gap.get("bar_index")
        if bi is None:
            continue
        bi = int(bi)
        if start <= bi <= end:
            cands.append(gap)
    if not cands:
        return None
    return min(cands, key=lambda g: int(g["bar_index"]))


def _strong_impulse_after(
    sweep: Dict[str, Any],
    ohlc: Sequence[Dict[str, Any]],
    *,
    atr: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """轨道 2：扫单后窗口内寻找强势实体位移 K 线，替代 FVG 作为有效位移证据。"""
    start = int(sweep["bar_index"])
    end = start + DISPLACEMENT_BARS
    direction = str(sweep.get("direction") or "")
    if direction not in ("bullish", "bearish"):
        return None
    for bar in ohlc:
        bi = bar.get("index")
        if bi is None:
            continue
        bi = int(bi)
        if bi < start or bi > end:
            continue
        o = _f(bar.get("open"))
        h = _f(bar.get("high"))
        lo = _f(bar.get("low"))
        c = _f(bar.get("close"))
        if o is None or h is None or lo is None or c is None or o <= 0:
            continue
        if direction == "bullish" and c <= o:
            continue
        if direction == "bearish" and c >= o:
            continue
        rng = h - lo
        if rng <= 0:
            continue
        body = abs(c - o)
        min_body = max(
            (float(atr) * IMPULSE_ATR_MULT) if atr and atr > 0 else 0.0,
            o * IMPULSE_MIN_BODY_PCT,
        )
        if body < min_body:
            continue
        body_ratio = body / rng
        if body_ratio < IMPULSE_MIN_BODY_RATIO:
            continue
        if direction == "bullish":
            close_gap_ratio = (h - c) / rng
        else:
            close_gap_ratio = (c - lo) / rng
        if close_gap_ratio > IMPULSE_MAX_CLOSE_GAP_RATIO:
            continue
        return {
            "kind": "strong_impulse",
            "direction": direction,
            "bar_index": bi,
            "bar_date": bar.get("date"),
            "open": _px(o),
            "high": _px(h),
            "low": _px(lo),
            "close": _px(c),
            "body_pct": round(body / o * 100.0, 2),
            "body_ratio": round(body_ratio, 3),
        }
    return None


def _displacement_after(
    sweep: Dict[str, Any],
    ohlc: Sequence[Dict[str, Any]],
    fvgs: Sequence[Dict[str, Any]],
    *,
    atr: Optional[float] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """返回 (displacement, gap)。轨道 1 优先 FVG，未命中时回退轨道 2 强位移实体 K 线。"""
    gap = _fvg_after(sweep, fvgs)
    if gap is not None:
        return (
            {
                "kind": "fvg",
                "direction": gap.get("direction"),
                "bar_index": int(gap["bar_index"]),
                "bar_date": gap.get("end_date") or gap.get("bar_date"),
                "low": _px(gap.get("low")),
                "high": _px(gap.get("high")),
                "status": gap.get("status"),
            },
            gap,
        )
    impulse = _strong_impulse_after(sweep, ohlc, atr=atr)
    return impulse, None


def _structure_after(
    sweep: Dict[str, Any],
    displacement: Optional[Dict[str, Any]],
    events: Sequence[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """失衡/强位移与破位要落在同一次位移里，后面单独出现的 BOS 不算这次扫单造成的。"""
    if not displacement:
        return None
    start = int(sweep["bar_index"])
    disp_i = int(displacement["bar_index"])
    cands = []
    for event in events:
        if event.get("direction") != sweep["direction"]:
            continue
        bi = event.get("bar_index")
        if bi is None:
            continue
        bi = int(bi)
        if bi < start or bi > start + STRUCTURE_LINK_BARS:
            continue
        if bi < disp_i - 1 or bi > disp_i + 3:
            continue
        cands.append(event)
    if not cands:
        return None
    choch = [e for e in cands if e.get("type") == "choch"]
    if choch:
        return min(choch, key=lambda e: int(e["bar_index"]))
    bos = [e for e in cands if e.get("event_key") in ("bos_bullish", "bos_bearish")]
    if bos:
        return min(bos, key=lambda e: int(e["bar_index"]))
    return min(cands, key=lambda e: int(e["bar_index"]))


def _ob_for_event(
    event: Optional[Dict[str, Any]],
    order_blocks: Sequence[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    if not event:
        return None
    key = str(event.get("event_key") or event.get("type") or "")
    day = str(event.get("bar_date") or "")[:10]
    matched = []
    for block in order_blocks:
        if str(block.get("source_event") or "") != key:
            continue
        if str(block.get("event_bar_date") or "")[:10] != day:
            continue
        if block.get("direction") != event.get("direction"):
            continue
        matched.append(block)
    if not matched:
        return None
    return max(matched, key=lambda b: int(b.get("bar_index") or 0))


def _overlaps(bar: Dict[str, Any], low: float, high: float) -> bool:
    return float(bar["low"]) <= high and float(bar["high"]) >= low


def _judge_retest(
    direction: str,
    zone: Optional[Dict[str, Any]],
    ohlc: Sequence[Dict[str, Any]],
    after_index: int,
) -> str:
    """离开区域后再回来，并且收盘没有打穿防守沿，回踩才成立。

    返回 held / failed / waiting / waiting_left / not_ready。
    waiting_left 表示已经离开、还没回来，对外仍算尚未成立。
    """
    if zone is None:
        return "not_ready"
    low = _f(zone.get("low"))
    high = _f(zone.get("high"))
    if low is None or high is None:
        return "not_ready"
    if low > high:
        low, high = high, low
    left = False
    came_back = False
    for bar in ohlc:
        if int(bar["index"]) <= after_index:
            continue
        close = float(bar["close"])
        if direction == "bullish" and close < low:
            return "failed"
        if direction == "bearish" and close > high:
            return "failed"
        if not left:
            if direction == "bullish" and float(bar["low"]) > high:
                left = True
            elif direction == "bearish" and float(bar["high"]) < low:
                left = True
            continue
        if _overlaps(bar, low, high):
            came_back = True
    if came_back:
        return "held"
    if left:
        return "waiting_left"
    return "waiting"


def _pool_taken(pool: Dict[str, Any], ohlc: Sequence[Dict[str, Any]]) -> bool:
    level = _f(pool.get("price"))
    if level is None:
        return True
    start = int(pool["index"]) + 1
    for bar in ohlc:
        if int(bar["index"]) < start:
            continue
        if pool["side"] == "buy_side" and float(bar["high"]) > level:
            return True
        if pool["side"] == "sell_side" and float(bar["low"]) < level:
            return True
    return False


def _nearest_open_pool(
    pools: Sequence[Dict[str, Any]],
    ohlc: Sequence[Dict[str, Any]],
    *,
    side: str,
    close: float,
) -> Optional[Dict[str, Any]]:
    cands = []
    for pool in pools:
        if pool.get("side") != side:
            continue
        level = _f(pool.get("price"))
        if level is None:
            continue
        if side == "buy_side" and level <= close:
            continue
        if side == "sell_side" and level >= close:
            continue
        if _pool_taken(pool, ohlc):
            continue
        cands.append(pool)
    if not cands:
        return None
    return min(cands, key=lambda p: abs(float(p["price"]) - close))


def _nearest_either(
    pools: Sequence[Dict[str, Any]],
    ohlc: Sequence[Dict[str, Any]],
    close: float,
) -> Optional[Dict[str, Any]]:
    found = [
        p
        for p in (
            _nearest_open_pool(pools, ohlc, side="buy_side", close=close),
            _nearest_open_pool(pools, ohlc, side="sell_side", close=close),
        )
        if p is not None
    ]
    if not found:
        return None
    return min(found, key=lambda p: abs(float(p["price"]) - close))


def _slim_zone(zone: Optional[Dict[str, Any]], kind: str) -> Optional[Dict[str, Any]]:
    if not zone:
        return None
    return {
        "kind": kind,
        "direction": zone.get("direction"),
        "low": _px(zone.get("low")),
        "high": _px(zone.get("high")),
        "status": zone.get("status"),
        "bar_date": zone.get("end_date") or zone.get("bar_date") or zone.get("event_bar_date"),
        "bar_index": zone.get("bar_index"),
    }


def _slim_event(event: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not event:
        return None
    return {
        "type": event.get("type"),
        "direction": event.get("direction"),
        "event_key": event.get("event_key"),
        "event_key_label": event.get("event_key_label"),
        "level": _px(event.get("level")),
        "bar_date": event.get("bar_date"),
        "bar_index": event.get("bar_index"),
    }


def _zone_phrase(zone: Dict[str, Any]) -> str:
    k = str(zone.get("kind") or "")
    if k == "ob_fvg_overlap":
        kind = "OB+缺口重叠区"
    elif k == "fvg":
        kind = "缺口"
    else:
        kind = "订单块"
    side = "看涨" if zone.get("direction") == "bullish" else "看跌"
    return f"{side}{kind} {_px_text(zone.get('low'))}–{_px_text(zone.get('high'))}"


def _pick_retest_zone(
    ob: Optional[Dict[str, Any]],
    gap: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """回踩区优先级：OB ∩ FVG 重叠区 > 活跃 OB > 未补 FVG（均失效时回退 OB 供判 failed）。"""
    if ob and gap:
        ob_lo, ob_hi = _f(ob.get("low")), _f(ob.get("high"))
        g_lo, g_hi = _f(gap.get("low")), _f(gap.get("high"))
        if ob_lo is not None and ob_hi is not None and g_lo is not None and g_hi is not None:
            if ob_lo > ob_hi:
                ob_lo, ob_hi = ob_hi, ob_lo
            if g_lo > g_hi:
                g_lo, g_hi = g_hi, g_lo
            ov_lo = max(ob_lo, g_lo)
            ov_hi = min(ob_hi, g_hi)
            if ov_lo < ov_hi:
                return {
                    "kind": "ob_fvg_overlap",
                    "direction": ob.get("direction") or gap.get("direction"),
                    "low": _px(ov_lo),
                    "high": _px(ov_hi),
                    "status": ob.get("status") or gap.get("status"),
                    "bar_date": ob.get("bar_date") or gap.get("end_date") or gap.get("bar_date"),
                    "bar_index": ob.get("bar_index") if ob.get("bar_index") is not None else gap.get("bar_index"),
                }
        ob_alive = str(ob.get("status") or "") != "mitigated"
        gap_alive = str(gap.get("status") or "") != "filled"
        if ob_alive:
            return _slim_zone(ob, "ob")
        if gap_alive:
            return _slim_zone(gap, "fvg")
        return _slim_zone(ob, "ob")
    if ob:
        return _slim_zone(ob, "ob")
    if gap:
        return _slim_zone(gap, "fvg")
    return None


def _target_phrase(pool: Dict[str, Any], close: float) -> str:
    level = float(pool["price"])
    dist = abs(level - close) / close * 100.0 if close else 0.0
    where = "上方" if level > close else "下方"
    kind = _POOL_KIND_ZH.get(str(pool.get("kind")), "摆动点")
    side = _SIDE_ZH.get(str(pool.get("side")), "")
    day = str(pool.get("date") or "")[:10] or "--"
    return (
        f"{where} {_px_text(level)} 的{kind}（{day}），"
        f"距现价 {dist:.1f}%，是最近一处还没被扫到的{side}流动性"
    )


_RR_GRADE_ZH = {
    "excellent": "空间充裕",
    "acceptable": "空间适中",
    "tight": "盈亏比偏低",
}


def _build_trade_plan(
    *,
    direction: str,
    sweep: Dict[str, Any],
    event: Optional[Dict[str, Any]],
    retest_zone: Optional[Dict[str, Any]],
    retest_value: str,
    target: Optional[Dict[str, Any]],
    ohlc: Sequence[Dict[str, Any]],
    close: float,
    atr: Optional[float],
) -> Optional[Dict[str, Any]]:
    """基于回踩区防守沿、扫单针尖与下一笔流动性生成 SL / TP1 / TP2 / R:R 参考计划。"""
    if not event or not retest_zone or direction not in ("bullish", "bearish"):
        return None
    z_lo = _f(retest_zone.get("low"))
    z_hi = _f(retest_zone.get("high"))
    if z_lo is None or z_hi is None or z_lo <= 0 or z_hi <= 0:
        return None
    if z_lo > z_hi:
        z_lo, z_hi = z_hi, z_lo

    if retest_value == "failed":
        return {
            "valid": False,
            "invalid_reason": "retest_failed",
            "direction": direction,
            "entry_ref": None,
            "stop_loss": None,
            "risk_pct": None,
            "tp1": None,
            "tp1_source": None,
            "tp2": None,
            "tp2_source": None,
            "rr_tp1": None,
            "rr_tp2": None,
            "rr_grade": None,
            "rr_grade_label": None,
            "note": "回踩已失败，不生成有效交易计划参考。",
        }

    # 入场参考价：回踩成立取现价，等待回踩取回踩区近沿（更保守）
    if retest_value == "held" and close and close > 0:
        entry_ref = float(close)
        entry_source = "retest_close"
    else:
        entry_ref = z_hi if direction == "bullish" else z_lo
        entry_source = "retest_zone_edge"

    wick = _f(sweep.get("wick"))
    if direction == "bullish":
        anchor = min(z_lo, wick) if (wick is not None and wick > 0) else z_lo
        buf_pct = max(
            TRADE_PLAN_SL_MIN_BUF_PCT,
            (float(atr) * TRADE_PLAN_SL_ATR_FRAC / anchor) if (atr and atr > 0 and anchor > 0) else 0.0,
        )
        stop_loss = anchor * (1.0 - buf_pct)
        risk = entry_ref - stop_loss
    else:
        anchor = max(z_hi, wick) if (wick is not None and wick > 0) else z_hi
        buf_pct = max(
            TRADE_PLAN_SL_MIN_BUF_PCT,
            (float(atr) * TRADE_PLAN_SL_ATR_FRAC / anchor) if (atr and atr > 0 and anchor > 0) else 0.0,
        )
        stop_loss = anchor * (1.0 + buf_pct)
        risk = stop_loss - entry_ref

    if risk <= 0 or entry_ref <= 0:
        return {
            "valid": False,
            "invalid_reason": "non_positive_risk",
            "direction": direction,
            "entry_ref": _px(entry_ref),
            "stop_loss": _px(stop_loss),
            "risk_pct": None,
            "tp1": None,
            "tp1_source": None,
            "tp2": None,
            "tp2_source": None,
            "rr_tp1": None,
            "rr_tp2": None,
            "rr_grade": None,
            "rr_grade_label": None,
            "note": "入场参考价已越过防守沿，无法计算有效盈亏比。",
        }

    risk_pct = round(risk / entry_ref * 100.0, 2)
    if risk_pct > TRADE_PLAN_MAX_RISK_PCT:
        return {
            "valid": False,
            "invalid_reason": "risk_too_large",
            "direction": direction,
            "entry_ref": _px(entry_ref),
            "entry_source": entry_source,
            "stop_loss": _px(stop_loss),
            "risk_pct": risk_pct,
            "tp1": None,
            "tp1_source": None,
            "tp2": None,
            "tp2_source": None,
            "rr_tp1": None,
            "rr_tp2": None,
            "rr_grade": "tight",
            "rr_grade_label": _RR_GRADE_ZH["tight"],
            "note": f"止损空间 {risk_pct}% 超过上限 {TRADE_PLAN_MAX_RISK_PCT:.0f}%，风险偏大。",
        }

    # 计算结构确认后的顺势极值（作为 TP1 候选）
    ev_idx = int(event.get("bar_index") or 0)
    post_bars = [b for b in ohlc if int(b.get("index") or 0) >= ev_idx]
    target_px = _f(target.get("price")) if isinstance(target, dict) else None

    if direction == "bullish":
        if target_px is not None and target_px > entry_ref:
            tp2 = target_px
            tp2_source = "next_liquidity_buy_side"
        else:
            tp2 = entry_ref + 2.5 * risk
            tp2_source = "rr_2_5_fallback"

        imp_high = max((float(b["high"]) for b in post_bars), default=0.0)
        if imp_high > entry_ref + 0.5 * risk:
            tp1 = imp_high
            tp1_source = "impulse_high"
        else:
            tp1 = entry_ref + 1.5 * risk
            tp1_source = "rr_1_5_fallback"
        if tp1 >= tp2:
            tp1 = entry_ref + 0.6 * (tp2 - entry_ref)
            tp1_source = "mid_to_tp2"
        rr_tp1 = round((tp1 - entry_ref) / risk, 2)
        rr_tp2 = round((tp2 - entry_ref) / risk, 2)
        side_note = "防守位参考看涨回踩区下沿与扫单针尖，仅供参考，不构成自动下单指令。"
    else:
        if target_px is not None and target_px < entry_ref:
            tp2 = target_px
            tp2_source = "next_liquidity_sell_side"
        else:
            tp2 = max(0.01, entry_ref - 2.5 * risk)
            tp2_source = "rr_2_5_fallback"

        imp_low = min((float(b["low"]) for b in post_bars), default=1e18)
        if imp_low < entry_ref - 0.5 * risk:
            tp1 = imp_low
            tp1_source = "impulse_low"
        else:
            tp1 = max(0.01, entry_ref - 1.5 * risk)
            tp1_source = "rr_1_5_fallback"
        if tp1 <= tp2:
            tp1 = entry_ref - 0.6 * (entry_ref - tp2)
            tp1_source = "mid_to_tp2"
        rr_tp1 = round((entry_ref - tp1) / risk, 2)
        rr_tp2 = round((entry_ref - tp2) / risk, 2)
        side_note = "防守位参考看跌回踩区上沿与扫单针尖，仅供参考，不构成自动下单指令。"

    if rr_tp2 >= 2.5:
        rr_grade = "excellent"
    elif rr_tp2 >= 1.5:
        rr_grade = "acceptable"
    else:
        rr_grade = "tight"

    return {
        "valid": True,
        "invalid_reason": None,
        "direction": direction,
        "entry_ref": _px(entry_ref),
        "entry_source": entry_source,
        "stop_loss": _px(stop_loss),
        "risk_pct": risk_pct,
        "tp1": _px(tp1),
        "tp1_source": tp1_source,
        "tp2": _px(tp2),
        "tp2_source": tp2_source,
        "rr_tp1": rr_tp1,
        "rr_tp2": rr_tp2,
        "rr_grade": rr_grade,
        "rr_grade_label": _RR_GRADE_ZH[rr_grade],
        "note": side_note,
    }


_CONFIRM_PATTERN_ZH = {
    "pin_bar_bull": "看涨长下影（Pin Bar）",
    "pin_bar_bear": "看跌长上影（Pin Bar）",
    "engulfing_bull": "看涨吞没",
    "engulfing_bear": "看跌吞没",
    "shrink_hold_bull": "缩量止跌阳线",
    "shrink_hold_bear": "缩量滞涨阴线",
}
_IDM_MODE_ZH = {
    "post_sweep_idm": "扫单后小反弹二次诱盘",
}


def _detect_retest_confirmation(
    direction: str,
    zone: Optional[Dict[str, Any]],
    ohlc: Sequence[Dict[str, Any]],
    after_index: int,
) -> Dict[str, Any]:
    """回踩成立（held）后，检查触及 K 线及随后 1~2 根上的日线级反转确认形态。"""
    empty: Dict[str, Any] = {
        "confirmed": False,
        "pattern": None,
        "pattern_label": None,
        "bar_date": None,
        "close": None,
    }
    if zone is None or direction not in ("bullish", "bearish") or not ohlc:
        return empty
    low = _f(zone.get("low"))
    high = _f(zone.get("high"))
    if low is None or high is None:
        return empty
    if low > high:
        low, high = high, low

    by_idx = {int(b["index"]): b for b in ohlc if b.get("index") is not None}
    left = False
    touch_indices: List[int] = []
    for bar in ohlc:
        bi = int(bar["index"])
        if bi <= after_index:
            continue
        c = float(bar["close"])
        if direction == "bullish" and c < low:
            return empty
        if direction == "bearish" and c > high:
            return empty
        if not left:
            if direction == "bullish" and float(bar["low"]) > high:
                left = True
            elif direction == "bearish" and float(bar["high"]) < low:
                left = True
            continue
        if _overlaps(bar, low, high):
            touch_indices.append(bi)

    if not touch_indices:
        return empty

    # 仅考察触碰日及随后最多 2 根仍在防守沿之内的 K 线，优先最新确认
    touch_set = set(touch_indices)
    cand_indices: List[int] = []
    seen = set()
    for ti in touch_indices:
        for offset in (0, 1, 2):
            idx = ti + offset
            if idx in by_idx and idx not in seen:
                seen.add(idx)
                cand_indices.append(idx)
    cand_indices.sort(reverse=True)

    for idx in cand_indices:
        bar = by_idx[idx]
        o, h, lo, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
        rng = h - lo
        if rng <= 0:
            continue
        body = abs(c - o)
        # 1) Pin Bar（要求触碰当根）
        if idx in touch_set:
            if direction == "bullish":
                lower_wick = min(o, c) - lo
                if (
                    lower_wick >= max(2.0 * body, 0.55 * rng)
                    and (c - lo) / rng >= 0.60
                    and c >= low
                ):
                    return {
                        "confirmed": True,
                        "pattern": "pin_bar_bull",
                        "pattern_label": _CONFIRM_PATTERN_ZH["pin_bar_bull"],
                        "bar_date": bar.get("date"),
                        "close": _px(c),
                    }
            else:
                upper_wick = h - max(o, c)
                if (
                    upper_wick >= max(2.0 * body, 0.55 * rng)
                    and (h - c) / rng >= 0.60
                    and c <= high
                ):
                    return {
                        "confirmed": True,
                        "pattern": "pin_bar_bear",
                        "pattern_label": _CONFIRM_PATTERN_ZH["pin_bar_bear"],
                        "bar_date": bar.get("date"),
                        "close": _px(c),
                    }

        # 2) 吞没形态（前一根触碰回踩区且反向，当日实体吞没前一根）
        prev = by_idx.get(idx - 1)
        if prev is not None and ((idx - 1) in touch_set or idx in touch_set):
            po, pc = float(prev["open"]), float(prev["close"])
            p_body = abs(pc - po)
            if direction == "bullish":
                if pc < po and c > o and o <= pc * 1.003 and c >= po and body > p_body:
                    return {
                        "confirmed": True,
                        "pattern": "engulfing_bull",
                        "pattern_label": _CONFIRM_PATTERN_ZH["engulfing_bull"],
                        "bar_date": bar.get("date"),
                        "close": _px(c),
                    }
            else:
                if pc > po and c < o and o >= pc * 0.997 and c <= po and body > p_body:
                    return {
                        "confirmed": True,
                        "pattern": "engulfing_bear",
                        "pattern_label": _CONFIRM_PATTERN_ZH["engulfing_bear"],
                        "bar_date": bar.get("date"),
                        "close": _px(c),
                    }

        # 3) 缩量止跌阳线 / 缩量滞涨阴线（触碰日或次日）
        if idx in touch_set or (idx - 1) in touch_set:
            prev5 = [by_idx[k] for k in range(idx - 5, idx) if k in by_idx]
            if len(prev5) >= 3:
                avg_rng = sum(max(0.0, float(x["high"]) - float(x["low"])) for x in prev5) / len(prev5)
                narrow_ok = avg_rng > 0 and rng <= 0.85 * avg_rng
                vol_now = _f(bar.get("volume"))
                prev_vols = [_f(x.get("volume")) for x in prev5]
                valid_pvols = [v for v in prev_vols if v is not None and v > 0]
                if vol_now is not None and vol_now > 0 and len(valid_pvols) >= 3:
                    vol_ok = vol_now <= 0.80 * (sum(valid_pvols) / len(valid_pvols))
                else:
                    vol_ok = True
                if narrow_ok and vol_ok:
                    if direction == "bullish" and c > o and c >= low:
                        return {
                            "confirmed": True,
                            "pattern": "shrink_hold_bull",
                            "pattern_label": _CONFIRM_PATTERN_ZH["shrink_hold_bull"],
                            "bar_date": bar.get("date"),
                            "close": _px(c),
                        }
                    if direction == "bearish" and c < o and c <= high:
                        return {
                            "confirmed": True,
                            "pattern": "shrink_hold_bear",
                            "pattern_label": _CONFIRM_PATTERN_ZH["shrink_hold_bear"],
                            "bar_date": bar.get("date"),
                            "close": _px(c),
                        }

    return empty


def _extract_internal_pivots(
    ohlc: Sequence[Dict[str, Any]],
    labeled: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """基于一阶分形（left=1, right=1）提取未进入外部 ZigZag 的内部小极值点。"""
    n = len(ohlc)
    if n < 3:
        return []
    ext_keys = {
        (int(p["index"]), str(p.get("kind") or ""))
        for p in (labeled or [])
        if p.get("index") is not None
    }
    pivots: List[Dict[str, Any]] = []
    for i in range(1, n - 1):
        h_prev, h_cur, h_next = float(ohlc[i - 1]["high"]), float(ohlc[i]["high"]), float(ohlc[i + 1]["high"])
        l_prev, l_cur, l_next = float(ohlc[i - 1]["low"]), float(ohlc[i]["low"]), float(ohlc[i + 1]["low"])
        idx = int(ohlc[i]["index"])
        if h_cur >= h_prev and h_cur > h_next and (idx, "high") not in ext_keys:
            pivots.append({"index": idx, "kind": "high", "price": h_cur, "date": ohlc[i].get("date")})
        if l_cur <= l_prev and l_cur < l_next and (idx, "low") not in ext_keys:
            pivots.append({"index": idx, "kind": "low", "price": l_cur, "date": ohlc[i].get("date")})
    return pivots


def _idm_min_pen(level: float, atr: Optional[float]) -> float:
    pct = IDM_MIN_PENETRATION_PCT
    if atr is not None and atr > 0 and level > 0:
        pct = max(pct, float(atr) * IDM_MIN_PENETRATION_ATR_FRAC / level)
    return pct


def _detect_idm_hint(
    *,
    direction: str,
    sweep: Dict[str, Any],
    event: Optional[Dict[str, Any]],
    ohlc: Sequence[Dict[str, Any]],
    internal_pivots: Sequence[Dict[str, Any]],
    atr: Optional[float] = None,
) -> Dict[str, Any]:
    """轻量级 IDM（诱导）软标签：仅保留高价值 post_sweep_idm（扫单后小反弹二次诱盘再突破）。

    仅作离线统计与复盘观察，不阻断事件链、不参与硬筛。
    """
    empty: Dict[str, Any] = {"detected": False, "mode": None, "mode_label": None}
    if direction not in ("bullish", "bearish") or not ohlc or not internal_pivots or not event:
        return empty
    sweep_idx = sweep.get("bar_index")
    ev_idx = event.get("bar_index")
    if sweep_idx is None or ev_idx is None:
        return empty
    sweep_i = int(sweep_idx)
    ev_i = int(ev_idx)
    if ev_i <= sweep_i + 1:
        return empty

    by_idx = {int(b["index"]): b for b in ohlc if b.get("index") is not None}
    target_kind = "low" if direction == "bullish" else "high"
    opp_kind = "high" if direction == "bullish" else "low"
    bounce_pivots = [
        p
        for p in internal_pivots
        if p.get("kind") == opp_kind and sweep_i < int(p["index"]) < ev_i
    ]
    sweep_wick = _f(sweep.get("wick"))
    for bp in bounce_pivots:
        bp_idx = int(bp["index"])
        # 在反弹高点之后、结构突破之前，寻找二次回探诱盘（刺破扫单后的内部小低或逼近扫单极值 1% 内）
        prior_inner = [
            p
            for p in internal_pivots
            if p.get("kind") == target_kind and sweep_i < int(p["index"]) < bp_idx
        ]
        if prior_inner:
            p_px = float(prior_inner[-1]["price"])
            min_pen = _idm_min_pen(p_px, atr)
            ref_px = p_px * (1.0 - min_pen) if direction == "bullish" else p_px * (1.0 + min_pen)
        elif sweep_wick is not None:
            ref_px = sweep_wick * 1.01 if direction == "bullish" else sweep_wick * 0.99
        else:
            continue
        for bi in range(bp_idx + 1, ev_i):
            bar = by_idx.get(bi)
            if not bar:
                continue
            re_dip = (
                float(bar["low"]) <= ref_px
                if direction == "bullish"
                else float(bar["high"]) >= ref_px
            )
            if re_dip:
                return {
                    "detected": True,
                    "mode": "post_sweep_idm",
                    "mode_label": _IDM_MODE_ZH["post_sweep_idm"],
                    "pivot_kind": opp_kind,
                    "pivot_price": _px(bp["price"]),
                    "pivot_date": bp.get("date"),
                    "taken_date": bar.get("date"),
                    "note": "仅作离线统计与复盘观察，不阻断事件链、不参与硬筛",
                }

    return empty


def _build_one_chain(
    sweep: Dict[str, Any],
    *,
    ohlc: Sequence[Dict[str, Any]],
    events: Sequence[Dict[str, Any]],
    order_blocks: Sequence[Dict[str, Any]],
    fvgs: Sequence[Dict[str, Any]],
    pools: Sequence[Dict[str, Any]],
    close: float,
    atr: Optional[float] = None,
    internal_pivots: Sequence[Dict[str, Any]] = (),
) -> Dict[str, Any]:
    direction = str(sweep["direction"])
    displacement, gap = _displacement_after(sweep, ohlc, fvgs, atr=atr)
    event = _structure_after(sweep, displacement, events)
    ob = _ob_for_event(event, order_blocks)
    zone = _pick_retest_zone(ob, gap) if event else None
    # 没有结构确认时，位移/失衡仍然要报出来，但回踩区还不能用。
    retest_zone = zone if event else None
    retest_value = (
        _judge_retest(direction, retest_zone, ohlc, int(event["bar_index"]))
        if event and retest_zone
        else "not_ready"
    )
    retest_confirmation = (
        _detect_retest_confirmation(direction, retest_zone, ohlc, int(event["bar_index"]))
        if retest_value == "held" and event and retest_zone
        else {
            "confirmed": False,
            "pattern": None,
            "pattern_label": None,
            "bar_date": None,
            "close": None,
        }
    )
    if retest_value == "waiting_left":
        retest_public = "waiting"
    else:
        retest_public = retest_value
    target_side = "buy_side" if direction == "bullish" else "sell_side"
    target = _nearest_open_pool(pools, ohlc, side=target_side, close=close)
    trade_plan = _build_trade_plan(
        direction=direction,
        sweep=sweep,
        event=event,
        retest_zone=retest_zone,
        retest_value=retest_value,
        target=target,
        ohlc=ohlc,
        close=close,
        atr=atr,
    )
    idm_hint = _detect_idm_hint(
        direction=direction,
        sweep=sweep,
        event=event,
        ohlc=ohlc,
        internal_pivots=internal_pivots,
        atr=atr,
    )
    return {
        "direction": direction,
        "sweep": {
            "bar_date": sweep.get("bar_date"),
            "bar_index": sweep.get("bar_index"),
            "wick": sweep.get("wick"),
            "close": sweep.get("close"),
            "pool_side": sweep.get("pool_side"),
            "pool_kind": sweep.get("pool_kind"),
            "pool_price": sweep.get("pool_price"),
            "pool_date": sweep.get("pool_date"),
        },
        "displacement": displacement,
        "fvg": _slim_zone(gap, "fvg"),
        "ob": _slim_zone(ob, "ob"),
        "structure": _slim_event(event),
        "retest": {
            "value": retest_public,
            "detail": retest_value,
            "zone": retest_zone,
            "confirmation": retest_confirmation,
        },
        "target": None
        if target is None
        else {
            "price": target.get("price"),
            "kind": target.get("kind"),
            "side": target.get("side"),
            "date": target.get("date"),
            "distance_pct": round(abs(float(target["price"]) - close) / close * 100.0, 3) if close else None,
        },
        "trade_plan": trade_plan,
        "idm_hint": idm_hint,
    }


def _public_sweep(sweep: Dict[str, Any]) -> Dict[str, Any]:
    """给管理端表格用的一行扫单，列含义对齐结构事件。"""
    above = sweep.get("pool_side") == "buy_side"
    kind = str(sweep.get("pool_kind") or "")
    if above:
        place = "上方等高" if kind == "equal_highs" else "上方摆动高点"
    else:
        place = "下方等低" if kind == "equal_lows" else "下方摆动低点"
    direction = str(sweep.get("direction") or "")
    level = sweep.get("pool_price")
    formed = str(sweep.get("pool_date") or "")[:10] or "--"
    return {
        "trade_date": str(sweep.get("bar_date") or "")[:10],
        "event_type": "sweep",
        "direction": direction,
        "direction_label": "看涨" if direction == "bullish" else "看跌",
        "event_key_label": f"扫过{place} {_px_text(level)}（池子形成于 {formed}）",
        "level": level,
        "close": sweep.get("close"),
        "pool_side": sweep.get("pool_side"),
        "pool_kind": kind,
        "pool_price": level,
        "pool_date": None if formed == "--" else formed,
    }


def _sweep_phrase(chain: Dict[str, Any]) -> str:
    sweep = chain["sweep"]
    side = _SIDE_ZH.get(str(sweep.get("pool_side")), "流动性")
    kind = _POOL_KIND_ZH.get(str(sweep.get("pool_kind")), "摆动点")
    day = str(sweep.get("bar_date") or "")[:10]
    return (
        f"{day} 影线扫过{side}{kind} {_px_text(sweep.get('pool_price'))} 后收盘收回"
    )


def _answers_for_chain(chain: Dict[str, Any], close: float) -> Dict[str, Any]:
    direction = chain["direction"]
    dir_zh = "看涨" if direction == "bullish" else "看跌"
    sweep_bit = _sweep_phrase(chain)
    gap = chain.get("fvg")
    displacement = chain.get("displacement")
    event = chain.get("structure")
    retest = chain.get("retest") or {}
    retest_value = str(retest.get("detail") or retest.get("value") or "not_ready")
    zone = retest.get("zone") if isinstance(retest.get("zone"), dict) else None

    if gap:
        status = _FVG_STATUS_ZH.get(str(gap.get("status")), str(gap.get("status") or ""))
        imbalance = _answer(
            "这次扫单之后有没有留下失衡",
            "yes",
            (
                f"有。{sweep_bit}，随后形成{dir_zh}缺口 "
                f"{_px_text(gap.get('low'))}–{_px_text(gap.get('high'))}"
                f"（{str(gap.get('bar_date') or '')[:10]}），目前{status}。"
            ),
            displacement_kind="fvg",
            fvg_low=gap.get("low"),
            fvg_high=gap.get("high"),
            fvg_status=gap.get("status"),
        )
    elif displacement and displacement.get("kind") == "strong_impulse":
        candle_zh = "阳线" if direction == "bullish" else "阴线"
        imbalance = _answer(
            "这次扫单之后有没有留下失衡",
            "impulse",
            (
                f"有强位移。{sweep_bit}，虽未形成三连 K 缺口，但 "
                f"{str(displacement.get('bar_date') or '')[:10]} 出现强势实体{candle_zh}"
                f"（实体 {displacement.get('body_pct')}%），构成有效位移。"
            ),
            displacement_kind="strong_impulse",
            impulse_date=displacement.get("bar_date"),
            impulse_body_pct=displacement.get("body_pct"),
            impulse_body_ratio=displacement.get("body_ratio"),
        )
    else:
        imbalance = _answer(
            "这次扫单之后有没有留下失衡",
            "no",
            f"没有。{sweep_bit}，但之后 {DISPLACEMENT_BARS} 根 K 线内既没有达标缺口，也没有强势实体位移 K 线。",
            displacement_kind=None,
        )

    disp_noun = "缺口失衡" if gap else "强位移"
    if event and event.get("type") == "choch":
        structure = _answer(
            "结构是否因此转换",
            "choch",
            (
                f"是。这次{disp_noun}对应{event.get('event_key_label') or '性质转换'}，"
                f"{str(event.get('bar_date') or '')[:10]} 收盘越过摆动点 {_px_text(event.get('level'))}。"
            ),
            event_key=event.get("event_key"),
            bar_date=event.get("bar_date"),
            level=event.get("level"),
        )
    elif event and event.get("event_key") in ("bos_bullish", "bos_bearish"):
        structure = _answer(
            "结构是否因此转换",
            "bos",
            (
                f"没有转换。扫单后的{disp_noun}只确认了{event.get('event_key_label') or '结构延续'}，"
                f"{str(event.get('bar_date') or '')[:10]} 收盘越过 {_px_text(event.get('level'))}，方向没有从反向结构里翻过来。"
            ),
            event_key=event.get("event_key"),
            bar_date=event.get("bar_date"),
            level=event.get("level"),
        )
    elif event:
        structure = _answer(
            "结构是否因此转换",
            "unconfirmed",
            (
                f"不能算转换。{str(event.get('bar_date') or '')[:10]} 有破位，"
                "但当时结构偏向是中性，只记为结构位移未确认。"
            ),
            event_key=event.get("event_key"),
            bar_date=event.get("bar_date"),
            level=event.get("level"),
        )
    elif displacement:
        structure = _answer(
            "结构是否因此转换",
            "no",
            f"没有。{disp_noun}已经出现，但随后 {STRUCTURE_LINK_BARS} 根内没有同向的 BOS 或 CHOCH。",
        )
    else:
        structure = _answer(
            "结构是否因此转换",
            "no",
            "没有。缺少扫单后的失衡或强势位移，后面即使出现结构事件，也不能算这次扫单造成的。",
        )

    if retest_value == "held" and zone:
        edge = "下沿" if direction == "bullish" else "上沿"
        conf = retest.get("confirmation") if isinstance(retest.get("confirmation"), dict) else {}
        conf_bit = (
            f"；出现日线确认形态「{conf.get('pattern_label')}」（{str(conf.get('bar_date') or '')[:10]}）"
            if conf.get("confirmed")
            else ""
        )
        retest_ans = _answer(
            "回踩是否成立",
            "held",
            (
                f"成立。结构确认后价格先离开{_zone_phrase(zone)}，再回到该区域，"
                f"收盘仍守在{edge}一侧{conf_bit}。"
            ),
            zone_kind=zone.get("kind"),
            zone_low=zone.get("low"),
            zone_high=zone.get("high"),
            confirmed=bool(conf.get("confirmed")),
            confirmation_pattern=conf.get("pattern"),
            confirmation_label=conf.get("pattern_label"),
        )
    elif retest_value == "failed" and zone:
        edge = "下沿" if direction == "bullish" else "上沿"
        verb = "跌破" if direction == "bullish" else "升破"
        retest_ans = _answer(
            "回踩是否成立",
            "failed",
            f"不成立。价格收盘{verb}{_zone_phrase(zone)}的{edge}，回踩失败。",
            zone_kind=zone.get("kind"),
            zone_low=zone.get("low"),
            zone_high=zone.get("high"),
        )
    elif retest_value in ("waiting", "waiting_left") and zone:
        if retest_value == "waiting_left":
            retest_text = f"尚未成立。价格已经离开{_zone_phrase(zone)}，还没有再回来。"
        else:
            retest_text = f"尚未成立。价格仍在{_zone_phrase(zone)}附近，还没有先离开再回踩。"
        retest_ans = _answer(
            "回踩是否成立",
            "waiting",
            retest_text,
            zone_kind=zone.get("kind"),
            zone_low=zone.get("low"),
            zone_high=zone.get("high"),
        )
    else:
        retest_ans = _answer(
            "回踩是否成立",
            "not_ready",
            "还谈不上。这次扫单还没有同时留下失衡并完成结构确认，没有可回踩的区域。",
        )

    target = chain.get("target") if isinstance(chain.get("target"), dict) else None
    if target and target.get("price") is not None:
        pool_like = {
            "price": target.get("price"),
            "kind": target.get("kind"),
            "side": target.get("side"),
            "date": target.get("date"),
        }
        phrase = _target_phrase(pool_like, close)
        if retest_value == "failed":
            text = f"{phrase}。回踩已经失败，这里只标出仍挂着的流动性，不再作为这笔扫单的进场目标。"
        elif retest_value not in ("held",):
            text = f"{phrase}。回踩尚未成立，这是该方向上仍挂着的流动性，不是已经确认的进场目标。"
        else:
            text = f"在{phrase}。"
        liquidity = _answer(
            "下一笔流动性在哪里",
            "found",
            text,
            price=target.get("price"),
            kind=target.get("kind"),
            side=target.get("side"),
            date=target.get("date"),
            distance_pct=target.get("distance_pct"),
        )
    else:
        liquidity = _answer(
            "下一笔流动性在哪里",
            "none",
            "这个方向上，现价之外已经没有未扫的摆动高点或低点。",
        )

    return {
        "imbalance_after_sweep": imbalance,
        "structure_shift": structure,
        "retest": retest_ans,
        "next_liquidity": liquidity,
    }


def _answers_without_sweep(
    pools: Sequence[Dict[str, Any]],
    ohlc: Sequence[Dict[str, Any]],
    close: float,
) -> Dict[str, Any]:
    target = _nearest_either(pools, ohlc, close) if ohlc else None
    if target is not None:
        text = (
            f"没有进行中的扫单。就现价而言，最近未扫流动性"
            f"{_target_phrase(target, close)}。这不是某次扫单推出的目标。"
        )
        liquidity = _answer(
            "下一笔流动性在哪里",
            "found",
            text,
            price=target.get("price"),
            kind=target.get("kind"),
            side=target.get("side"),
            date=target.get("date"),
            distance_pct=round(abs(float(target["price"]) - close) / close * 100.0, 3) if close else None,
        )
    else:
        liquidity = _answer(
            "下一笔流动性在哪里",
            "none",
            "没有扫单，窗口内也没有仍挂在现价外侧、且尚未被扫到的摆动流动性。",
        )
    return {
        "imbalance_after_sweep": _answer(
            "这次扫单之后有没有留下失衡",
            "no_sweep",
            "没有扫单。窗口内没有出现刺破摆动高点或低点后收盘收回，无法判断扫单后的失衡。",
        ),
        "structure_shift": _answer(
            "结构是否因此转换",
            "no_sweep",
            "没有扫单，不存在由扫单引起的结构转换。",
        ),
        "retest": _answer(
            "回踩是否成立",
            "not_ready",
            "还谈不上。没有扫单链，也就没有对应的回踩区。",
        ),
        "next_liquidity": liquidity,
    }


def _annotate_pools(
    pools: Sequence[Dict[str, Any]],
    ohlc: Sequence[Dict[str, Any]],
    sweeps: Sequence[Dict[str, Any]],
    close: float,
) -> List[Dict[str, Any]]:
    """给每个池标上未扫 / 已扫 / 已穿越。已扫之后又收盘穿越的，状态记为已穿越，并保留扫单日。"""
    sweep_map = {
        (s.get("pool_side"), s.get("pool_index"), s.get("pool_price")): s for s in sweeps
    }
    status_zh = {"open": "未扫", "swept": "已扫", "broken": "已穿越"}
    out: List[Dict[str, Any]] = []
    for pool in pools:
        level = _f(pool.get("price"))
        if level is None:
            continue
        sweep = sweep_map.get((pool.get("side"), pool.get("index"), pool.get("price")))
        status = "open"
        broken_date = None
        start = int(pool["index"]) + 1
        for bar in ohlc:
            if int(bar["index"]) < start:
                continue
            high = float(bar["high"])
            low = float(bar["low"])
            px = float(bar["close"])
            day = str(bar.get("date") or "")[:10]
            if pool.get("side") == "sell_side":
                swept_now = low < level and px > level
                broke = px < level
            else:
                swept_now = high > level and px < level
                broke = px > level
            if status == "open" and swept_now:
                status = "swept"
            if broke:
                status = "broken"
                broken_date = day or None
                break
        dist = abs(level - close) / close * 100.0 if close else None
        out.append(
            {
                **pool,
                "side_label": _SIDE_ZH.get(str(pool.get("side")), ""),
                "kind_label": _POOL_KIND_ZH.get(str(pool.get("kind")), ""),
                "status": status,
                "status_label": status_zh[status],
                "swept_date": None if sweep is None else str(sweep.get("bar_date") or "")[:10],
                "broken_date": broken_date,
                "distance_pct": round(dist, 3) if dist is not None else None,
            }
        )
    out.sort(
        key=lambda p: (
            {"open": 0, "swept": 1, "broken": 2}.get(str(p.get("status")), 9),
            float(p["distance_pct"]) if p.get("distance_pct") is not None else 1e9,
            -int(p.get("index") or 0),
        )
    )
    return out


def sweep_on_date(
    ohlc: Sequence[Dict[str, Any]],
    labeled: Sequence[Dict[str, Any]],
    day: str,
    *,
    confirm_right: int = 2,
    atr: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """目标日那根 K 上的扫单。同一根只保留刺得更深的一条。"""
    target = str(day or "")[:10]
    if not target or not ohlc:
        return None
    pools = _cluster_pools(labeled or [], atr)
    sweeps = _detect_sweeps(ohlc, pools, confirm_right=confirm_right, atr=atr)
    for sweep in reversed(sweeps):
        if str(sweep.get("bar_date") or "")[:10] == target:
            return sweep
    return None


def build_price_action_chain(
    ohlc: Sequence[Dict[str, Any]],
    labeled: Sequence[Dict[str, Any]],
    events: Sequence[Dict[str, Any]],
    order_blocks: Sequence[Dict[str, Any]],
    fvgs: Sequence[Dict[str, Any]],
    *,
    confirm_right: int = 2,
    atr: Optional[float] = None,
) -> Dict[str, Any]:
    """最近一次扫单的四个回答，并附上更早的若干条链。"""
    pools = _cluster_pools(labeled or [], atr)
    close = float(ohlc[-1]["close"]) if ohlc else 0.0
    sweeps = _detect_sweeps(ohlc or [], pools, confirm_right=confirm_right, atr=atr)
    annotated = _annotate_pools(pools, ohlc or [], sweeps, close)
    internal_pivots = _extract_internal_pivots(ohlc or [], labeled or [])
    chains = [
        _build_one_chain(
            sweep,
            ohlc=ohlc or [],
            events=events or [],
            order_blocks=order_blocks or [],
            fvgs=fvgs or [],
            pools=pools,
            close=close,
            atr=atr,
            internal_pivots=internal_pivots,
        )
        for sweep in sweeps
    ]
    recent = list(reversed(chains[-MAX_CHAINS:]))
    active = recent[0] if recent else None
    answers = (
        _answers_for_chain(active, close)
        if active is not None
        else _answers_without_sweep(pools, ohlc or [], close)
    )
    return {
        "active": active,
        "recent": recent,
        "answers": answers,
        "trade_plan": active.get("trade_plan") if active else None,
        "idm_hint": active.get("idm_hint") if active else {"detected": False, "mode": None, "mode_label": None},
        "sweeps": [_public_sweep(s) for s in reversed(sweeps)],
        "pools": annotated,
        "params": {
            "displacement_bars": DISPLACEMENT_BARS,
            "structure_link_bars": STRUCTURE_LINK_BARS,
            "equal_level_pct": EQUAL_LEVEL_PCT,
            "equal_level_atr_frac": EQUAL_LEVEL_ATR_FRAC,
            "impulse_atr_mult": IMPULSE_ATR_MULT,
            "impulse_min_body_pct": IMPULSE_MIN_BODY_PCT,
        },
    }
