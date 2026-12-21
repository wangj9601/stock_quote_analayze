# -*- coding: utf-8 -*-
"""L1 统一三费成本模型：双边佣金 + 双边滑点 + A股卖出单边印花税，支持分批加权收益计算。"""

from __future__ import annotations

from typing import Dict, Optional, Sequence

from .types import CostConfig, ExitLeg


def effective_stamp_duty_bps(cost: CostConfig, *, market_type: str = "CN") -> float:
    """A 股卖出收单边印花税；ETF 免征印花税；港股按传入配置处理。"""
    mt = str(market_type or "CN").strip().upper()
    if mt == "ETF":
        return 0.0
    return max(0.0, float(cost.stamp_duty_bps or 0.0))


def calc_roundtrip_net_return(
    entry_price: float,
    exit_price: float,
    cost: CostConfig,
    *,
    market_type: str = "CN",
) -> Dict[str, float]:
    """计算单腿全仓平仓的毛收益、扣三费净收益与往返总费率(bps)。"""
    if entry_price <= 0:
        return {
            "gross_pnl_pct": 0.0,
            "net_pnl_pct": 0.0,
            "entry_exec_price": 0.0,
            "exit_exec_price": 0.0,
            "cost_bps_roundtrip": 0.0,
        }
    comm = max(0.0, float(cost.commission_bps or 0.0)) / 10000.0
    slip = max(0.0, float(cost.slippage_bps or 0.0)) / 10000.0
    stamp_bps = effective_stamp_duty_bps(cost, market_type=market_type)
    stamp = stamp_bps / 10000.0

    gross = float(exit_price) / float(entry_price) - 1.0
    buy_unit_cost = float(entry_price) * (1.0 + slip) * (1.0 + comm)
    sell_unit_proceeds = float(exit_price) * (1.0 - slip) * (1.0 - comm - stamp)
    net = (sell_unit_proceeds / buy_unit_cost - 1.0) if buy_unit_cost > 0 else 0.0
    roundtrip_bps = 2.0 * (float(cost.commission_bps or 0.0) + float(cost.slippage_bps or 0.0)) + stamp_bps
    return {
        "gross_pnl_pct": gross,
        "net_pnl_pct": net,
        "entry_exec_price": buy_unit_cost,
        "exit_exec_price": sell_unit_proceeds,
        "cost_bps_roundtrip": roundtrip_bps,
    }


def calc_blended_legs_return(
    entry_price: float,
    legs: Sequence[ExitLeg],
    cost: CostConfig,
    *,
    market_type: str = "CN",
    initial_stop_price: Optional[float] = None,
) -> Dict[str, float]:
    """计算多腿分批平仓的加权毛收益、加权净收益与加权 R 倍数。"""
    if entry_price <= 0 or not legs:
        return {
            "gross_pnl_pct": 0.0,
            "net_pnl_pct": 0.0,
            "blended_exit_price": float(entry_price),
            "cost_bps_roundtrip": 0.0,
            "r_multiple": 0.0,
        }
    total_frac = sum(max(0.0, float(lg.fraction)) for lg in legs)
    if total_frac <= 1e-12:
        return {
            "gross_pnl_pct": 0.0,
            "net_pnl_pct": 0.0,
            "blended_exit_price": float(entry_price),
            "cost_bps_roundtrip": 0.0,
            "r_multiple": 0.0,
        }
    gross_acc = 0.0
    net_acc = 0.0
    px_acc = 0.0
    cost_bps = 0.0
    for lg in legs:
        w = max(0.0, float(lg.fraction)) / total_frac
        r = calc_roundtrip_net_return(entry_price, float(lg.price), cost, market_type=market_type)
        gross_acc += w * r["gross_pnl_pct"]
        net_acc += w * r["net_pnl_pct"]
        px_acc += w * float(lg.price)
        cost_bps = r["cost_bps_roundtrip"]

    r_mult = 0.0
    if initial_stop_price is not None and 0 < float(initial_stop_price) < float(entry_price):
        init_risk = float(entry_price) - float(initial_stop_price)
        r_mult = (px_acc - float(entry_price)) / init_risk

    return {
        "gross_pnl_pct": gross_acc,
        "net_pnl_pct": net_acc,
        "blended_exit_price": px_acc,
        "cost_bps_roundtrip": cost_bps,
        "r_multiple": r_mult,
    }
