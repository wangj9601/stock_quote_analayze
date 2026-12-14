# -*- coding: utf-8 -*-
"""交易级 SMC：在宽事件之上再收窄，服务交易观察，不改批算入库口径。

定位
----
- 宽事件（`smc_structure_events` 全量）：复盘 / 扫描 / 启动观察前置，可偏密。
- 交易级（本模块）：少而准，必须有同向价区，排除未确认位移。

等级
----
- A：CHOCH + 同向活跃 OB（优先）
- B：CHOCH + 同向未补 FVG（无合格 OB）
- C：BOS 延续 + 同向活跃 OB
- 不收录：`structure_shift_unconfirmed`；BOS 仅有 FVG 无 OB；无同向价区；破位超幅过弱。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

# 交易级允许的事件键
TRADE_CHOCH_KEYS = frozenset({"choch_bullish", "choch_bearish"})
TRADE_BOS_KEYS = frozenset({"bos_bullish", "bos_bearish"})
TRADE_EVENT_KEYS = TRADE_CHOCH_KEYS | TRADE_BOS_KEYS

# 破位超幅下限（百分点，与库字段 excess_pct 同单位）
DEFAULT_MIN_ABS_EXCESS_PCT = 0.8
# 同向 OB/FVG 距事件收盘价的默认最大距离（百分点）；超过该距离的远端历史价区不评交易级
DEFAULT_MAX_ZONE_DISTANCE_PCT = 10.0

GRADE_A = "A"
GRADE_B = "B"
GRADE_C = "C"
# 默认只收 CHOCH（A/B）；BOS 延续（C）需显式打开，否则仍偏密、不适合交易观察
DEFAULT_ALLOWED_GRADES = frozenset({GRADE_A, GRADE_B})
DEFAULT_INCLUDE_BOS_CONTINUATION = False

_GRADE_RANK = {GRADE_A: 0, GRADE_B: 1, GRADE_C: 2}


def _f(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _i(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def aligned_ob(row: Dict[str, Any]) -> bool:
    direction = str(row.get("direction") or "").lower()
    if direction not in ("bullish", "bearish"):
        return False
    if _i(row.get("active_ob_count")) < 1:
        return False
    return str(row.get("nearest_ob_direction") or "").lower() == direction


def aligned_fvg(row: Dict[str, Any]) -> bool:
    direction = str(row.get("direction") or "").lower()
    if direction not in ("bullish", "bearish"):
        return False
    if _i(row.get("open_fvg_count")) < 1:
        return False
    return str(row.get("nearest_fvg_direction") or "").lower() == direction


def zone_distance_pct(
    close: Any, low: Any, high: Any
) -> Optional[float]:
    """收盘价到区间 [low, high] 的距离百分比（在区间内为 0）。缺收盘或无效价位返回 None。"""
    c = _f(close)
    lo = _f(low)
    hi = _f(high)
    if c is None or c <= 0 or lo is None or hi is None:
        return None
    if lo > hi:
        lo, hi = hi, lo
    if c < lo:
        return round((lo - c) / c * 100.0, 3)
    if c > hi:
        return round((c - hi) / c * 100.0, 3)
    return 0.0


def _zone_within_distance(
    row: Dict[str, Any],
    lo: Optional[float],
    hi: Optional[float],
    max_distance_pct: Optional[float],
) -> Tuple[bool, Optional[float]]:
    dist = zone_distance_pct(row.get("close"), lo, hi)
    if max_distance_pct is None or dist is None:
        return True, dist
    return dist <= float(max_distance_pct), dist


def zone_for_trade(
    row: Dict[str, Any],
    *,
    max_zone_distance_pct: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """给出交易参考价区：优先同向 OB，其次同向 FVG。"""
    direction = str(row.get("direction") or "").lower()
    if aligned_ob(row):
        lo, hi = _f(row.get("nearest_ob_low")), _f(row.get("nearest_ob_high"))
        if lo is not None and hi is not None:
            ok, dist = _zone_within_distance(row, lo, hi, max_zone_distance_pct)
            if ok:
                return {
                    "kind": "ob",
                    "direction": direction,
                    "low": lo,
                    "high": hi,
                    "distance_pct": dist,
                    "label": "同向活跃订单块",
                }
    if aligned_fvg(row):
        lo, hi = _f(row.get("nearest_fvg_low")), _f(row.get("nearest_fvg_high"))
        if lo is not None and hi is not None:
            ok, dist = _zone_within_distance(row, lo, hi, max_zone_distance_pct)
            if ok:
                return {
                    "kind": "fvg",
                    "direction": direction,
                    "low": lo,
                    "high": hi,
                    "distance_pct": dist,
                    "label": "同向未补 FVG",
                }
    return None


def classify_trade_grade(
    row: Dict[str, Any],
    *,
    min_abs_excess_pct: float = DEFAULT_MIN_ABS_EXCESS_PCT,
    allowed_grades: Optional[Sequence[str]] = None,
    include_bos_continuation: bool = DEFAULT_INCLUDE_BOS_CONTINUATION,
    max_zone_distance_pct: Optional[float] = DEFAULT_MAX_ZONE_DISTANCE_PCT,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """判定是否交易级。

    Returns
    -------
    (payload, reject_reason)
        通过时 payload 含 trade_grade / trade_side / zone 等；失败时 reason 非空。
    """
    key = str(row.get("event_key") or "").strip().lower()
    if key not in TRADE_EVENT_KEYS:
        return None, "event_key_not_tradeable"
    if key in TRADE_BOS_KEYS and not include_bos_continuation:
        return None, "bos_continuation_disabled"

    excess = _f(row.get("excess_pct"))
    if excess is None or abs(excess) < float(min_abs_excess_pct):
        return None, "excess_too_small"

    direction = str(row.get("direction") or "").lower()
    if direction not in ("bullish", "bearish"):
        return None, "bad_direction"

    has_ob = aligned_ob(row)
    has_fvg = aligned_fvg(row)
    if not has_ob and not has_fvg:
        return None, "no_aligned_zone"

    ob_lo, ob_hi = _f(row.get("nearest_ob_low")), _f(row.get("nearest_ob_high"))
    fvg_lo, fvg_hi = _f(row.get("nearest_fvg_low")), _f(row.get("nearest_fvg_high"))
    ob_complete = has_ob and ob_lo is not None and ob_hi is not None
    fvg_complete = has_fvg and fvg_lo is not None and fvg_hi is not None
    ob_ok, ob_dist = (
        _zone_within_distance(row, ob_lo, ob_hi, max_zone_distance_pct)
        if ob_complete
        else (False, None)
    )
    fvg_ok, fvg_dist = (
        _zone_within_distance(row, fvg_lo, fvg_hi, max_zone_distance_pct)
        if fvg_complete
        else (False, None)
    )

    zone: Optional[Dict[str, Any]] = None
    if key in TRADE_CHOCH_KEYS:
        if ob_ok:
            grade = GRADE_A
            zone = {
                "kind": "ob",
                "direction": direction,
                "low": ob_lo,
                "high": ob_hi,
                "distance_pct": ob_dist,
                "label": "同向活跃订单块",
            }
        elif fvg_ok:
            grade = GRADE_B
            zone = {
                "kind": "fvg",
                "direction": direction,
                "low": fvg_lo,
                "high": fvg_hi,
                "distance_pct": fvg_dist,
                "label": "同向未补 FVG",
            }
        elif ob_complete or fvg_complete:
            return None, "zone_too_far"
        else:
            return None, "zone_incomplete"
    else:
        # BOS：要求同向 OB，避免「延续 + 仅有缺口」过噪
        if not has_ob:
            return None, "bos_requires_aligned_ob"
        if not ob_complete:
            return None, "zone_incomplete"
        if not ob_ok:
            return None, "zone_too_far"
        grade = GRADE_C
        zone = {
            "kind": "ob",
            "direction": direction,
            "low": ob_lo,
            "high": ob_hi,
            "distance_pct": ob_dist,
            "label": "同向活跃订单块",
        }

    allowed = {
        str(g).upper() for g in (allowed_grades or DEFAULT_ALLOWED_GRADES) if g
    } or set(DEFAULT_ALLOWED_GRADES)
    if include_bos_continuation:
        allowed = set(allowed) | {GRADE_C}
    if grade not in allowed:
        return None, f"grade_{grade}_not_allowed"

    side = "long" if direction == "bullish" else "short"
    side_zh = "做多观察" if side == "long" else "做空/回避观察"
    return (
        {
            "trade_grade": grade,
            "trade_side": side,
            "trade_side_label": side_zh,
            "trade_zone_kind": zone["kind"],
            "trade_zone_low": zone["low"],
            "trade_zone_high": zone["high"],
            "trade_zone_distance_pct": zone.get("distance_pct"),
            "trade_zone_label": zone["label"],
            "trade_hint": (
                f"{side_zh} · 等级{grade} · {zone['label']} "
                f"[{zone['low']}–{zone['high']}]；"
                "不自动下单，需人工确认风控。"
            ),
        },
        None,
    )


def is_trade_grade(
    row: Dict[str, Any],
    *,
    min_abs_excess_pct: float = DEFAULT_MIN_ABS_EXCESS_PCT,
    allowed_grades: Optional[Sequence[str]] = None,
    include_bos_continuation: bool = DEFAULT_INCLUDE_BOS_CONTINUATION,
    max_zone_distance_pct: Optional[float] = DEFAULT_MAX_ZONE_DISTANCE_PCT,
) -> bool:
    payload, _ = classify_trade_grade(
        row,
        min_abs_excess_pct=min_abs_excess_pct,
        allowed_grades=allowed_grades,
        include_bos_continuation=include_bos_continuation,
        max_zone_distance_pct=max_zone_distance_pct,
    )
    return payload is not None


def enrich_trade_grade(
    row: Dict[str, Any],
    *,
    min_abs_excess_pct: float = DEFAULT_MIN_ABS_EXCESS_PCT,
    allowed_grades: Optional[Sequence[str]] = None,
    include_bos_continuation: bool = DEFAULT_INCLUDE_BOS_CONTINUATION,
    max_zone_distance_pct: Optional[float] = DEFAULT_MAX_ZONE_DISTANCE_PCT,
) -> Optional[Dict[str, Any]]:
    """通过则返回浅拷贝并附加交易级字段；否则 None。"""
    payload, _ = classify_trade_grade(
        row,
        min_abs_excess_pct=min_abs_excess_pct,
        allowed_grades=allowed_grades,
        include_bos_continuation=include_bos_continuation,
        max_zone_distance_pct=max_zone_distance_pct,
    )
    if not payload:
        return None
    out = dict(row)
    out.update(payload)
    return out


def filter_trade_grade_rows(
    rows: Sequence[Dict[str, Any]],
    *,
    min_abs_excess_pct: float = DEFAULT_MIN_ABS_EXCESS_PCT,
    allowed_grades: Optional[Sequence[str]] = None,
    include_bos_continuation: bool = DEFAULT_INCLUDE_BOS_CONTINUATION,
    max_zone_distance_pct: Optional[float] = DEFAULT_MAX_ZONE_DISTANCE_PCT,
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for row in rows or []:
        enriched = enrich_trade_grade(
            row,
            min_abs_excess_pct=min_abs_excess_pct,
            allowed_grades=allowed_grades,
            include_bos_continuation=include_bos_continuation,
            max_zone_distance_pct=max_zone_distance_pct,
        )
        if enriched:
            out.append(enriched)
    # 按日期倒序，同日内按等级 A>B>C、破位超幅从大到小、代码升序排列
    out.sort(
        key=lambda r: (
            _GRADE_RANK.get(str(r.get("trade_grade") or ""), 9),
            -abs(_f(r.get("excess_pct")) or 0.0),
            str(r.get("code") or ""),
        )
    )
    out.sort(key=lambda r: str(r.get("trade_date") or ""), reverse=True)
    return out


def trade_grade_sql_predicates(
    *,
    min_abs_excess_pct: float = DEFAULT_MIN_ABS_EXCESS_PCT,
    include_bos_continuation: bool = DEFAULT_INCLUDE_BOS_CONTINUATION,
    max_zone_distance_pct: Optional[float] = DEFAULT_MAX_ZONE_DISTANCE_PCT,
    param_prefix: str = "tg_",
) -> Tuple[str, Dict[str, Any]]:
    """供列表查询追加 WHERE 片段（PostgreSQL / SQLite 通用表达式）。"""
    p_excess = f"{param_prefix}min_excess"
    p_dist = f"{param_prefix}max_zone_dist"
    params: Dict[str, Any] = {p_excess: float(min_abs_excess_pct)}

    def _dist_clause(lo_col: str, hi_col: str) -> str:
        if max_zone_distance_pct is None:
            return "1 = 1"
        return f"""(
          close IS NULL OR close <= 0
          OR (
            {lo_col} IS NOT NULL AND {hi_col} IS NOT NULL
            AND CASE
              WHEN close < {lo_col} THEN ({lo_col} - close) / close * 100.0
              WHEN close > {hi_col} THEN (close - {hi_col}) / close * 100.0
              ELSE 0.0
            END <= :{p_dist}
          )
        )"""

    if max_zone_distance_pct is not None:
        params[p_dist] = float(max_zone_distance_pct)

    ob_dist = _dist_clause("nearest_ob_low", "nearest_ob_high")
    fvg_dist = _dist_clause("nearest_fvg_low", "nearest_fvg_high")
    choch_zone = f"""
        event_key IN ('choch_bullish','choch_bearish')
        AND (
          (COALESCE(active_ob_count, 0) >= 1 AND nearest_ob_direction = direction AND {ob_dist})
          OR (COALESCE(open_fvg_count, 0) >= 1 AND nearest_fvg_direction = direction AND {fvg_dist})
        )
    """
    bos_zone = f"""
        event_key IN ('bos_bullish','bos_bearish')
        AND COALESCE(active_ob_count, 0) >= 1
        AND nearest_ob_direction = direction
        AND {ob_dist}
    """
    key_zone = f"({choch_zone}) OR ({bos_zone})" if include_bos_continuation else f"({choch_zone})"
    sql = f"""
    ABS(COALESCE(excess_pct, 0)) >= :{p_excess}
    AND ({key_zone})
    """
    return sql, params
