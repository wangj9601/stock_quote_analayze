"""做小：总市值过滤。`match_mode=all` 时还要求流通股本达标。"""

from __future__ import annotations

from typing import Any, Dict, Optional


def calc_mv_yi(shares: Optional[float], close: Optional[float]) -> Optional[float]:
    """股本(股) × 收盘价 → 亿元。"""
    if shares is None or close is None:
        return None
    try:
        s = float(shares)
        c = float(close)
    except (TypeError, ValueError):
        return None
    if s <= 0 or c <= 0:
        return None
    return s * c / 1e8


def market_value_yi(raw: Any) -> Optional[float]:
    """行情表总市值换算成亿元。东财入库为元（通常远大于 100 万）；更小的正数视为已经是亿元。"""
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    if v >= 1_000_000:
        return v / 1e8
    return v


def finalize_share_info(info: Dict[str, Any], as_of_date: Optional[str]) -> Dict[str, Any]:
    """指定历史日期时，优先用实时行情历史市值；若缺失则保留股本，由下游按历史当日收盘价估算。"""
    if not as_of_date:
        return info
    if info.get("total_mv_yi") is None:
        info["circ_mv_yi"] = None
        if info.get("total_shares"):
            info["shares_source"] = "basic_info_asof_close"
        else:
            info["total_shares"] = None
            info["free_float_shares"] = None
            info["shares_source"] = "missing_asof"
    else:
        info["shares_source"] = "realtime_asof"
    return info


def calc_shares_yi(shares: Optional[float]) -> Optional[float]:
    """股本(股) → 亿股。"""
    if shares is None:
        return None
    try:
        s = float(shares)
    except (TypeError, ValueError):
        return None
    if s <= 0:
        return None
    return s / 1e8


def _parse_optional_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, str) and not val.strip():
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def is_st_or_delisting(name: Optional[str]) -> bool:
    """判断是否为 ST / *ST / 退市整理股。"""
    s = str(name or "").strip().upper()
    if not s:
        return False
    return "ST" in s or "退" in s


def evaluate_size(
    *,
    total_shares: Optional[float],
    free_float_shares: Optional[float],
    close: Optional[float],
    config: Dict[str, Any],
    total_mv_yi: Optional[float] = None,
    circ_mv_yi: Optional[float] = None,
    name: Optional[str] = None,
    avg_amount_20d_wan: Optional[float] = None,
) -> Dict[str, Any]:
    """做小过滤：总市值必须落在区间内，并支持 ST 与流动性（20 日均成交额）过滤。

    流通股本不再单独放行大市值。`match_mode=all` 时还要求流通股本达到下限。
    """
    size_cfg = (config or {}).get("size") or {}
    total_mv = market_value_yi(total_mv_yi) if total_mv_yi is not None else calc_mv_yi(total_shares, close)
    circ_mv = market_value_yi(circ_mv_yi) if circ_mv_yi is not None else calc_mv_yi(free_float_shares, close)
    circ_shares_yi = calc_shares_yi(free_float_shares)

    if bool(size_cfg.get("exclude_st", True)) and is_st_or_delisting(name):
        return {
            "size_ok": False,
            "total_mv": total_mv,
            "circ_mv": circ_mv,
            "circ_shares_yi": circ_shares_yi,
            "size_reason": "st_excluded",
        }

    min_amt_wan = _parse_optional_float(size_cfg.get("min_avg_amount_20d_wan"))
    if (
        min_amt_wan is not None
        and min_amt_wan > 0
        and avg_amount_20d_wan is not None
        and float(avg_amount_20d_wan) < min_amt_wan
    ):
        return {
            "size_ok": False,
            "total_mv": total_mv,
            "circ_mv": circ_mv,
            "circ_shares_yi": circ_shares_yi,
            "size_reason": "low_liquidity",
        }

    unknown = total_mv is None and circ_shares_yi is None
    exclude_unknown = bool(size_cfg.get("exclude_unknown_size", True))
    require_shares = bool(size_cfg.get("require_shares", True))

    if unknown:
        return {
            "size_ok": False if (exclude_unknown or require_shares) else None,
            "total_mv": None,
            "circ_mv": None,
            "circ_shares_yi": None,
            "size_reason": "unknown_shares",
        }

    t_min = float(size_cfg.get("total_mv_min_yi", 20))
    t_max = float(size_cfg.get("total_mv_max_yi", 300))
    s_min = float(size_cfg.get("circ_shares_min_yi", 5))
    s_max = _parse_optional_float(size_cfg.get("circ_shares_max_yi"))
    match_mode = str(size_cfg.get("match_mode") or "any").strip().lower()
    if match_mode not in ("any", "all"):
        match_mode = "any"

    total_ok = total_mv is not None and t_min <= total_mv <= t_max
    if circ_shares_yi is None:
        shares_ok = False
    elif s_max is None:
        shares_ok = circ_shares_yi > s_min
    else:
        shares_ok = s_min < circ_shares_yi <= s_max

    # 总市值是做小的硬条件。all 模式再要求流通股本达标。
    if total_mv is None:
        size_ok = False
        reason = "unknown_mv"
    elif match_mode == "all":
        size_ok = total_ok and shares_ok
        reason = "ok" if size_ok else "out_of_range"
    else:
        size_ok = total_ok
        reason = "total_ok" if size_ok else "out_of_range"

    return {
        "size_ok": bool(size_ok),
        "total_mv": total_mv,
        "circ_mv": circ_mv,
        "circ_shares_yi": circ_shares_yi,
        "size_reason": reason,
    }
