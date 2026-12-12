# -*- coding: utf-8 -*-
"""矩形箱体震荡：近端高低枢轴近似平行通道，非收敛三角。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .pivots import extract_pivot_sequence, linreg_slope
from .rules import SLOPE_UNIT_NOTE, bars_wilder_atr, breakout_mults, consolidation_status
from .schema import fmt_px, make_hit

# 近端枢轴窗口
_PIVOT_N = 4
# 上下沿斜率相对中枢的「走平」阈值（元/索引）
_FLAT_FRAC = 0.0008
# 平行：|hs-ls| 相对中价容差（再乘索引跨度量级用绝对阈值兜底）
_PARALLEL_SLOPE_FRAC = 0.0012
# 宽度变化：相对首宽，既不能明显收敛（三角），也不能剧烈扩张
_WIDTH_MIN_RATIO = 0.88
_WIDTH_MAX_RATIO = 1.18
# 箱体振幅相对中价
_RANGE_MIN_PCT = 0.025
_RANGE_MAX_PCT = 0.38
# 触边上沿/下沿次数（收盘或影线）
_MIN_TOUCHES_EACH = 2
_TOUCH_TOL_PCT = 0.012


def _closes(bars: Sequence[Dict[str, Any]]) -> List[float]:
    out: List[float] = []
    for b in bars:
        try:
            c = float(b.get("close"))
            if c == c:
                out.append(c)
        except (TypeError, ValueError):
            continue
    return out


def _f(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x:
        return None
    return x


def _count_bound_touches(
    bars: Sequence[Dict[str, Any]],
    *,
    upper: float,
    lower: float,
    start_idx: int,
    tol_pct: float = _TOUCH_TOL_PCT,
) -> Tuple[int, int]:
    """统计窗口内对上沿/下沿的触碰次数（收盘贴近或影线刺到）。"""
    up_n = 0
    lo_n = 0
    if upper <= 0 or lower <= 0 or upper <= lower:
        return 0, 0
    for i, b in enumerate(bars):
        if i < start_idx:
            continue
        c = _f(b.get("close"))
        h = _f(b.get("high"))
        l = _f(b.get("low"))
        if c is None:
            continue
        if abs(c - upper) / upper <= tol_pct or (h is not None and h >= upper * (1.0 - tol_pct)):
            up_n += 1
        if abs(c - lower) / lower <= tol_pct or (l is not None and l <= lower * (1.0 + tol_pct)):
            lo_n += 1
    return up_n, lo_n


def detect_range_box(
    bars: Sequence[Dict[str, Any]],
    pivots: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """识别近端矩形箱体震荡。

    条件概要：
    - 近端 ≥3 高 + ≥3 低枢轴；
    - 上下沿斜率近似走平或相互平行（非三角收敛）；
    - 箱体宽度稳定、振幅适中；
    - 上下沿均有多次触碰；
    - 状态：箱内 forming；有效上破/下破 confirmed（双向突破均可）。
    """
    seq = [b for b in (bars or []) if isinstance(b, dict)]
    if len(seq) < 40:
        return []

    piv = pivots if pivots is not None else extract_pivot_sequence(seq)
    highs = [p for p in piv if p.get("kind") == "high"]
    lows = [p for p in piv if p.get("kind") == "low"]
    if len(highs) < 3 or len(lows) < 3:
        return []

    hi = highs[-_PIVOT_N:]
    lo = lows[-_PIVOT_N:]
    if len(hi) < 3 or len(lo) < 3:
        return []

    hx = [float(p["index"]) for p in hi]
    hy = [float(p["price"]) for p in hi]
    lx = [float(p["index"]) for p in lo]
    ly = [float(p["price"]) for p in lo]
    hs = linreg_slope(hx, hy)
    ls = linreg_slope(lx, ly)
    if hs is None or ls is None:
        return []

    first_hi, first_lo = hy[0], ly[0]
    last_hi, last_lo = hy[-1], ly[-1]
    if min(first_hi, first_lo, last_hi, last_lo) <= 0:
        return []
    if last_hi <= last_lo:
        return []

    mid = (last_hi + last_lo) / 2.0
    first_width = abs(first_hi - first_lo)
    last_width = abs(last_hi - last_lo)
    if first_width <= 0 or last_width <= 0:
        return []

    # 拒绝明显收敛（留给三角族）与剧烈扩张
    width_ratio = last_width / first_width
    if width_ratio < _WIDTH_MIN_RATIO or width_ratio > _WIDTH_MAX_RATIO:
        return []

    range_pct = last_width / mid
    if range_pct < _RANGE_MIN_PCT or range_pct > _RANGE_MAX_PCT:
        return []

    flat_thr = abs(mid) * _FLAT_FRAC
    parallel_thr = abs(mid) * _PARALLEL_SLOPE_FRAC
    both_flat = abs(hs) < flat_thr and abs(ls) < flat_thr
    parallel = abs(hs - ls) <= parallel_thr
    # 同向缓移也可：斜率同号且平行
    same_sign_drift = (hs * ls >= 0) and parallel and abs(hs) < flat_thr * 3
    if not (both_flat or parallel or same_sign_drift):
        return []

    # 枢轴窗口起点：最早参与拟合的高/低索引
    start_idx = int(min(hx[0], lx[0]))
    start_idx = max(0, min(start_idx, len(seq) - 1))
    up_touches, lo_touches = _count_bound_touches(
        seq, upper=last_hi, lower=last_lo, start_idx=start_idx
    )
    if up_touches < _MIN_TOUCHES_EACH or lo_touches < _MIN_TOUCHES_EACH:
        return []

    closes = _closes(seq)
    if not closes:
        return []
    last_c = closes[-1]

    atr = bars_wilder_atr(seq)
    # 箱体：任一方向有效突破均确认；反向脱离不适用（双向预期）
    status, st_note = consolidation_status(
        last_c, last_hi, last_lo, expect_up=True, expect_down=True, atr=atr
    )
    up_m, down_m = breakout_mults(last_hi, last_lo, atr)

    if status == "confirmed":
        conf = 0.62
    else:
        conf = 0.50
    # 触碰与平行度加权
    touch_bonus = min(0.12, 0.02 * (up_touches + lo_touches - 4))
    flat_bonus = 0.06 if both_flat else (0.03 if parallel else 0.0)
    # 宽度越稳越高
    stability = 1.0 - min(0.2, abs(1.0 - width_ratio))
    conf = min(0.85, conf + touch_bonus + flat_bonus + max(0.0, stability - 0.9) * 0.5)

    label = "箱体震荡"
    reason = (
        f"{label} 振幅约{round(range_pct * 100, 1)}%"
        f" {fmt_px('上沿', round(last_hi, 4), hi[-1].get('date'))}"
        f" {fmt_px('下沿', round(last_lo, 4), lo[-1].get('date'))}"
        f" 上沿斜率={round(hs, 6)}{SLOPE_UNIT_NOTE}"
        f" 下沿斜率={round(ls, 6)}{SLOPE_UNIT_NOTE}"
        f" 触边上{up_touches}/下{lo_touches}"
    )
    if st_note:
        reason = f"{reason} {st_note}"

    box_high = round(float(last_hi), 4)
    box_low = round(float(last_lo), 4)
    key_levels: Dict[str, Any] = {
        "upper": box_high,
        "lower": box_low,
        "box_high": box_high,
        "box_low": box_low,
        "mid": round(mid, 4),
        "last_close": round(last_c, 4),
        "upper_slope": round(hs, 8),
        "lower_slope": round(ls, 8),
        "slope_unit": SLOPE_UNIT_NOTE,
        "range_pct": round(range_pct * 100.0, 1),
        "width_ratio": round(width_ratio, 3),
        "breakout_up_mult": round(up_m, 6),
        "breakout_down_mult": round(down_m, 6),
        "range_label": label,
        "range_box": True,
        "touch_upper": up_touches,
        "touch_lower": lo_touches,
    }

    return [
        make_hit(
            pattern_family="range_box",
            pattern_type="range_box",
            status=status,
            confidence=conf,
            reason=reason,
            key_levels=key_levels,
            pivots=[
                *[{"role": "high", "date": p.get("date"), "price": p["price"]} for p in hi[-3:]],
                *[{"role": "low", "date": p.get("date"), "price": p["price"]} for p in lo[-3:]],
            ],
            extra={
                "range_box": True,
                "box_high": box_high,
                "box_low": box_low,
                "range_label": label,
            },
        )
    ]
