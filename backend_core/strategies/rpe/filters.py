"""趋势否决、结构过滤、流动性过滤、补涨质量过滤。"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .listed_board import board_segment_label, resolve_limit_pct, resolve_min_avg_amount


def trend_veto(sector_slope: Optional[float], enabled: bool = True) -> bool:
    """返回 True 表示应否决（禁止入选）。旧口径：斜率缺失放行，斜率<0 否决。"""
    if not enabled:
        return False
    if sector_slope is None:
        return False
    return float(sector_slope) < 0


def trend_veto_ex(
    *,
    enabled: bool = True,
    slope_60: Optional[float] = None,
    slope_r2: Optional[float] = None,
    slope_short: Optional[float] = None,
    min_sector_slope_60: float = 0.0,
    min_sector_slope_r2: float = 0.0,
    enable_short_slope_veto: bool = False,
    veto_on_missing_slope: bool = False,
) -> Dict[str, Any]:
    """双周期趋势否决。min_sector_slope_r2<=0 视为不启用 R²。"""
    reasons: List[str] = []
    if not enabled:
        return {"trend_veto": False, "reasons": reasons, "reason": "disabled"}

    need_r2 = float(min_sector_slope_r2 or 0.0) > 0
    missing = slope_60 is None or (need_r2 and slope_r2 is None)
    if enable_short_slope_veto and slope_short is None:
        missing = True
    if missing:
        if veto_on_missing_slope:
            return {
                "trend_veto": True,
                "reasons": ["missing_slope"],
                "reason": "missing_slope",
            }
        # 旧配置：缺失放行
        if slope_60 is None:
            return {"trend_veto": False, "reasons": reasons, "reason": "missing_pass"}

    if slope_60 is not None and float(slope_60) < float(min_sector_slope_60):
        reasons.append("slope_60")
    if need_r2 and slope_r2 is not None and float(slope_r2) < float(min_sector_slope_r2):
        reasons.append("slope_r2")
    if enable_short_slope_veto and slope_short is not None and float(slope_short) < 0:
        reasons.append("slope_short")
    veto = bool(reasons)
    return {
        "trend_veto": veto,
        "reasons": reasons,
        "reason": ",".join(reasons) if reasons else "ok",
    }


def structure_filter(
    price: float,
    nearest_support: Optional[float],
    nearest_resistance: Optional[float],
    *,
    min_rr: float = 1.5,
    min_upside_pct: float = 0.0,
    min_downside_pct: float = 0.0,
    max_downside_pct: float = 0.0,
) -> Dict[str, Any]:
    """
    现价须在支撑之上；距阻力的上行空间 / 距支撑的下行空间 >= min_rr。
    min_* / max_* 为 0 时关闭对应边界（旧配置安全值）。
    """
    if nearest_support is None or price <= float(nearest_support):
        return {"structure_valid": False, "rr": None, "reason": "below_or_no_support"}
    if price <= 0:
        return {"structure_valid": False, "rr": None, "reason": "invalid_price"}
    downside = price - float(nearest_support)
    if downside <= 0:
        return {"structure_valid": False, "rr": None, "reason": "zero_downside"}
    down_pct = downside / float(price)
    if float(max_downside_pct or 0) > 0 and down_pct > float(max_downside_pct):
        return {
            "structure_valid": False,
            "rr": None,
            "reason": "max_downside",
            "downside_pct": down_pct,
        }
    d_eff = downside
    if float(min_downside_pct or 0) > 0:
        d_eff = max(downside, float(min_downside_pct) * float(price))
    if nearest_resistance is None:
        return {
            "structure_valid": True,
            "rr": None,
            "reason": "no_resistance",
            "downside_pct": down_pct,
            "d_eff": d_eff,
        }
    upside = float(nearest_resistance) - price
    if upside <= 0:
        return {"structure_valid": False, "rr": 0.0, "reason": "at_resistance"}
    up_pct = upside / float(price)
    if float(min_upside_pct or 0) > 0 and up_pct < float(min_upside_pct):
        return {
            "structure_valid": False,
            "rr": upside / d_eff if d_eff > 0 else 0.0,
            "reason": "min_upside",
            "upside_pct": up_pct,
            "downside_pct": down_pct,
        }
    rr = upside / d_eff
    ok = rr >= float(min_rr)
    return {
        "structure_valid": ok,
        "rr": rr,
        "reason": "ok" if ok else "rr_too_small",
        "upside_pct": up_pct,
        "downside_pct": down_pct,
        "d_eff": d_eff,
    }


def liquidity_ok(
    bars: List[Dict[str, Any]],
    *,
    lookback: int = 20,
    min_avg_amount: float = 5_000_000.0,
    min_avg_turnover_rate: float = 0.8,
    stock_code: Optional[str] = None,
    liq_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    近 lookback 日均成交额（元）与均换手（%）。
    若传入 stock_code + liq_cfg，则按上市板别分层取均额门槛。
    """
    if not bars:
        return {
            "liquidity_ok": False,
            "reason": "no_bars",
            "board_segment": None,
            "board_segment_label": None,
            "min_avg_amount_applied": None,
        }

    segment = None
    segment_label = None
    applied = float(min_avg_amount)
    if stock_code is not None or liq_cfg is not None:
        segment, applied = resolve_min_avg_amount(stock_code, liq_cfg)
        segment_label = board_segment_label(segment)
        if liq_cfg and liq_cfg.get("min_avg_turnover_rate") is not None:
            try:
                min_avg_turnover_rate = float(liq_cfg.get("min_avg_turnover_rate"))
            except (TypeError, ValueError):
                pass

    window = bars[-max(5, int(lookback)) :]
    amounts = []
    turnovers = []
    for b in window:
        a = b.get("amount")
        if a is not None:
            try:
                amounts.append(float(a))
            except (TypeError, ValueError):
                pass
        tr = b.get("turnover_rate")
        if tr is not None:
            try:
                turnovers.append(float(tr))
            except (TypeError, ValueError):
                pass
    avg_amt = sum(amounts) / len(amounts) if amounts else 0.0
    avg_tr = sum(turnovers) / len(turnovers) if turnovers else 0.0
    ok = avg_amt >= float(applied)
    if turnovers:
        ok = ok and avg_tr >= float(min_avg_turnover_rate)
    return {
        "liquidity_ok": ok,
        "avg_amount": avg_amt,
        "avg_turnover_rate": avg_tr,
        "reason": "ok" if ok else "thin_liquidity",
        "board_segment": segment,
        "board_segment_label": segment_label,
        "min_avg_amount_applied": applied,
        "min_avg_turnover_rate_applied": float(min_avg_turnover_rate),
    }


