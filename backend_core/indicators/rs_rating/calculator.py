"""多周期加权 RS_Raw 与截面百分位评级。"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import RS_WEIGHTS, RS_WINDOWS


def _safe_float(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def roc(closes_asc: Sequence[float], window: int) -> Optional[float]:
    """
    ROC(n) = P_t / P_{t-n} - 1。
    closes_asc：按交易日升序的收盘价；需要至少 window+1 根。
    """
    n = int(window)
    if n < 1 or len(closes_asc) < n + 1:
        return None
    p_t = _safe_float(closes_asc[-1])
    p_prev = _safe_float(closes_asc[-(n + 1)])
    if p_t is None or p_prev is None or p_prev <= 0:
        return None
    return p_t / p_prev - 1.0


def compute_rs_raw(
    closes_asc: Sequence[float],
    *,
    windows: Sequence[int] = RS_WINDOWS,
    weights: Sequence[float] = RS_WEIGHTS,
) -> Optional[Dict[str, Any]]:
    """计算单票 RS_Raw 与各窗口 ROC；任一窗口缺失则返回 None。"""
    wins = list(windows)
    wts = list(weights)
    if len(wins) != len(wts) or not wins:
        return None
    rocs: List[float] = []
    detail: Dict[str, float] = {}
    for w in wins:
        r = roc(closes_asc, w)
        if r is None:
            return None
        rocs.append(r)
        detail[f"roc_{w}"] = float(r)
    raw = sum(float(wt) * float(r) for wt, r in zip(wts, rocs))
    return {
        "rs_raw": float(raw),
        **detail,
    }


def percentile_ranks_0_1(values: Sequence[Optional[float]]) -> List[Optional[float]]:
    """截面百分位 [0, 1]；并列取平均秩。None 保持 None。"""
    indexed = [(i, _safe_float(v)) for i, v in enumerate(values)]
    valid = [(i, v) for i, v in indexed if v is not None]
    out: List[Optional[float]] = [None] * len(values)
    n = len(valid)
    if n == 0:
        return out
    if n == 1:
        out[valid[0][0]] = 1.0
        return out
    valid.sort(key=lambda x: x[1])
    i = 0
    while i < n:
        j = i
        while j + 1 < n and valid[j + 1][1] == valid[i][1]:
            j += 1
        avg_rank = (i + j) / 2.0  # 0-based
        pct = avg_rank / (n - 1)
        for k in range(i, j + 1):
            out[valid[k][0]] = pct
        i = j + 1
    return out


def percentile_to_rating(percentile_0_1: Optional[float]) -> Optional[int]:
    """percentile ∈ [0,1] → 整数 1–99。"""
    if percentile_0_1 is None:
        return None
    p = float(percentile_0_1)
    if math.isnan(p) or math.isinf(p):
        return None
    p = max(0.0, min(1.0, p))
    rating = int(round(p * 98.0 + 1.0))
    return max(1, min(99, rating))


def rank_cross_section(
    rows: Sequence[Dict[str, Any]],
    *,
    publish_ratings: bool,
) -> List[Dict[str, Any]]:
    """
    对含 rs_raw 的行做截面排名，写入 rs_rating / percentile。
    publish_ratings=False 时 rs_rating 一律为 None（仍写 percentile 便于排查）。
    """
    raws = [_safe_float(r.get("rs_raw")) for r in rows]
    pcts = percentile_ranks_0_1(raws)
    out: List[Dict[str, Any]] = []
    for r, pct in zip(rows, pcts):
        item = dict(r)
        item["percentile"] = pct
        item["rs_rating"] = percentile_to_rating(pct) if publish_ratings else None
        out.append(item)
    return out


def compute_bias(
    closes_asc: Sequence[float],
    window: int = 20,
) -> Optional[float]:
    """收盘价相对 window 日均线的乖离率：(P_t - MA_n) / MA_n。"""
    n = int(window)
    if n < 1 or len(closes_asc) < n:
        return None
    p_last = _safe_float(closes_asc[-1])
    if p_last is None or p_last <= 0:
        return None
    slice_vals: List[float] = []
    for v in closes_asc[-n:]:
        fv = _safe_float(v)
        if fv is None or fv <= 0:
            return None
        slice_vals.append(fv)
    ma = sum(slice_vals) / float(n)
    if ma <= 0:
        return None
    return p_last / ma - 1.0


def compute_drawdown(
    closes_asc: Sequence[float],
    window: int = 250,
) -> Optional[float]:
    """收盘价相对近 window 根最高收盘价的回撤：P_t / max(P) - 1（<= 0）。"""
    n = int(window)
    if n < 1 or not closes_asc:
        return None
    p_last = _safe_float(closes_asc[-1])
    if p_last is None or p_last <= 0:
        return None
    recent = [_safe_float(v) for v in closes_asc[-n:]]
    valid = [v for v in recent if v is not None and v > 0]
    if not valid:
        return None
    peak = max(valid)
    if peak <= 0:
        return None
    return p_last / peak - 1.0


def compute_avg_amount(
    amounts_asc: Sequence[Optional[float]],
    *,
    window: int = 20,
    min_valid_days: int = 10,
) -> Optional[float]:
    """近 window 个有效交易日（amount > 0）的日均成交额（单位：元）。"""
    n = int(window)
    m = int(min_valid_days)
    if n < 1 or not amounts_asc:
        return None
    valid: List[float] = []
    for v in amounts_asc:
        fv = _safe_float(v)
        if fv is not None and fv > 0:
            valid.append(fv)
    if len(valid) < m:
        return None
    tail = valid[-n:]
    return sum(tail) / float(len(tail))


def rank_rps_column(
    rows: Sequence[Dict[str, Any]],
    *,
    roc_key: str,
    rps_key: str,
    publish_ratings: bool,
) -> None:
    """对 rows 中 roc_key 非空的标的做独立截面百分位排名，原地写入 rps_key。"""
    if not publish_ratings:
        for r in rows:
            if isinstance(r, dict):
                r[rps_key] = None
        return
    rocs = [_safe_float(r.get(roc_key)) for r in rows]
    pcts = percentile_ranks_0_1(rocs)
    for r, pct in zip(rows, pcts):
        if isinstance(r, dict):
            r[rps_key] = percentile_to_rating(pct) if pct is not None else None


def apply_rs_deltas(
    rows: Sequence[Dict[str, Any]],
    lagged_map: Dict[int, Dict[str, Tuple[Optional[int], Optional[int]]]],
    *,
    publish_ratings: bool,
    lags: Sequence[int] = (5, 10),
) -> None:
    """基于对照交易日映射原地写入 rs_delta_{lag} 与 rps20_delta_{lag}。"""
    for r in rows:
        if not isinstance(r, dict):
            continue
        if not publish_ratings:
            for lag in lags:
                r[f"rs_delta_{lag}"] = None
                r[f"rps20_delta_{lag}"] = None
            continue
        code = str(r.get("code") or "").strip()
        rs_now = r.get("rs_rating")
        rps20_now = r.get("rps_20")
        for lag in lags:
            prev_rs, prev_rps20 = lagged_map.get(lag, {}).get(code, (None, None))
            r[f"rs_delta_{lag}"] = (
                int(rs_now) - int(prev_rs)
                if rs_now is not None and prev_rs is not None
                else None
            )
            r[f"rps20_delta_{lag}"] = (
                int(rps20_now) - int(prev_rps20)
                if rps20_now is not None and prev_rps20 is not None
                else None
            )
