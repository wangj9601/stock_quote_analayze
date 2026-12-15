# -*- coding: utf-8 -*-
"""交易级 SMC：在宽事件之上再收窄，服务交易观察，不改批算入库口径。

定位
----
- 宽事件（`smc_structure_events` 全量）：复盘 / 扫描 / 启动观察前置，可偏密。
- 交易级（本模块）：少而准，必须有同向价区，排除未确认位移。

等级
----
- S：CHOCH + 同向活跃 OB + 近期同向流动性扫单（扫单反转共振，最高优先）
- A：CHOCH + 同向活跃 OB（优先）
- B：CHOCH + 同向未补 FVG（无合格 OB）
- C：BOS 延续 + 同向活跃 OB
- 不收录：`structure_shift_unconfirmed`；BOS 仅有 FVG 无 OB；无同向价区；破位超幅过弱。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

# 交易级允许的事件键
TRADE_CHOCH_KEYS = frozenset({"choch_bullish", "choch_bearish"})
TRADE_BOS_KEYS = frozenset({"bos_bullish", "bos_bearish"})
TRADE_EVENT_KEYS = TRADE_CHOCH_KEYS | TRADE_BOS_KEYS

# 破位超幅下限（百分点，与库字段 excess_pct 同单位）
DEFAULT_MIN_ABS_EXCESS_PCT = 0.8
# 同向 OB/FVG 距事件收盘价的默认最大距离（百分点）；超过该距离的远端历史价区不评交易级
DEFAULT_MAX_ZONE_DISTANCE_PCT = 10.0
# S 级扫单回溯自然日上限（约覆盖 8~10 个交易日，与 STRUCTURE_LINK_BARS=8 对齐）
DEFAULT_SWEEP_LOOKBACK_DAYS = 14

GRADE_S = "S"
GRADE_A = "A"
GRADE_B = "B"
GRADE_C = "C"
# 默认只收 CHOCH（S/A/B）；BOS 延续（C）需显式打开，否则仍偏密、不适合交易观察
DEFAULT_ALLOWED_GRADES = frozenset({GRADE_S, GRADE_A, GRADE_B})
DEFAULT_INCLUDE_BOS_CONTINUATION = False

_GRADE_RANK = {GRADE_S: 0, GRADE_A: 1, GRADE_B: 2, GRADE_C: 3}


def grade_rank(grade: Any) -> int:
    """交易等级排序权重：S(0) < A(1) < B(2) < C(3) < 其他(9)。"""
    return _GRADE_RANK.get(str(grade or "").strip().upper(), 9)


def _as_date(v: Any) -> Optional[date]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()[:10]
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _normalize_sweep_candidate(
    raw: Dict[str, Any],
    *,
    direction: str,
    event_date: Optional[date],
    lookback_days: int,
) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    s_dir = str(raw.get("direction") or "").strip().lower()
    if s_dir != direction:
        return None
    s_date = _as_date(raw.get("trade_date") or raw.get("bar_date"))
    if s_date is None:
        return None
    if event_date is not None:
        delta = (event_date - s_date).days
        if delta < 0 or delta > max(0, int(lookback_days)):
            return None
    return {
        "trade_date": s_date.isoformat(),
        "direction": s_dir,
        "pool_side": raw.get("pool_side"),
        "pool_kind": raw.get("pool_kind"),
        "pool_price": _f(raw.get("pool_price") if raw.get("pool_price") is not None else raw.get("level")),
        "pool_date": (_as_date(raw.get("pool_date")).isoformat() if _as_date(raw.get("pool_date")) else None),
        "penetration_pct": _f(raw.get("penetration_pct")),
    }


def _extract_prior_sweep(
    row: Dict[str, Any],
    *,
    direction: str,
    lookback_days: int = DEFAULT_SWEEP_LOOKBACK_DAYS,
) -> Optional[Dict[str, Any]]:
    """提取事件日前 lookback_days 自然日内的同向有效扫单（优先 recent_sweep，回退 detail.price_action）。"""
    event_date = _as_date(row.get("trade_date") or row.get("bar_date"))
    direct = row.get("recent_sweep")
    if isinstance(direct, dict):
        hit = _normalize_sweep_candidate(
            direct,
            direction=direction,
            event_date=event_date,
            lookback_days=lookback_days,
        )
        if hit is not None:
            return hit

    detail = row.get("detail")
    if isinstance(detail, dict):
        pa = detail.get("price_action")
        if isinstance(pa, dict):
            sweeps = pa.get("sweeps")
            if isinstance(sweeps, list):
                matches: List[Dict[str, Any]] = []
                for sw in sweeps:
                    hit = _normalize_sweep_candidate(
                        sw,
                        direction=direction,
                        event_date=event_date,
                        lookback_days=lookback_days,
                    )
                    if hit is not None:
                        matches.append(hit)
                if matches:
                    return max(matches, key=lambda m: str(m.get("trade_date") or ""))
    return None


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
    sweep_lookback_days: int = DEFAULT_SWEEP_LOOKBACK_DAYS,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """判定是否交易级。

    Returns
    -------
    (payload, reject_reason)
        通过时 payload 含 trade_grade / trade_side / zone / sweep_resonance 等；失败时 reason 非空。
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

    prior_sweep: Optional[Dict[str, Any]] = None
    zone: Optional[Dict[str, Any]] = None
    if key in TRADE_CHOCH_KEYS:
        if ob_ok:
            prior_sweep = _extract_prior_sweep(
                row, direction=direction, lookback_days=sweep_lookback_days
            )
            grade = GRADE_S if prior_sweep is not None else GRADE_A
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
    sweep_resonance = grade == GRADE_S and prior_sweep is not None
    if sweep_resonance and prior_sweep is not None:
        sweep_verb = "扫低" if direction == "bullish" else "扫高"
        px_txt = (
            f" {prior_sweep['pool_price']}"
            if prior_sweep.get("pool_price") is not None
            else ""
        )
        hint = (
            f"{side_zh} · 等级S（扫单反转共振） · {zone['label']} "
            f"[{zone['low']}–{zone['high']}]；"
            f"前置{sweep_verb}{px_txt}（{prior_sweep['trade_date']}）；"
            "不自动下单，需人工确认风控。"
        )
    else:
        hint = (
            f"{side_zh} · 等级{grade} · {zone['label']} "
            f"[{zone['low']}–{zone['high']}]；"
            "不自动下单，需人工确认风控。"
        )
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
            "sweep_resonance": sweep_resonance,
            "prior_sweep_date": prior_sweep["trade_date"] if prior_sweep else None,
            "prior_sweep_pool_kind": prior_sweep.get("pool_kind") if prior_sweep else None,
            "prior_sweep_pool_price": prior_sweep.get("pool_price") if prior_sweep else None,
            "prior_sweep_penetration_pct": prior_sweep.get("penetration_pct") if prior_sweep else None,
            "trade_hint": hint,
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
    sweep_lookback_days: int = DEFAULT_SWEEP_LOOKBACK_DAYS,
) -> bool:
    payload, _ = classify_trade_grade(
        row,
        min_abs_excess_pct=min_abs_excess_pct,
        allowed_grades=allowed_grades,
        include_bos_continuation=include_bos_continuation,
        max_zone_distance_pct=max_zone_distance_pct,
        sweep_lookback_days=sweep_lookback_days,
    )
    return payload is not None