def structure_break(close: float, structure_support: Optional[float]) -> bool:
    """收盘跌破结构支撑 = 破位。"""
    if structure_support is None:
        return False
    return float(close) < float(structure_support)


def _is_st_or_delist_name(name: Optional[str]) -> bool:
    nm = str(name or "").upper().replace(" ", "")
    if not nm:
        return False
    return ("ST" in nm) or ("退" in str(name or ""))


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    n = min(len(xs), len(ys))
    if n < 2:
        return None
    mx = sum(xs[:n]) / n
    my = sum(ys[:n]) / n
    num = 0.0
    dx = 0.0
    dy = 0.0
    for i in range(n):
        a = xs[i] - mx
        b = ys[i] - my
        num += a * b
        dx += a * a
        dy += b * b
    if dx <= 1e-18 or dy <= 1e-18:
        return None
    return num / math.sqrt(dx * dy)


def aligned_returns(
    stock_closes: Dict[str, float],
    bench_levels: Dict[str, float],
    *,
    window: int,
) -> Tuple[List[float], List[float], List[str]]:
    """双方都有有效收益的日期才纳入；停牌日双边剔除，不做填 0。"""
    dates = sorted(set(stock_closes) & set(bench_levels))
    s_rets: List[float] = []
    b_rets: List[float] = []
    out_dates: List[str] = []
    prev_s = None
    prev_b = None
    prev_d = None
    for d in dates:
        s = float(stock_closes[d])
        b = float(bench_levels[d])
        if s <= 0 or b <= 0:
            prev_s = prev_b = None
            prev_d = None
            continue
        if prev_s is not None and prev_b is not None and prev_s > 0 and prev_b > 0:
            s_rets.append(s / prev_s - 1.0)
            b_rets.append(b / prev_b - 1.0)
            out_dates.append(d)
        prev_s, prev_b, prev_d = s, b, d
    w = max(1, int(window))
    if len(out_dates) > w:
        s_rets = s_rets[-w:]
        b_rets = b_rets[-w:]
        out_dates = out_dates[-w:]
    return s_rets, b_rets, out_dates


