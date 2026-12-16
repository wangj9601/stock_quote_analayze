# -*- coding: utf-8 -*-
"""SMC 独立策略防守出场引擎：支持 hit_rate / risk_exit / structure_exit 三模式。"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence, Set

from .config import (
    DEFAULT_SMC_CONFIG,
    SMC_CHOCH_EXIT,
    SMC_STOP,
    SMC_TP2_LIQ,
    SMC_TRAIL,
    deep_merge_config,
)


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _sma(values: Sequence[float], period: int) -> Optional[float]:
    p = max(1, int(period))
    if len(values) < p:
        return None
    chunk = values[-p:]
    return sum(chunk) / p


def simulate_trade_exit(
    future_bars: Sequence[Dict[str, Any]],
    *,
    entry_price: float,
    stop_loss: Optional[float] = None,
    tp1: Optional[float] = None,
    tp2: Optional[float] = None,
    exit_mode: str = "structure_exit",
    target_pct: float = 0.10,
    horizon_days: int = 20,
    closes_before: Sequence[float] = (),
    bearish_choch_dates: Optional[Set[str]] = None,
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """沿持仓后续 K 线（不含信号当日，从 T+1 起）模拟出场，返回统一交易结果。"""
    cfg = deep_merge_config(DEFAULT_SMC_CONFIG, config)
    exit_cfg = cfg.get("exit") if isinstance(cfg.get("exit"), dict) else {}
    trail_ma_period = int(exit_cfg.get("trail_ma_period") or 10)
    move_be = bool(exit_cfg.get("move_sl_to_breakeven_on_tp1", True))
    exit_bear_choch = bool(exit_cfg.get("exit_on_bearish_choch", True))
    max_hold = max(1, int(horizon_days or exit_cfg.get("max_hold_days") or 20))
    mode = str(exit_mode or "structure_exit").strip().lower()

    if entry_price <= 0 or not future_bars:
        return {
            "closed": False,
            "exit_date": None,
            "exit_price": None,
            "exit_reason": "no_future_bars",
            "signal_type": None,
            "return_pct": None,
            "max_up_pct": None,
            "max_drawdown_pct": None,
            "hold_days": 0,
            "is_win": False,
            "tp1_reached": False,
        }

    window = list(future_bars[:max_hold])
    closes_hist = [float(c) for c in closes_before if _f(c) is not None]
    bear_set = {str(d)[:10] for d in (bearish_choch_dates or set()) if d}

    max_high = entry_price
    min_low = entry_price
    active_stop = _f(stop_loss)
    tp1_px = _f(tp1)
    tp2_px = _f(tp2)
    tp1_reached = False
    target_px = entry_price * (1.0 + max(0.0, float(target_pct)))

    for day_i, bar in enumerate(window, start=1):
        dt = str(bar.get("date") or "")[:10]
        hi = _f(bar.get("high"))
        lo = _f(bar.get("low"))
        cl = _f(bar.get("close"))
        if cl is None:
            continue
        if hi is not None:
            max_high = max(max_high, hi)
        if lo is not None:
            min_low = min(min_low, lo)
        closes_hist.append(cl)

        # 模式 1：hit_rate（命中率，不止损，看窗口内最高价是否触及目标涨幅）
        if mode == "hit_rate":
            if hi is not None and hi >= target_px:
                return _finalize_trade(
                    entry_price=entry_price,
                    exit_date=dt,
                    exit_price=target_px,
                    exit_reason="target_hit",
                    signal_type=SMC_TP2_LIQ,
                    max_high=max_high,
                    min_low=min_low,
                    hold_days=day_i,
                    tp1_reached=True,
                )
            continue

        # 模式 2：risk_exit（纪律止损 + 目标止盈）
        if mode == "risk_exit":
            if active_stop is not None and cl <= active_stop:
                return _finalize_trade(
                    entry_price=entry_price,
                    exit_date=dt,
                    exit_price=cl,
                    exit_reason="stop_loss",
                    signal_type=SMC_STOP,
                    max_high=max_high,
                    min_low=min_low,
                    hold_days=day_i,
                    tp1_reached=tp1_reached,
                )
            if hi is not None and hi >= target_px:
                return _finalize_trade(
                    entry_price=entry_price,
                    exit_date=dt,
                    exit_price=target_px,
                    exit_reason="target_hit",
                    signal_type=SMC_TP2_LIQ,
                    max_high=max_high,
                    min_low=min_low,
                    hold_days=day_i,
                    tp1_reached=True,
                )
            continue

        # 模式 3：structure_exit（SMC 结构止损 + 看跌 CHOCH + TP1 保本 + TP2 流动性止盈 + MA 跟踪）
        if active_stop is not None and cl <= active_stop:
            return _finalize_trade(
                entry_price=entry_price,
                exit_date=dt,
                exit_price=cl,
                exit_reason="breakeven_stop" if tp1_reached else "structure_stop",
                signal_type=SMC_STOP,
                max_high=max_high,
                min_low=min_low,
                hold_days=day_i,
                tp1_reached=tp1_reached,
            )

        if exit_bear_choch and dt in bear_set:
            return _finalize_trade(
                entry_price=entry_price,
                exit_date=dt,
                exit_price=cl,
                exit_reason="bearish_choch",
                signal_type=SMC_CHOCH_EXIT,
                max_high=max_high,
                min_low=min_low,
                hold_days=day_i,
                tp1_reached=tp1_reached,
            )

        if tp2_px is not None and hi is not None and hi >= tp2_px:
            return _finalize_trade(
                entry_price=entry_price,
                exit_date=dt,
                exit_price=tp2_px,
                exit_reason="tp2_liquidity",
                signal_type=SMC_TP2_LIQ,
                max_high=max_high,
                min_low=min_low,
                hold_days=day_i,
                tp1_reached=True,
            )

        if not tp1_reached and tp1_px is not None and hi is not None and hi >= tp1_px:
            tp1_reached = True
            if move_be:
                active_stop = max(active_stop or 0.0, entry_price)

        if tp1_reached:
            ma_val = _sma(closes_hist, trail_ma_period)
            if ma_val is not None and cl < ma_val:
                return _finalize_trade(
                    entry_price=entry_price,
                    exit_date=dt,
                    exit_price=cl,
                    exit_reason="ma_trail",
                    signal_type=SMC_TRAIL,
                    max_high=max_high,
                    min_low=min_low,
                    hold_days=day_i,
                    tp1_reached=True,
                )

    # 到期平仓
    last_bar = window[-1]
    last_close = _f(last_bar.get("close")) or entry_price
    return _finalize_trade(
        entry_price=entry_price,
        exit_date=str(last_bar.get("date") or "")[:10],
        exit_price=last_close,
        exit_reason="horizon_exit",
        signal_type=None,
        max_high=max_high,
        min_low=min_low,
        hold_days=len(window),
        tp1_reached=tp1_reached,
    )


def _finalize_trade(
    *,
    entry_price: float,
    exit_date: str,
    exit_price: float,
    exit_reason: str,
    signal_type: Optional[str],
    max_high: float,
    min_low: float,
    hold_days: int,
    tp1_reached: bool,
) -> Dict[str, Any]:
    ret_pct = round((exit_price - entry_price) / entry_price * 100.0, 2)
    max_up = round((max_high - entry_price) / entry_price * 100.0, 2)
    max_dd = round((min_low - entry_price) / entry_price * 100.0, 2)
    return {
        "closed": True,
        "exit_date": exit_date,
        "exit_price": round(exit_price, 2),
        "exit_reason": exit_reason,
        "signal_type": signal_type,
        "return_pct": ret_pct,
        "max_up_pct": max_up,
        "max_drawdown_pct": max_dd,
        "hold_days": int(hold_days),
        "is_win": ret_pct > 0,
        "tp1_reached": bool(tp1_reached),
    }
