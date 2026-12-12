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


def zone_for_trade(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """给出交易参考价区：优先同向 OB，其次同向 FVG。"""
    direction = str(row.get("direction") or "").lower()
    if aligned_ob(row):
        lo, hi = _f(row.get("nearest_ob_low")), _f(row.get("nearest_ob_high"))
        if lo is None or hi is None:
            return None
        return {
            "kind": "ob",
            "direction": direction,
            "low": lo,
            "high": hi,
            "label": "同向活跃订单块",
        }
    if aligned_fvg(row):
        lo, hi = _f(row.get("nearest_fvg_low")), _f(row.get("nearest_fvg_high"))
        if lo is None or hi is None:
            return None
        return {
            "kind": "fvg",
            "direction": direction,
            "low": lo,
            "high": hi,
            "label": "同向未补 FVG",
        }
    return None


def classify_trade_grade(
    row: Dict[str, Any],
    *,
    min_abs_excess_pct: float = DEFAULT_MIN_ABS_EXCESS_PCT,
    allowed_grades: Optional[Sequence[str]] = None,
    include_bos_continuation: bool = DEFAULT_INCLUDE_BOS_CONTINUATION,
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

    if key in TRADE_CHOCH_KEYS:
        grade = GRADE_A if has_ob else GRADE_B
    else:
        # BOS：要求同向 OB，避免「延续 + 仅有缺口」过噪
        if not has_ob:
            return None, "bos_requires_aligned_ob"
        grade = GRADE_C

    allowed = {
        str(g).upper() for g in (allowed_grades or DEFAULT_ALLOWED_GRADES) if g
    } or set(DEFAULT_ALLOWED_GRADES)
    if include_bos_continuation:
        allowed = set(allowed) | {GRADE_C}
    if grade not in allowed:
        return None, f"grade_{grade}_not_allowed"

    zone = zone_for_trade(row)
    if zone is None:
        return None, "zone_incomplete"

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
) -> bool:
    payload, _ = classify_trade_grade(
        row,
        min_abs_excess_pct=min_abs_excess_pct,
        allowed_grades=allowed_grades,
        include_bos_continuation=include_bos_continuation,
    )
    return payload is not None


def enrich_trade_grade(
    row: Dict[str, Any],
    *,
    min_abs_excess_pct: float = DEFAULT_MIN_ABS_EXCESS_PCT,
    allowed_grades: Optional[Sequence[str]] = None,
    include_bos_continuation: bool = DEFAULT_INCLUDE_BOS_CONTINUATION,
) -> Optional[Dict[str, Any]]:
    """通过则返回浅拷贝并附加交易级字段；否则 None。"""
    payload, _ = classify_trade_grade(
        row,
        min_abs_excess_pct=min_abs_excess_pct,
        allowed_grades=allowed_grades,
        include_bos_continuation=include_bos_continuation,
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
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for row in rows or []:
        enriched = enrich_trade_grade(
            row,
            min_abs_excess_pct=min_abs_excess_pct,
            allowed_grades=allowed_grades,
            include_bos_continuation=include_bos_continuation,
        )
        if enriched:
            out.append(enriched)
    out.sort(
        key=lambda r: (
            str(r.get("trade_date") or ""),
            _GRADE_RANK.get(str(r.get("trade_grade") or ""), 9),
            -abs(_f(r.get("excess_pct")) or 0.0),
            str(r.get("code") or ""),
        ),
        reverse=True,
    )
    return out


def trade_grade_sql_predicates(
    *,
    min_abs_excess_pct: float = DEFAULT_MIN_ABS_EXCESS_PCT,
    include_bos_continuation: bool = DEFAULT_INCLUDE_BOS_CONTINUATION,
    param_prefix: str = "tg_",
) -> Tuple[str, Dict[str, Any]]:
    """供列表查询追加 WHERE 片段（PostgreSQL / SQLite 通用表达式）。"""
    p_excess = f"{param_prefix}min_excess"
    choch_zone = """
        event_key IN ('choch_bullish','choch_bearish')
        AND (
          (COALESCE(active_ob_count, 0) >= 1 AND nearest_ob_direction = direction)
          OR (COALESCE(open_fvg_count, 0) >= 1 AND nearest_fvg_direction = direction)
        )
    """
    bos_zone = """
        event_key IN ('bos_bullish','bos_bearish')
        AND COALESCE(active_ob_count, 0) >= 1
        AND nearest_ob_direction = direction
    """
    key_zone = f"({choch_zone}) OR ({bos_zone})" if include_bos_continuation else f"({choch_zone})"
    sql = f"""
    ABS(COALESCE(excess_pct, 0)) >= :{p_excess}
    AND ({key_zone})
    """
    return sql, {p_excess: float(min_abs_excess_pct)}
