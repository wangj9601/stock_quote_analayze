# -*- coding: utf-8 -*-
"""L1 统一逐日持仓模拟循环：强制执行 T+1、防同日高点反杀、同日先止损后止盈、一字跌停顺延与三费记账。"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence

from .cost_model import calc_blended_legs_return
from .execution_rules import is_suspended_bar, stop_fill_price, target_fill_price, unfillable_limit_down
from .types import CostConfig, ExitDecision, ExitLeg, PositionState, StopTrigger, TradeResult

RuleEvaluator = Callable[[PositionState, Dict[str, Any], int], ExitDecision]
StateUpdater = Callable[[PositionState, Dict[str, Any], int], None]


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def simulate_position_lifecycle(
    *,
    code: str,
    entry_date: str,
    entry_price: float,
    future_bars: Sequence[Dict[str, Any]],
    stop_trigger: StopTrigger = "close",
    stop_price: Optional[float] = None,
    target_price: Optional[float] = None,
    name: Optional[str] = None,
    market_type: str = "CN",
    min_hold_bars: int = 1,
    horizon_days: int = 20,
    max_exit_delay_days: int = 5,
    defer_on_limit_down: bool = True,
    freeze_on_suspension: bool = True,
    trade_notional: Optional[float] = None,
    cost: Optional[CostConfig] = None,
    custom_evaluator: Optional[RuleEvaluator] = None,
    post_bar_updater: Optional[StateUpdater] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> TradeResult:
    """统一逐日持仓执行引擎（L1 硬契约）：

    1. **尊重策略触发基因**：``stop_trigger="close"`` 仅收盘跌破止损才确认离场；
       ``stop_trigger="intraday"`` 盘中低点触及止损即按跳空/止损价成交。
    2. **防同日高点反杀**：严格先判定当日出场，收盘后再更新 ``running_high`` 与次日止损线。
    3. **日线同日冲突保守顺序**：同一根日线既触止损又触止盈、无法还原盘中先后时，一律先止损。
    4. **A 股一字跌停顺延**：触发出场当日若一字跌停卖不出，顺延最多 ``max_exit_delay_days`` 日，
       超期仍无法成交则记 ``exit_blocked``。
    """
    cost_cfg = cost if cost is not None else CostConfig()
    pos = PositionState(
        code=str(code),
        name=name,
        entry_date=str(entry_date)[:10],
        entry_price=float(entry_price),
        stop_price=_f(stop_price),
        initial_stop_price=_f(stop_price),
        target_price=_f(target_price),
        extra=dict(extra or {}),
    )
    if not future_bars or entry_price <= 0:
        return TradeResult(
            code=pos.code,
            entry_date=pos.entry_date,
            entry_price=pos.entry_price,
            exit_date=pos.entry_date,
            exit_price=pos.entry_price,
            exit_reason="no_future_bars",
            bars_held=0,
            gross_pnl_pct=0.0,
            net_pnl_pct=0.0,
            cost_bps_roundtrip=0.0,
            r_multiple=0.0,
            mfe_pct=0.0,
            mae_pct=0.0,
        )

    window = list(future_bars[: max(1, int(horizon_days or len(future_bars)))])
    mfe = 0.0
    mae = 0.0
    prev_close = float(entry_price)
    exit_blocked = False
    final_reason = "horizon_end"
    final_date = str(window[-1].get("date") or pos.entry_date)[:10]
    final_signal_type: Optional[str] = None

    for bar_i, bar in enumerate(window, start=1):
        dt = str(bar.get("date") or "")[:10]
        hi = _f(bar.get("high")) or _f(bar.get("close")) or pos.entry_price
        lo = _f(bar.get("low")) or _f(bar.get("close")) or pos.entry_price
        cl = _f(bar.get("close")) or pos.entry_price
        pos.bars_held = bar_i

        mfe = max(mfe, hi / pos.entry_price - 1.0)
        mae = min(mae, lo / pos.entry_price - 1.0)

        # A 股停牌日：当日冻结买卖，不触发盘中止损/止盈，也不成交顺延出场，保持盯市
        if freeze_on_suspension and is_suspended_bar(bar):
            prev_close = cl
            continue

        # A 股 T+1：入场当日（前 min_hold_bars 根）不可卖出，仅更新收盘后状态
        if bar_i <= int(min_hold_bars or 0) and dt <= pos.entry_date:
            pos.running_high = max(pos.running_high, hi)
            pos.running_low = min(pos.running_low, lo)
            if post_bar_updater:
                post_bar_updater(pos, bar, bar_i)
            prev_close = cl
            continue

        # 1) 判定当日出场决策（严禁在此之前用当根 hi 抬升 pos.running_high）
        decision = pos.pending_exit if pos.pending_exit is not None else ExitDecision(action="hold")

        if decision.action == "hold":
            # 1a) 同日保守顺序：先判硬止损，再判止盈/自定义规则
            if pos.stop_price is not None:
                if stop_trigger == "intraday":
                    if lo <= pos.stop_price:
                        decision = ExitDecision(
                            action="full",
                            reason="stop_loss",
                            price=stop_fill_price(bar, pos.stop_price),
                        )
                else:
                    if cl <= pos.stop_price:
                        decision = ExitDecision(
                            action="full",
                            reason="stop_loss",
                            price=cl,
                        )

            # 1b) 若未触发止损，检查止盈目标
            if decision.action == "hold" and pos.target_price is not None and hi >= pos.target_price:
                decision = ExitDecision(
                    action="full",
                    reason="target_hit",
                    price=target_fill_price(bar, pos.target_price),
                )

            # 1c) 策略自定义规则插件
            if decision.action == "hold" and custom_evaluator is not None:
                decision = custom_evaluator(pos, bar, bar_i)

        # 2) 一字跌停顺延检查
        if decision.action != "hold" and defer_on_limit_down and unfillable_limit_down(pos.code, prev_close, bar, pos.name):
            pos.exit_delay_days += 1
            if pos.exit_delay_days <= int(max_exit_delay_days or 5):
                pos.pending_exit = ExitDecision(
                    action=decision.action,
                    reason=decision.reason,
                    price=None,  # 顺延至次日重新按收盘价/触发价成交
                    fraction=decision.fraction,
                    signal_type=decision.signal_type,
                    meta=decision.meta,
                )
                pos.running_high = max(pos.running_high, hi)
                pos.running_low = min(pos.running_low, lo)
                prev_close = cl
                continue
            # 超出最大顺延天数，强制按当日收盘记 exit_blocked
            exit_blocked = True
            decision = ExitDecision(
                action="full",
                reason="exit_blocked",
                price=cl,
                fraction=1.0,
                signal_type=decision.signal_type,
            )

        # 3) 执行平仓决策
        if decision.action == "partial" and pos.remaining_fraction > 1e-9:
            sell_frac = min(pos.remaining_fraction, max(0.0, float(decision.fraction)))
            if sell_frac > 1e-9:
                fill_px = float(decision.price) if decision.price is not None else cl
                pos.legs.append(
                    ExitLeg(
                        date=dt,
                        price=fill_px,
                        fraction=sell_frac,
                        reason=decision.reason or "partial_take_profit",
                        signal_type=decision.signal_type,
                    )
                )
                pos.remaining_fraction = max(0.0, pos.remaining_fraction - sell_frac)
                pos.pending_exit = None
                pos.exit_delay_days = 0
                if pos.remaining_fraction <= 1e-9:
                    final_reason = decision.reason or "partial_take_profit"
                    final_date = dt
                    final_signal_type = decision.signal_type
                    break
        elif decision.action == "full":
            fill_px = float(decision.price) if decision.price is not None else cl
            pos.legs.append(
                ExitLeg(
                    date=dt,
                    price=fill_px,
                    fraction=pos.remaining_fraction,
                    reason=decision.reason or "exit",
                    signal_type=decision.signal_type,
                )
            )
            pos.remaining_fraction = 0.0
            final_reason = decision.reason or "exit"
            final_date = dt
            final_signal_type = decision.signal_type
            break

        # 4) 收盘后更新前序高点与次日生效状态
        pos.running_high = max(pos.running_high, hi)
        pos.running_low = min(pos.running_low, lo)
        if post_bar_updater is not None:
            post_bar_updater(pos, bar, bar_i)
        prev_close = cl

    # 观察期满仍有余仓，按末日收盘平仓
    if pos.remaining_fraction > 1e-9:
        last_bar = window[-1]
        last_dt = str(last_bar.get("date") or pos.entry_date)[:10]
        last_cl = _f(last_bar.get("close")) or pos.entry_price
        pos.legs.append(
            ExitLeg(
                date=last_dt,
                price=last_cl,
                fraction=pos.remaining_fraction,
                reason="horizon_end",
            )
        )
        pos.remaining_fraction = 0.0
        final_reason = "horizon_end"
        final_date = last_dt

    blended = calc_blended_legs_return(
        pos.entry_price,
        pos.legs,
        cost_cfg,
        market_type=market_type,
        initial_stop_price=pos.initial_stop_price,
        trade_notional=trade_notional,
    )
    return TradeResult(
        code=pos.code,
        entry_date=pos.entry_date,
        entry_price=pos.entry_price,
        exit_date=final_date,
        exit_price=blended["blended_exit_price"],
        exit_reason=final_reason,
        bars_held=pos.bars_held,
        gross_pnl_pct=blended["gross_pnl_pct"],
        net_pnl_pct=blended["net_pnl_pct"],
        cost_bps_roundtrip=blended["cost_bps_roundtrip"],
        r_multiple=blended["r_multiple"],
        mfe_pct=mfe,
        mae_pct=mae,
        partial_taken=len(pos.legs) > 1,
        exit_blocked=exit_blocked,
        signal_type=final_signal_type,
        legs=pos.legs,
        extra=pos.extra,
    )