def enrich_trade_grade(
    row: Dict[str, Any],
    *,
    min_abs_excess_pct: float = DEFAULT_MIN_ABS_EXCESS_PCT,
    allowed_grades: Optional[Sequence[str]] = None,
    include_bos_continuation: bool = DEFAULT_INCLUDE_BOS_CONTINUATION,
    max_zone_distance_pct: Optional[float] = DEFAULT_MAX_ZONE_DISTANCE_PCT,
    sweep_lookback_days: int = DEFAULT_SWEEP_LOOKBACK_DAYS,
) -> Optional[Dict[str, Any]]:
    """通过则返回浅拷贝并附加交易级字段；否则 None。"""
    payload, _ = classify_trade_grade(
        row,
        min_abs_excess_pct=min_abs_excess_pct,
        allowed_grades=allowed_grades,
        include_bos_continuation=include_bos_continuation,
        max_zone_distance_pct=max_zone_distance_pct,
        sweep_lookback_days=sweep_lookback_days,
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
    sweep_lookback_days: int = DEFAULT_SWEEP_LOOKBACK_DAYS,
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for row in rows or []:
        enriched = enrich_trade_grade(
            row,
            min_abs_excess_pct=min_abs_excess_pct,
            allowed_grades=allowed_grades,
            include_bos_continuation=include_bos_continuation,
            max_zone_distance_pct=max_zone_distance_pct,
            sweep_lookback_days=sweep_lookback_days,
        )
        if enriched:
            out.append(enriched)
    # 按日期倒序，同日内按等级 S>A>B>C、破位超幅从大到小、代码升序排列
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
    only_grade_s: bool = False,
    sweep_lookback_days: int = DEFAULT_SWEEP_LOOKBACK_DAYS,
    is_pg: bool = True,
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

    if only_grade_s:
        lookback = max(0, int(sweep_lookback_days))
        if is_pg:
            p_days = f"{param_prefix}sweep_days"
            params[p_days] = lookback
            date_lower_expr = f"(smc_structure_events.trade_date - CAST(:{p_days} AS integer))"
        else:
            p_days = f"{param_prefix}sweep_days_sqlite"
            params[p_days] = f"-{lookback} days"
            date_lower_expr = f"date(smc_structure_events.trade_date, :{p_days})"
        sweep_exists = f"""
            EXISTS (
                SELECT 1
                FROM smc_liquidity_sweeps s
                WHERE s.code = smc_structure_events.code
                  AND s.market_type = smc_structure_events.market_type
                  AND s.period = smc_structure_events.period
                  AND s.direction = smc_structure_events.direction
                  AND s.trade_date <= smc_structure_events.trade_date
                  AND s.trade_date >= {date_lower_expr}
            )
        """
        key_zone = f"""(
            event_key IN ('choch_bullish','choch_bearish')
            AND COALESCE(active_ob_count, 0) >= 1
            AND nearest_ob_direction = direction
            AND {ob_dist}
            AND {sweep_exists}
        )"""
    else:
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
