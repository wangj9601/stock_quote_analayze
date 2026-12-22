# -*- coding: utf-8 -*-
"""CSB 防守出场：假突破、基准止损、MA 跟踪。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from backend_core.strategies.exit_engine.primitives import calc_historical_atr

from .config import CSB_BREAKOUT, CSB_DISTRIBUTE, CSB_FALSE_BREAK, CSB_PROBE, CSB_STOP, CSB_TRAIL
from .indicators import _f, bar_body_pct, sma, upper_shadow_ratio


def check_false_break(
    bars: Sequence[Dict[str, Any]],
    *,
    breakout_date: str,
    channel_upper: float,
    false_break_days: int = 3,
) -> Dict[str, Any]:
    """
    突破后 T+1～T+N 任一日收盘 < 通道上轨 → 假突破。
    bars 正序且含突破日。
    """
    if channel_upper <= 0 or not bars:
        return {"false_break": False}
    bd = str(breakout_date)[:10]
    idx = None
    for i, b in enumerate(bars):
        if str(b.get("date") or "")[:10] == bd:
            idx = i
            break
    if idx is None:
        # 回测 bars 常从信号次日开始，窗口直接覆盖前 N 根。
        start = 0
    else:
        start = idx + 1
    end = min(len(bars), start + int(false_break_days))
    for j in range(start, end):
        cl = _f(bars[j].get("close"))
        if cl is not None and cl < channel_upper:
            return {
                "false_break": True,
                "signal_type": CSB_FALSE_BREAK,
                "exit_reason": "false_break",
                "exit_date": str(bars[j].get("date") or "")[:10],
                "exit_price": cl,
            }
    return {"false_break": False}


def baseline_stop_price(entry_low: Optional[float], buffer_pct: float = 0.0) -> Optional[float]:
    if entry_low is None or entry_low <= 0:
        return None
    return float(entry_low) * (1.0 - buffer_pct)


def evaluate_baseline_stop(
    bar: Dict[str, Any],
    *,
    stop_price: float,
) -> Optional[Dict[str, Any]]:
    cl = _f(bar.get("close"))
    if cl is not None and cl <= stop_price:
        return {
            "exit_reason": "baseline_stop",
            "signal_type": CSB_STOP,
            "exit_date": str(bar.get("date") or "")[:10],
            "exit_price": cl,
        }
    return None


def evaluate_ma_trail_exit(
    bar: Dict[str, Any],
    *,
    ma_period: int,
    closes_before: Sequence[float],
) -> Optional[Dict[str, Any]]:
    """收盘跌破 MA 跟踪线。"""
    ma = sma(list(closes_before) + [_f(bar.get("close")) or 0.0], ma_period)
    cl = _f(bar.get("close"))
    if ma is not None and cl is not None and cl < ma:
        return {
            "exit_reason": "ma_trail",
            "signal_type": CSB_TRAIL,
            "exit_date": str(bar.get("date") or "")[:10],
            "exit_price": cl,
            "trail_ma": ma,
        }
    return None


def _mean_positive(values: Sequence[float], n: int = 20) -> Optional[float]:
    chunk = [v for v in list(values)[-n:] if v is not None and v > 0]
    if not chunk:
        return None
    return sum(chunk) / len(chunk)


def latest_swing_low(bars: Sequence[Dict[str, Any]], window: int = 2) -> Optional[float]:
    """最近一个已确认的波段低点（左右各 window 根更高）。"""
    n = len(bars)
    w = max(1, int(window))
    if n < w * 2 + 1:
        return None
    for i in range(n - 1 - w, w - 1, -1):
        low_i = _f(bars[i].get("low"))
        if low_i is None:
            continue
        ok = True
        for k in range(1, w + 1):
            left = _f(bars[i - k].get("low"))
            right = _f(bars[i + k].get("low"))
            if left is None or right is None or low_i > left or low_i > right:
                ok = False
                break
        if ok:
            return low_i
    return None


def evaluate_distribution_exit(
    bar: Dict[str, Any],
    *,
    entry_price: float,
    closes_before: Sequence[float],
    vols_before: Sequence[float],
    turnovers_before: Sequence[float],
    config: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """主升后的天量滞涨，或放量跌破 MA10。"""
    dcfg = (config or {}).get("defense") or {}
    cl = _f(bar.get("close"))
    if cl is None or entry_price <= 0:
        return None
    gain = cl / entry_price - 1.0
    min_gain = float(dcfg.get("distribution_min_gain", 0.08))
    if gain < min_gain:
        return None

    mult = float(dcfg.get("distribution_turnover_mult", 2.0))
    to = _f(bar.get("turnover_rate"))
    vol = _f(bar.get("volume"))
    to_avg = _mean_positive(turnovers_before, 20)
    vol_avg = _mean_positive(vols_before, 20)
    effort = False
    if to is not None and to_avg and to >= to_avg * mult:
        effort = True
    elif vol is not None and vol_avg and vol >= vol_avg * mult:
        effort = True

    body = bar_body_pct(bar)
    shadow = upper_shadow_ratio(bar)
    body_max = float(dcfg.get("distribution_body_max", 0.03))
    shadow_max = float(dcfg.get("distribution_shadow_max", 0.20))
    low_result = body is None or body < body_max or (shadow is not None and shadow > shadow_max)
    exit_date = str(bar.get("date") or "")[:10]
    if effort and low_result:
        return {
            "exit_reason": "distribution",
            "signal_type": CSB_DISTRIBUTE,
            "exit_date": exit_date,
            "exit_price": cl,
            "distribution_kind": "stall",
        }

    ma_fast = int(dcfg.get("trail_ma_fast", 10))
    ma10 = sma(list(closes_before) + [cl], ma_fast)
    if ma10 is not None and cl < ma10 and effort:
        return {
            "exit_reason": "distribution",
            "signal_type": CSB_DISTRIBUTE,
            "exit_date": exit_date,
            "exit_price": cl,
            "distribution_kind": "ma10_break",
            "trail_ma": ma10,
        }
    return None


def evaluate_structure_exit_rules(
    *,
    entry_price: float,
    entry_low: Optional[float],
    channel_upper: Optional[float],
    bars_after_entry: Sequence[Dict[str, Any]],
    signal_date: str,
    config: Dict[str, Any],
    prior_bars: Optional[Sequence[Dict[str, Any]]] = None,
    signal_type: Optional[str] = None,
    channel_lower: Optional[float] = None,
    smc_stop_price: Optional[float] = None,
    min_hold_bars: int = 0,
    base_horizon_days: Optional[int] = None,
) -> Dict[str, Any]:
    """
    结构出场：假突破（仅 BREAKOUT）→ 基准止损 → 派发 → 阶梯跟踪 → 到期。
    PROBE / LPS 不做「三日不重回上轨」；PROBE 以「下轨×(1−缓冲)」连续确认作为通道失效。
    前序最高价达入场价×(1+trail_arm_gain) 后武装跟踪；达 profit_lock_gain（默认 +10%）后
    抬升利润地板、改用快线跟踪，并可按相对前高回撤（profit_lock_giveback_pct）离场。
    """
    dcfg = (config or {}).get("defense") or {}
    false_days = int(dcfg.get("false_break_days", 3))
    trail_ma = int(dcfg.get("trail_ma", 20))
    trail_fast = int(dcfg.get("trail_ma_fast", 10))
    arm_gain = float(dcfg.get("trail_arm_gain", 0.055))
    lock_gain = max(0.0, float(dcfg.get("profit_lock_gain", 0.10)))
    lock_floor_pct = max(0.0, float(dcfg.get("profit_lock_floor_pct", 0.05)))
    lock_giveback = max(0.0, float(dcfg.get("profit_lock_giveback_pct", 0.08)))
    lock_partial_ratio = min(0.8, max(0.0, float(dcfg.get("profit_lock_partial_ratio", 0.0) or 0.0)))
    if bool(dcfg.get("use_atr_giveback", False)) and prior_bars and entry_price > 0:
        hist_atr = calc_historical_atr(prior_bars, period=int(dcfg.get("atr_period", 14) or 14))
        if hist_atr is not None and hist_atr > 0:
            atr_pct = hist_atr / float(entry_price)
            mult = float(dcfg.get("atr_giveback_mult", 2.0) or 2.0)
            lock_giveback = max(0.04, min(0.12, atr_pct * mult))
    swing_w = int(dcfg.get("swing_window", 2))
    cf_buf = max(0.0, float(dcfg.get("channel_fail_buffer_pct", 0.015)))
    cf_confirm = max(1, int(dcfg.get("channel_fail_confirm_days", 3)))
    extend_hz = int(dcfg.get("extend_horizon_days", 0) or 0)
    extend_min_gain = float(dcfg.get("extend_min_gain", 0.03))
    base_hz = int(base_horizon_days) if base_horizon_days is not None and int(base_horizon_days) > 0 else None
    st = str(signal_type or "").strip().upper()
    if st == CSB_PROBE:
        buffer = float(dcfg.get("probe_stop_buffer_pct", dcfg.get("stop_buffer_pct", 0.0)))
        stop_confirm = max(1, int(dcfg.get("probe_stop_confirm_days", 1)))
    else:
        buffer = float(dcfg.get("stop_buffer_pct", 0.0))
        stop_confirm = 1

    # 假突破 / 三日不重回：只对通道突破单生效；PROBE 入场本就在通道内，LPS 刻意回踩上轨。
    if st == CSB_BREAKOUT and channel_upper and signal_date:
        fb = check_false_break(
            bars_after_entry,
            breakout_date=signal_date,
            channel_upper=float(channel_upper),
            false_break_days=false_days,
        )
        if fb.get("false_break"):
            return fb

    stop_px = baseline_stop_price(entry_low, buffer)
    from backend_core.strategies.execution import cap_loss_stop

    stop_px = cap_loss_stop(entry_price, stop_px, float(dcfg.get("max_loss_pct", 0.06)))
    if st == CSB_BREAKOUT and smc_stop_price is not None:
        from backend_core.analysis.smc_price import combine_breakout_stop

        tightened = combine_breakout_stop(entry_price, stop_px, smc_stop_price)
        if tightened is not None:
            stop_px = tightened
    # PROBE：下轨扣除缓冲后，连续 N 日收盘跌破才判通道失效（减少一日刺穿误杀）
    probe_floor: Optional[float] = None
    if st == CSB_PROBE and channel_lower is not None and float(channel_lower) > 0:
        probe_floor = float(channel_lower) * (1.0 - cf_buf)
    closes: List[float] = []
    vols: List[float] = []
    tos: List[float] = []
    for b in prior_bars or []:
        c = _f(b.get("close"))
        if c:
            closes.append(c)
        v = _f(b.get("volume"))
        if v:
            vols.append(v)
        t = _f(b.get("turnover_rate"))
        if t:
            tos.append(t)

    path: List[Dict[str, Any]] = []
    ratchet: Optional[float] = None
    running_high = float(entry_price)
    anchor = str(signal_date or "")[:10]
    below_floor_streak = 0
    below_stop_streak = 0
    held_bars = 0
    trail_armed = False
    extended = False
    partial_taken = False
    partial_exit_px: Optional[float] = None
    partial_exit_dt: Optional[str] = None
    total_bars = len(bars_after_entry)

    def _blend_exit(res: Dict[str, Any]) -> Dict[str, Any]:
        if partial_taken and partial_exit_px is not None and lock_partial_ratio > 0:
            rem_px = float(res.get("exit_price") or entry_price)
            blended = lock_partial_ratio * float(partial_exit_px) + (1.0 - lock_partial_ratio) * rem_px
            res["partial_taken"] = True
            res["partial_ratio"] = round(lock_partial_ratio, 4)
            res["partial_exit_price"] = round(float(partial_exit_px), 4)
            res["partial_exit_date"] = partial_exit_dt
            res["remain_exit_price"] = round(rem_px, 4)
            res["exit_price"] = round(blended, 4)
        return res

    for idx_bar, bar in enumerate(bars_after_entry):
        cl = _f(bar.get("close")) or entry_price
        hi = _f(bar.get("high")) or cl
        bar_date = str(bar.get("date") or "")[:10]
        if anchor and bar_date == anchor:
            path.append(bar)
            closes.append(cl)
            v0 = _f(bar.get("volume"))
            t0 = _f(bar.get("turnover_rate"))
            if v0:
                vols.append(v0)
            if t0:
                tos.append(t0)
            running_high = max(running_high, hi)
            continue

        # A 股入场当日不卖。min_hold_bars=1 时跳过第一根可交易 K 线的出场判断。
        if held_bars < int(min_hold_bars or 0):
            held_bars += 1
            running_high = max(running_high, hi)
            closes.append(cl)
            v1 = _f(bar.get("volume"))
            t1 = _f(bar.get("turnover_rate"))
            if v1:
                vols.append(v1)
            if t1:
                tos.append(t1)
            path.append(bar)
            continue
        held_bars += 1

        if stop_px is not None:
            if cl is not None and cl <= float(stop_px):
                below_stop_streak += 1
                if below_stop_streak >= stop_confirm:
                    hit = evaluate_baseline_stop(bar, stop_price=stop_px)
                    if hit:
                        op = _f(bar.get("open"))
                        if op is not None and op <= float(stop_px):
                            hit["exit_price"] = op
                        return hit
            else:
                below_stop_streak = 0

        if probe_floor is not None:
            if cl <= probe_floor:
                below_floor_streak += 1
                if below_floor_streak >= cf_confirm:
                    return {
                        "exit_reason": "channel_fail",
                        "signal_type": CSB_STOP,
                        "exit_date": bar_date,
                        "exit_price": cl,
                        "channel_fail_streak": below_floor_streak,
                        "channel_fail_floor": probe_floor,
                    }
            else:
                below_floor_streak = 0

        dist = evaluate_distribution_exit(
            bar,
            entry_price=entry_price,
            closes_before=closes,
            vols_before=vols,
            turnovers_before=tos,
            config=config,
        )
        if dist:
            return dist

        # 用前序最高价判断武装，当日新高留到收盘后再计入，避免同一根 K 线冲高回落即跟踪离场。
        peak_gain = float(running_high) / float(entry_price) - 1.0 if entry_price > 0 else 0.0
        profit_locked = lock_gain > 0 and peak_gain >= lock_gain
        if profit_locked and lock_partial_ratio > 0 and not partial_taken:
            partial_taken = True
            partial_exit_px = float(entry_price) * (1.0 + lock_gain)
            partial_exit_dt = bar_date
        if running_high >= float(entry_price) * (1.0 + arm_gain):
            trail_armed = True
            floor = float(entry_price) * (1.0 + arm_gain)
            if profit_locked:
                floor = max(floor, float(entry_price) * (1.0 + lock_floor_pct))
            swing = latest_swing_low(path, swing_w)
            ma_fast = sma(closes + [cl], trail_fast)
            # 利润保护后只用快线，收紧冲高回落防守
            ma_slow = None if profit_locked else sma(closes + [cl], trail_ma)
            cands = [lvl for lvl in (swing, ma_fast, ma_slow, floor) if lvl is not None and lvl < cl]
            if cands:
                proposed = max(cands)
                if ratchet is None or proposed > ratchet:
                    ratchet = proposed
            level = floor if ratchet is None else max(float(ratchet), floor)

            giveback_hit = False
            if profit_locked and lock_giveback > 0 and running_high > 0:
                peak_stop = float(running_high) * (1.0 - lock_giveback)
                if cl <= peak_stop:
                    giveback_hit = True
                    level = max(level, peak_stop)

            if giveback_hit or cl <= floor or (ratchet is not None and cl < ratchet):
                return _blend_exit({
                    "exit_reason": "ma_trail",
                    "signal_type": CSB_TRAIL,
                    "exit_date": bar_date,
                    "exit_price": cl,
                    "trail_level": level,
                    "trail_kind": "profit_lock" if profit_locked else "armed",
                    "profit_locked": bool(profit_locked),
                    "peak_gain": round(peak_gain, 4),
                })

        running_high = max(running_high, hi)
        path.append(bar)
        closes.append(cl)
        v1 = _f(bar.get("volume"))
        t1 = _f(bar.get("turnover_rate"))
        if v1:
            vols.append(v1)
        if t1:
            tos.append(t1)

        # 浮盈延展持有期：到达基础观察期时，若已武装跟踪或收盘浮盈 ≥ extend_min_gain 则延展，否则到期平仓。
        if base_hz is not None and held_bars == base_hz and idx_bar < total_bars - 1:
            cur_gain = (cl / float(entry_price) - 1.0) if entry_price > 0 else 0.0
            can_extend = extend_hz > base_hz and (trail_armed or cur_gain >= extend_min_gain)
            if not can_extend:
                return {
                    "exit_reason": "horizon_end",
                    "exit_date": bar_date,
                    "exit_price": cl,
                    "extended": False,
                }
            extended = True

    last = bars_after_entry[-1] if bars_after_entry else {}
    exit_px = _f(last.get("close")) or entry_price
    return _blend_exit({
        "exit_reason": "horizon_end",
        "exit_date": str(last.get("date") or "")[:10],
        "exit_price": exit_px,
        "extended": bool(extended),
    })


def evaluate_risk_exit_rules(
    *,
    entry_price: float,
    entry_low: Optional[float],
    bars_after_entry: Sequence[Dict[str, Any]],
    config: Dict[str, Any],
    stop_loss_pct: float = 8.0,
    signal_date: Optional[str] = None,
) -> Dict[str, Any]:
    """risk_exit：基准止损（无额外缓冲）+ 固定百分比止损。"""
    buffer = float(((config or {}).get("defense") or {}).get("stop_buffer_pct", 0.0))
    stop_px = baseline_stop_price(entry_low, buffer)
    pct_stop = entry_price * (1.0 - stop_loss_pct / 100.0)
    anchor = str(signal_date or "")[:10]

    for bi, bar in enumerate(bars_after_entry):
        bar_date = str(bar.get("date") or "")[:10]
        if anchor:
            if bar_date == anchor:
                continue
        elif bi == 0:
            continue
        cl = _f(bar.get("close")) or entry_price
        if stop_px is not None and cl <= stop_px:
            return {
                "exit_reason": "baseline_stop",
                "signal_type": CSB_STOP,
                "exit_date": str(bar.get("date") or "")[:10],
                "exit_price": cl,
            }
        if cl <= pct_stop:
            return {
                "exit_reason": "price_stop",
                "signal_type": CSB_STOP,
                "exit_date": str(bar.get("date") or "")[:10],
                "exit_price": cl,
            }

    last = bars_after_entry[-1] if bars_after_entry else {}
    exit_px = _f(last.get("close")) or entry_price
    return {
        "exit_reason": "horizon_end",
        "exit_date": str(last.get("date") or "")[:10],
        "exit_price": exit_px,
    }
