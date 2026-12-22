# -*- coding: utf-8 -*-
"""SMC 独立策略防守出场引擎：支持 hit_rate / risk_exit / structure_exit 三模式。"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence, Set

from backend_core.strategies.exit_engine import (
    CostConfig,
    ExitLeg,
    calc_blended_legs_return,
    calc_roundtrip_net_return,
    unfillable_limit_down,
)
from backend_core.strategies.exit_engine.primitives import evaluate_time_stop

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
    code: str = "",
    name: Optional[str] = None,
    cost: Optional[CostConfig] = None,
    defer_on_limit_down: Optional[bool] = None,
) -> Dict[str, Any]:
    """沿持仓后续 K 线（不含信号当日，从 T+1 起）模拟出场，返回统一交易结果。"""
    cfg = deep_merge_config(DEFAULT_SMC_CONFIG, config)
    exit_cfg = cfg.get("exit") if isinstance(cfg.get("exit"), dict) else {}
    trail_ma_period = int(exit_cfg.get("trail_ma_period") or 10)
    move_be = bool(exit_cfg.get("move_sl_to_breakeven_on_tp1", True))
    exit_bear_choch = bool(exit_cfg.get("exit_on_bearish_choch", True))
    max_hold = max(1, int(horizon_days or exit_cfg.get("max_hold_days") or 20))
    mode = str(exit_mode or "structure_exit").strip().lower()
    # 默认关闭以保持旧零费用基线兼容；传入 cost 或 config.exit.apply_l1_cost=True 时启用三费
    if cost is not None:
        eff_cost = cost
    elif bool(exit_cfg.get("apply_l1_cost", False)):
        eff_cost = CostConfig.from_dict(exit_cfg, default_zero=False)
    else:
        eff_cost = CostConfig.zero()
    use_limit_down_defer = (
        bool(defer_on_limit_down)
        if defer_on_limit_down is not None
        else bool(exit_cfg.get("defer_on_limit_down", False))
    )
    max_delay = max(1, int(exit_cfg.get("max_exit_delay_days") or 5))
    tp1_partial_en = bool(exit_cfg.get("tp1_partial_exit_enabled", False))
    tp1_partial_ratio = min(0.95, max(0.05, float(exit_cfg.get("tp1_partial_ratio") or 0.50)))
    time_stop_days = max(0, int(exit_cfg.get("time_stop_days") or 0))
    time_stop_min_gain = float(exit_cfg.get("time_stop_min_gain_pct") if exit_cfg.get("time_stop_min_gain_pct") is not None else 0.02)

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
    partial_leg: Optional[ExitLeg] = None
    target_px = entry_price * (1.0 + max(0.0, float(target_pct)))
    prev_close = float(closes_hist[-1]) if closes_hist else float(entry_price)
    exit_delay = 0
    pending_reason: Optional[str] = None
    pending_sig: Optional[str] = None

    def _try_exit(
        *,
        bar_obj: Dict[str, Any],
        dt_str: str,
        ex_px: float,
        ex_reason: str,
        ex_sig: Optional[str],
        day_num: int,
        tp1_flag: bool,
        cl_val: float,
    ) -> Optional[Dict[str, Any]]:
        nonlocal exit_delay, pending_reason, pending_sig
        if use_limit_down_defer and code and unfillable_limit_down(code, prev_close, bar_obj, name):
            exit_delay += 1
            if exit_delay <= max_delay:
                pending_reason = ex_reason
                pending_sig = ex_sig
                return None
            return _finalize_trade(
                entry_price=entry_price,
                exit_date=dt_str,
                exit_price=cl_val,
                exit_reason="exit_blocked",
                signal_type=ex_sig,
                max_high=max_high,
                min_low=min_low,
                hold_days=day_num,
                tp1_reached=tp1_flag,
                cost=eff_cost,
                partial_leg=partial_leg,
            )
        return _finalize_trade(
            entry_price=entry_price,
            exit_date=dt_str,
            exit_price=ex_px,
            exit_reason=ex_reason,
            signal_type=ex_sig,
            max_high=max_high,
            min_low=min_low,
            hold_days=day_num,
            tp1_reached=tp1_flag,
            cost=eff_cost,
            partial_leg=partial_leg,
        )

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

        if pending_reason is not None:
            done = _try_exit(
                bar_obj=bar,
                dt_str=dt,
                ex_px=cl,
                ex_reason=pending_reason,
                ex_sig=pending_sig,
                day_num=day_i,
                tp1_flag=tp1_reached,
                cl_val=cl,
            )
            if done is not None:
                return done
            prev_close = cl
            continue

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
                    cost=eff_cost,
                )
            prev_close = cl
            continue

        # 模式 2：risk_exit（纪律止损 + 目标止盈）
        if mode == "risk_exit":
            if active_stop is not None and cl <= active_stop:
                done = _try_exit(
                    bar_obj=bar,
                    dt_str=dt,
                    ex_px=cl,
                    ex_reason="stop_loss",
                    ex_sig=SMC_STOP,
                    day_num=day_i,
                    tp1_flag=tp1_reached,
                    cl_val=cl,
                )
                if done is not None:
                    return done
                prev_close = cl
                continue
            if hi is not None and hi >= target_px:
                done = _try_exit(
                    bar_obj=bar,
                    dt_str=dt,
                    ex_px=target_px,
                    ex_reason="target_hit",
                    ex_sig=SMC_TP2_LIQ,
                    day_num=day_i,
                    tp1_flag=True,
                    cl_val=cl,
                )
                if done is not None:
                    return done
                prev_close = cl
                continue
            prev_close = cl
            continue

        # 模式 3：structure_exit（SMC 结构止损 + 看跌 CHOCH + TP1 保本 + TP2 流动性止盈 + MA 跟踪）
        if active_stop is not None and cl <= active_stop:
            done = _try_exit(
                bar_obj=bar,
                dt_str=dt,
                ex_px=cl,
                ex_reason="breakeven_stop" if tp1_reached else "structure_stop",
                ex_sig=SMC_STOP,
                day_num=day_i,
                tp1_flag=tp1_reached,
                cl_val=cl,
            )
            if done is not None:
                return done
            prev_close = cl
            continue

        if exit_bear_choch and dt in bear_set:
            done = _try_exit(
                bar_obj=bar,
                dt_str=dt,
                ex_px=cl,
                ex_reason="bearish_choch",
                ex_sig=SMC_CHOCH_EXIT,
                day_num=day_i,
                tp1_flag=tp1_reached,
                cl_val=cl,
            )
            if done is not None:
                return done
            prev_close = cl
            continue

        if tp2_px is not None and hi is not None and hi >= tp2_px:
            done = _try_exit(
                bar_obj=bar,
                dt_str=dt,
                ex_px=tp2_px,
                ex_reason="tp2_liquidity",
                ex_sig=SMC_TP2_LIQ,
                day_num=day_i,
                tp1_flag=True,
                cl_val=cl,
            )
            if done is not None:
                return done
            prev_close = cl
            continue

        # 用前序 tp1_reached 判断当日是否允许 MA 跟踪离场，避免首次触及 TP1 当日即被 MA10 误扫出
        tp1_was_reached = tp1_reached
        if not tp1_reached and tp1_px is not None and hi is not None and hi >= tp1_px:
            tp1_reached = True
            if move_be:
                active_stop = max(active_stop or 0.0, entry_price)
            if tp1_partial_en and partial_leg is None:
                partial_leg = ExitLeg(
                    date=dt,
                    price=float(tp1_px),
                    fraction=tp1_partial_ratio,
                    reason="tp1_partial",
                )

        if tp1_was_reached:
            ma_val = _sma(closes_hist, trail_ma_period)
            if ma_val is not None and cl < ma_val:
                done = _try_exit(
                    bar_obj=bar,
                    dt_str=dt,
                    ex_px=cl,
                    ex_reason="ma_trail",
                    ex_sig=SMC_TRAIL,
                    day_num=day_i,
                    tp1_flag=True,
                    cl_val=cl,
                )
                if done is not None:
                    return done
                prev_close = cl
                continue

        # L2 可选时间止损：未触及 TP1 且满 time_stop_days 仍未脱离成本区
        if time_stop_days > 0 and not tp1_reached:
            ts_reason = evaluate_time_stop(
                bars_held=day_i,
                entry_price=entry_price,
                last_close=cl,
                max_hold_without_progress=time_stop_days,
                min_gain_pct=time_stop_min_gain,
            )
            if ts_reason:
                done = _try_exit(
                    bar_obj=bar,
                    dt_str=dt,
                    ex_px=cl,
                    ex_reason=ts_reason,
                    ex_sig=None,
                    day_num=day_i,
                    tp1_flag=False,
                    cl_val=cl,
                )
                if done is not None:
                    return done
                prev_close = cl
                continue
        prev_close = cl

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
        cost=eff_cost,
        partial_leg=partial_leg,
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
    cost: Optional[CostConfig] = None,
    partial_leg: Optional[ExitLeg] = None,
) -> Dict[str, Any]:
    eff_cost = cost if cost is not None else CostConfig.zero()
    if partial_leg is not None and 0.0 < partial_leg.fraction < 1.0:
        remain_leg = ExitLeg(
            date=exit_date,
            price=float(exit_price),
            fraction=1.0 - float(partial_leg.fraction),
            reason=exit_reason,
            signal_type=signal_type,
        )
        ret_info = calc_blended_legs_return(entry_price, [partial_leg, remain_leg], eff_cost, market_type="CN")
        blended_px = ret_info["blended_exit_price"]
        partial_taken = True
    else:
        ret_info = calc_roundtrip_net_return(entry_price, exit_price, eff_cost, market_type="CN")
        blended_px = float(exit_price)
        partial_taken = False
    gross_pct = round(ret_info["gross_pnl_pct"] * 100.0, 2)
    ret_pct = round(ret_info["net_pnl_pct"] * 100.0, 2)
    max_up = round((max_high - entry_price) / entry_price * 100.0, 2)
    max_dd = round((min_low - entry_price) / entry_price * 100.0, 2)
    return {
        "closed": True,
        "exit_date": exit_date,
        "exit_price": round(blended_px, 2),
        "exit_reason": exit_reason,
        "signal_type": signal_type,
        "gross_return_pct": gross_pct,
        "return_pct": ret_pct,
        "cost_bps_roundtrip": round(ret_info["cost_bps_roundtrip"], 2),
        "max_up_pct": max_up,
        "max_drawdown_pct": max_dd,
        "hold_days": int(hold_days),
        "is_win": ret_pct > 0,
        "tp1_reached": bool(tp1_reached),
        "partial_taken": bool(partial_taken),
    }
