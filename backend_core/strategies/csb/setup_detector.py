# -*- coding: utf-8 -*-
"""CSB SETUP：换手、年线、独立回踩、Spring、地量。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from .channel import compute_channel_state
from .config import CSB_SETUP
from .indicators import _f, avg_turnover, avg_volume, slope_norm, sma_series


def _mean_volume(bars: Sequence[Dict[str, Any]], lookback: int = 20) -> Optional[float]:
    if not bars:
        return None
    chunk = list(bars[-lookback:])
    vals = [_f(b.get("volume")) or 0.0 for b in chunk]
    vals = [v for v in vals if v > 0]
    if len(vals) < 5:
        return None
    return sum(vals) / len(vals)


def bar_is_spring(
    bar: Dict[str, Any],
    *,
    lower: float,
    pierce_min_pct: float,
    pierce_max_pct: float,
    vol_avg: Optional[float],
    vol_ratio_max: float,
) -> bool:
    """盘中假跌破下轨后收回，且量能极小。"""
    if lower <= 0:
        return False
    low = _f(bar.get("low"))
    close = _f(bar.get("close"))
    vol = _f(bar.get("volume"))
    if low is None or close is None or vol is None:
        return False
    pierce = (lower - low) / lower
    if pierce < pierce_min_pct or pierce > pierce_max_pct:
        return False
    if close < lower:
        return False
    if vol_avg is None or vol_avg <= 0:
        return False
    return vol <= vol_avg * vol_ratio_max


def _spring_params(config: Dict[str, Any]) -> Dict[str, Any]:
    scfg = (config or {}).get("spring") or {}
    return {
        "pierce_min_pct": float(scfg.get("pierce_min_pct", 0.01)),
        "pierce_max_pct": float(scfg.get("pierce_max_pct", 0.02)),
        "vol_ratio_max": float(scfg.get("vol_ratio_max", 0.55)),
        "multi_day_lookback": int(scfg.get("multi_day_lookback", 15)),
        "multi_day_recover_days": int(scfg.get("multi_day_recover_days", 3)),
        "multi_day_pierce_min_pct": float(scfg.get("multi_day_pierce_min_pct", 0.005)),
        "multi_day_pierce_max_pct": float(scfg.get("multi_day_pierce_max_pct", 0.08)),
        "include_multi_day_in_spring_ok": bool(scfg.get("include_multi_day_in_spring_ok", False)),
        "require_multi_day_spring": bool(scfg.get("require_multi_day_spring", False)),
    }


def compute_wyckoff_accum(
    bars: Sequence[Dict[str, Any]],
    config: Optional[Dict[str, Any]] = None,
    *,
    exclude_last: bool = True,
) -> Dict[str, Any]:
    """威科夫通道内量价吸筹特征：阳线均量 / 阴线均量（默认不含当日）。

    当 min_up_down_vol_ratio 未配置（None/<=0）时仅输出因子不阻断 SETUP。
    """
    wcfg = (config or {}).get("wyckoff") or {}
    lookback = max(5, int(wcfg.get("lookback", 20)))
    min_ratio_raw = wcfg.get("min_up_down_vol_ratio")
    min_ratio = float(min_ratio_raw) if min_ratio_raw not in (None, "") else None

    hist: Sequence[Dict[str, Any]] = bars
    if exclude_last and len(bars) > 1:
        hist = list(bars)[:-1]
    window = list(hist[-lookback:])

    up_vols: List[float] = []
    down_vols: List[float] = []
    for b in window:
        o = _f(b.get("open"))
        c = _f(b.get("close"))
        v = _f(b.get("volume"))
        if o is None or c is None or v is None or v <= 0:
            continue
        if c > o:
            up_vols.append(v)
        elif c < o:
            down_vols.append(v)

    up_mean = (sum(up_vols) / len(up_vols)) if up_vols else None
    down_mean = (sum(down_vols) / len(down_vols)) if down_vols else None
    ratio = (
        round(up_mean / down_mean, 4)
        if up_mean is not None and down_mean is not None and down_mean > 0
        else None
    )
    if min_ratio is None or min_ratio <= 0:
        wyckoff_ok = True
    elif up_vols and not down_vols:
        # 通道内全为阳线无阴线砸盘，视为需求占优通过
        wyckoff_ok = True
    else:
        wyckoff_ok = ratio is not None and ratio >= min_ratio
    return {
        "wyckoff_ok": wyckoff_ok,
        "up_down_vol_ratio": ratio,
        "up_vol_mean": round(up_mean, 2) if up_mean is not None else None,
        "down_vol_mean": round(down_mean, 2) if down_mean is not None else None,
        "up_days": len(up_vols),
        "down_days": len(down_vols),
        "lookback": lookback,
        "exclude_last": bool(exclude_last and len(bars) > 1),
    }


def find_multi_day_springs(
    bars: Sequence[Dict[str, Any]],
    *,
    lower: float,
    config: Optional[Dict[str, Any]] = None,
    exclude_last: bool = True,
) -> List[Dict[str, Any]]:
    """多日 Spring 洗盘：盘中跌破通道下轨后 0~recover_days 个交易日内收盘站回下轨上方。"""
    if lower <= 0 or not bars:
        return []
    sp = _spring_params(config or {})
    lookback = max(3, int(sp["multi_day_lookback"]))
    recover_days = max(0, int(sp["multi_day_recover_days"]))
    p_min = float(sp["multi_day_pierce_min_pct"])
    p_max = float(sp["multi_day_pierce_max_pct"])

    hist: List[Dict[str, Any]] = list(bars)[:-1] if (exclude_last and len(bars) > 1) else list(bars)
    if not hist:
        return []

    start = max(0, len(hist) - lookback)
    events: List[Dict[str, Any]] = []
    i = start
    while i < len(hist):
        low_i = _f(hist[i].get("low"))
        if low_i is None:
            i += 1
            continue
        pierce = (lower - low_i) / lower
        if pierce < p_min or pierce > p_max:
            i += 1
            continue

        end_j = min(len(hist) - 1, i + recover_days)
        recovered_j: Optional[int] = None
        min_low = low_i
        busted = False
        for j in range(i, end_j + 1):
            lj = _f(hist[j].get("low"))
            cj = _f(hist[j].get("close"))
            if lj is not None:
                if lj < min_low:
                    min_low = lj
                if (lower - lj) / lower > p_max:
                    busted = True
                    break
            if cj is not None and cj >= lower:
                recovered_j = j
                break

        if not busted and recovered_j is not None:
            events.append(
                {
                    "break_date": _bar_date(hist[i]),
                    "recover_date": _bar_date(hist[recovered_j]),
                    "recover_bars": int(recovered_j - i),
                    "pierce_pct": round((lower - min_low) / lower, 4),
                    "low": round(min_low, 4),
                }
            )
            i = recovered_j + 1
        else:
            i += 1
    return events


def _bar_date(bar: Dict[str, Any]) -> str:
    return str(bar.get("date") or "")[:10]


def list_support_tests(
    bars: Sequence[Dict[str, Any]],
    *,
    lower: float,
    touch_tol_pct: float,
    leave_pct: float = 0.03,
    lookback: int = 60,
    config: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """独立回踩区间。连续贴轨只计 1 次，离开下轨后再回来才计下一次。

    收盘有效跌破（深于收回线且不是 Spring）的触碰不计入。
    每段 ``start_date`` 是计入当天，``end_date`` 是离开下轨之前的最后一天。
    """
    if lower <= 0 or not bars:
        return []
    sp = _spring_params(config or {})
    start = max(0, len(bars) - int(lookback))
    episodes: List[Dict[str, Any]] = []
    open_ep: Optional[Dict[str, Any]] = None
    armed = True
    touch_line = lower * (1.0 + touch_tol_pct)
    leave_line = lower * (1.0 + leave_pct)
    reclaim_line = lower * (1.0 - 0.002)
    for i in range(start, len(bars)):
        b = bars[i]
        low = _f(b.get("low"))
        close = _f(b.get("close"))
        touching = (low is not None and low <= touch_line) or (close is not None and close <= touch_line)
        left = close is not None and close >= leave_line and not touching
        day = _bar_date(b)
        if touching and armed:
            vol_avg = _mean_volume(bars[max(0, i - 20) : i], 20)
            spring = bar_is_spring(
                b,
                lower=lower,
                pierce_min_pct=sp["pierce_min_pct"],
                pierce_max_pct=sp["pierce_max_pct"],
                vol_avg=vol_avg,
                vol_ratio_max=sp["vol_ratio_max"],
            )
            reclaimed = close is not None and close >= reclaim_line
            if reclaimed or spring:
                open_ep = {
                    "start_date": day,
                    "end_date": day,
                    "kind": "spring" if spring else "reclaim",
                }
                episodes.append(open_ep)
            else:
                open_ep = None
            armed = False
        elif open_ep is not None and not left:
            if day:
                open_ep["end_date"] = day
        if left:
            armed = True
            open_ep = None
    return episodes


def count_support_tests(
    bars: Sequence[Dict[str, Any]],
    *,
    lower: float,
    touch_tol_pct: float,
    leave_pct: float = 0.03,
    lookback: int = 60,
    config: Optional[Dict[str, Any]] = None,
) -> int:
    """独立回踩次数：连续贴轨只计 1 次，离开下轨后再回来才计下一次。"""
    return len(
        list_support_tests(
            bars,
            lower=lower,
            touch_tol_pct=touch_tol_pct,
            leave_pct=leave_pct,
            lookback=lookback,
            config=config,
        )
    )


def find_springs(
    bars: Sequence[Dict[str, Any]],
    *,
    lower: float,
    lookback: int = 60,
    config: Optional[Dict[str, Any]] = None,
) -> List[int]:
    """返回 lookback 内 Spring K 线的下标（相对 bars）。"""
    if lower <= 0 or not bars:
        return []
    sp = _spring_params(config or {})
    start = max(0, len(bars) - int(lookback))
    hits: List[int] = []
    for i in range(start, len(bars)):
        vol_avg = _mean_volume(bars[max(0, i - 20) : i], 20)
        if bar_is_spring(
            bars[i],
            lower=lower,
            pierce_min_pct=sp["pierce_min_pct"],
            pierce_max_pct=sp["pierce_max_pct"],
            vol_avg=vol_avg,
            vol_ratio_max=sp["vol_ratio_max"],
        ):
            hits.append(i)
    return hits


def check_ma250_defense(bars: Sequence[Dict[str, Any]], config: Dict[str, Any]) -> Dict[str, Any]:
    mcfg = (config or {}).get("ma250") or {}
    slope_min = float(mcfg.get("slope_min", -0.0005))
    closes = [_f(b.get("close")) or 0.0 for b in bars]
    ma250_series = sma_series(closes, 250)
    ma250 = ma250_series[-1] if ma250_series else None
    close = closes[-1] if closes else None
    slope = slope_norm(ma250_series, 20)

    above = bool(ma250 is not None and close is not None and close >= ma250)
    # 年线本身走平或向上；收盘在年线之上不能替代斜率条件。
    slope_ok = slope is not None and slope >= slope_min

    return {
        "ma250_ok": slope_ok,
        "ma250": ma250,
        "ma250_slope_norm": slope,
        "close_above_ma250": above,
        "slope_ok": slope_ok,
    }


def check_dry_volume(
    bars: Sequence[Dict[str, Any]],
    config: Dict[str, Any],
    *,
    exclude_last: bool = True,
) -> Dict[str, Any]:
    """蓄势期地量。

    默认 ``exclude_last=True``：不含信号日。否则当日放量突破会把 5 日均量抬高，
    使 ``dry_ok`` 与 BREAKOUT 的换手放大条件同日互斥，LPS 连带为零。
    """
    dcfg = (config or {}).get("dry_vol") or {}
    short_n = int(dcfg.get("lookback_short", 5))
    long_n = int(dcfg.get("lookback_long", 60))
    ratio_max = float(dcfg.get("dry_vol_ratio", 0.55))

    hist: Sequence[Dict[str, Any]] = bars
    if exclude_last and len(bars) > 1:
        hist = list(bars)[:-1]

    vol_short = avg_volume(hist, short_n)
    vol_long = avg_volume(hist, long_n)
    to_short = avg_turnover(hist, short_n)
    to_long = avg_turnover(hist, long_n)

    vol_ratio = (vol_short / vol_long) if vol_short and vol_long and vol_long > 0 else None
    to_ratio = (to_short / to_long) if to_short and to_long and to_long > 0 else None

    vol_ok = vol_ratio is not None and vol_ratio <= ratio_max
    to_ok = to_ratio is None or to_ratio <= ratio_max  # 缺换手时不阻断
    dry_ok = vol_ok and to_ok

    return {
        "dry_ok": dry_ok,
        "vol_ratio_short_long": vol_ratio,
        "turnover_ratio_short_long": to_ratio,
        "exclude_last": bool(exclude_last and len(bars) > 1),
    }


def detect_setup(
    bars: List[Dict[str, Any]],
    config: Dict[str, Any],
    *,
    channel: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    SETUP 判定：通道粘合 + 年线走平/向上 + 独立回踩 + 地量 + 换手初筛。
    bars 正序。
    channel：可选预计算通道状态（与 compute_channel_state(bars) 等价），区间扫描复用。
    """
    tcfg = (config or {}).get("turnover") or {}
    ccfg = (config or {}).get("channel") or {}
    min_to = float(tcfg.get("min_avg_20", 1.0))
    min_touches = int(ccfg.get("min_touches", 2))
    max_touches = int(ccfg.get("max_touches") or 0)
    min_squeeze_raw = ccfg.get("min_squeeze_pct")
    min_squeeze_pct = float(min_squeeze_raw) if min_squeeze_raw not in (None, "") else None
    min_width_raw = ccfg.get("min_channel_width_pct")
    min_channel_width_pct = float(min_width_raw) if min_width_raw not in (None, "") else None
    touch_tol = float(ccfg.get("touch_tol_pct", 0.015))
    leave_pct = float(ccfg.get("touch_leave_pct", 0.03))
    lookback = int(ccfg.get("touch_lookback", 60))

    channel = channel if channel is not None else compute_channel_state(bars, config)
    if not channel.get("ok"):
        return {
            "signal_type": None,
            "setup_ok": False,
            "reason": channel.get("reason", "channel_fail"),
            "channel": channel,
        }

    avg_to = avg_turnover(bars, 20)
    turnover_ok = avg_to is not None and avg_to >= min_to

    ma250 = check_ma250_defense(bars, config)
    lower = _f(channel.get("lower"))
    upper = _f(channel.get("upper"))
    last_close = _f(bars[-1].get("close")) if bars else None
    channel_width_pct = (
        round((upper - lower) / last_close, 6)
        if upper is not None and lower is not None and last_close and last_close > 0
        else None
    )
    sq_pct = _f(channel.get("squeeze_pct"))
    squeeze_min_ok = (
        True
        if min_squeeze_pct is None or min_squeeze_pct <= 0
        else (sq_pct is not None and sq_pct >= min_squeeze_pct)
    )
    width_ok = (
        True
        if min_channel_width_pct is None or min_channel_width_pct <= 0
        else (channel_width_pct is not None and channel_width_pct >= min_channel_width_pct)
    )

    touch_episodes = (
        list_support_tests(
            bars,
            lower=lower or 0.0,
            touch_tol_pct=touch_tol,
            leave_pct=leave_pct,
            lookback=lookback,
            config=config,
        )
        if lower
        else []
    )
    touches = len(touch_episodes)
    touch_ok = touches >= min_touches and (max_touches <= 0 or touches <= max_touches)
    springs = find_springs(bars, lower=lower or 0.0, lookback=lookback, config=config) if lower else []
    multi_day_springs = (
        find_multi_day_springs(bars, lower=lower or 0.0, config=config, exclude_last=True)
        if lower
        else []
    )
    sp_cfg = _spring_params(config)
    spring_ok = bool(springs) or (bool(sp_cfg["include_multi_day_in_spring_ok"]) and bool(multi_day_springs))
    spring_low = None
    if springs:
        lows = [_f(bars[i].get("low")) for i in springs]
        lows = [x for x in lows if x is not None]
        spring_low = min(lows) if lows else None

    dry = check_dry_volume(bars, config)
    wyckoff = compute_wyckoff_accum(bars, config, exclude_last=True)
    multi_day_spring_gate_ok = (
        True if not sp_cfg["require_multi_day_spring"] else bool(multi_day_springs)
    )

    setup_ok = bool(
        channel.get("squeeze_ok")
        and squeeze_min_ok
        and width_ok
        and turnover_ok
        and ma250.get("ma250_ok")
        and touch_ok
        and dry.get("dry_ok")
        and wyckoff.get("wyckoff_ok", True)
        and multi_day_spring_gate_ok
    )

    # 仅对通过 SETUP 的候选股计算 60 日 Volume Profile 主筹码峰重合度，避免拖慢全市场扫描
    poc_price: Optional[float] = None
    poc_dist_pct: Optional[float] = None
    poc_tag: Optional[str] = None
    if setup_ok and lower and upper and last_close and last_close > 0:
        try:
            from backend_core.analysis.volume_profile import compute_volume_profile_from_bars

            vp = compute_volume_profile_from_bars(
                bars, last_close=last_close, lookback=60, bin_count=24
            )
            poc_val = _f(vp.get("poc")) if vp.get("ok") else None
            if poc_val and poc_val > 0:
                poc_price = round(poc_val, 4)
                mid = (lower + upper) / 2.0
                poc_dist_pct = round(abs(mid - poc_val) / poc_val, 4)
                if poc_dist_pct <= 0.03:
                    poc_tag = "筹码共振"
                elif poc_dist_pct <= 0.06:
                    poc_tag = "筹码贴近"
                else:
                    poc_tag = "偏离主筹码峰"
        except Exception:
            pass

    return {
        "signal_type": CSB_SETUP if setup_ok else None,
        "setup_ok": setup_ok,
        "reason": "ok" if setup_ok else "rules_not_met",
        "channel": channel,
        "channel_width_pct": channel_width_pct,
        "squeeze_min_ok": squeeze_min_ok,
        "width_ok": width_ok,
        "turnover_avg_20": avg_to,
        "turnover_ok": turnover_ok,
        "touch_count": touches,
        "touch_episodes": touch_episodes,
        "touch_ok": touch_ok,
        "spring_ok": spring_ok,
        "spring_count": len(springs),
        "spring_low": spring_low,
        "multi_day_spring_ok": bool(multi_day_springs),
        "multi_day_spring_count": len(multi_day_springs),
        "multi_day_springs": multi_day_springs,
        "ma250": ma250,
        "dry_vol": dry,
        "wyckoff": wyckoff,
        "up_down_vol_ratio": wyckoff.get("up_down_vol_ratio"),
        "poc_price": poc_price,
        "poc_dist_pct": poc_dist_pct,
        "poc_tag": poc_tag,
    }