def sector_correlation_ok(
    stock_closes: Dict[str, float],
    bench_levels: Dict[str, float],
    *,
    corr_window: int = 60,
    corr_min_obs: int = 40,
    min_sector_corr: float = 0.35,
) -> Dict[str, Any]:
    s_rets, b_rets, _ = aligned_returns(
        stock_closes, bench_levels, window=int(corr_window)
    )
    n = len(s_rets)
    if n < int(corr_min_obs):
        return {
            "ok": False,
            "corr": None,
            "n_obs": n,
            "reason": "corr_insufficient",
        }
    rho = _pearson(s_rets, b_rets)
    if rho is None:
        return {"ok": False, "corr": None, "n_obs": n, "reason": "corr_undefined"}
    ok = float(rho) >= float(min_sector_corr)
    return {
        "ok": ok,
        "corr": float(rho),
        "n_obs": n,
        "reason": "ok" if ok else "corr_too_low",
    }


def _cum_return(closes: Sequence[float], n: int) -> Optional[float]:
    if len(closes) < n + 1:
        return None
    p0 = float(closes[-(n + 1)])
    p1 = float(closes[-1])
    if p0 <= 0 or p1 <= 0:
        return None
    return p1 / p0 - 1.0


def catch_up_quality_filter(
    bars: List[Dict[str, Any]],
    benchmark: List[Dict[str, float]],
    *,
    code: str,
    name: Optional[str] = None,
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """补涨质量 AND 过滤。enabled=false 时整层跳过。"""
    qcfg = cfg or {}
    if not bool(qcfg.get("enabled", False)):
        return {
            "quality_ok": True,
            "skipped": True,
            "reason": "disabled",
            "failed": [],
            "sector_corr": None,
        }

    failed: List[str] = []
    stock_closes = {}
    for b in bars or []:
        d = str(b.get("date") or "")[:10]
        try:
            c = float(b.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if d and c > 0:
            stock_closes[d] = c
    bench_levels = {}
    for b in benchmark or []:
        d = str(b.get("date") or "")[:10]
        try:
            i_t = float(b.get("i_t") or 0)
        except (TypeError, ValueError):
            continue
        if d and i_t > 0:
            bench_levels[d] = i_t

    corr_info = sector_correlation_ok(
        stock_closes,
        bench_levels,
        corr_window=int(qcfg.get("corr_window", 60)),
        corr_min_obs=int(qcfg.get("corr_min_obs", 40)),
        min_sector_corr=float(qcfg.get("min_sector_corr", 0.35)),
    )
    if not corr_info.get("ok"):
        failed.append(str(corr_info.get("reason") or "corr"))

    closes = [float(b["close"]) for b in (bars or []) if b.get("close")]
    win20 = int(qcfg.get("self_return_window", 20))
    r20 = _cum_return(closes, win20)
    r5 = _cum_return(closes, 5)
    min20 = float(qcfg.get("min_self_return_20d", -0.12))
    min5 = float(qcfg.get("min_self_return_5d", -0.08))
    if r20 is None or r20 < min20:
        failed.append("self_return_20d")
    if r5 is None or r5 < min5:
        failed.append("self_return_5d")

    daily = None
    if len(closes) >= 2 and closes[-2] > 0:
        daily = closes[-1] / closes[-2] - 1.0
    min_daily = float(qcfg.get("min_daily_return", -0.05))
    if daily is None or daily < min_daily:
        failed.append("daily_return")
    limit_pct = resolve_limit_pct(code, name)
    if daily is not None and daily <= -float(limit_pct) + 1e-6:
        failed.append("limit_down")

    if bool(qcfg.get("exclude_st", True)) and _is_st_or_delist_name(name):
        failed.append("st_or_delist")

    ok = not failed
    return {
        "quality_ok": ok,
        "skipped": False,
        "reason": "ok" if ok else "catch_up_filtered",
        "failed": failed,
        "sector_corr": corr_info.get("corr"),
        "corr_n_obs": corr_info.get("n_obs"),
        "self_return_20d": r20,
        "self_return_5d": r5,
        "daily_return": daily,
        "limit_pct": limit_pct,
    }


def compute_rpe_rank_score(
    *,
    sector_corr: Optional[float],
    slope_60: Optional[float],
    z_score: Optional[float],
    rr: Optional[float],
) -> float:
    def _clip(x: float) -> float:
        return max(0.0, min(1.0, float(x)))

    n_rho = 0.0 if sector_corr is None else _clip((float(sector_corr) + 1.0) / 2.0)
    n_s = 0.0 if slope_60 is None else _clip((float(slope_60) + 0.002) / 0.004)
    n_z = 0.0 if z_score is None else _clip(abs(float(z_score)) / 3.0)
    n_rr = 0.3 if rr is None else _clip(min(float(rr), 5.0) / 5.0)
    return 0.35 * n_rho + 0.25 * n_s + 0.15 * n_z + 0.25 * n_rr
