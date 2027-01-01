# -*- coding: utf-8 -*-
"""L1 统一 A 股四费成本模型：双边佣金(含最低5元门槛) + 双边过户费 + 双边滑点 + A股卖出单边印花税。"""

from __future__ import annotations

from typing import Dict, Optional, Sequence

from .types import CostConfig, ExitLeg


def effective_stamp_duty_bps(cost: CostConfig, *, market_type: str = "CN") -> float:
    """A 股卖出收单边印花税；ETF 免征印花税；港股按传入配置处理。"""
    mt = str(market_type or "CN").strip().upper()
    if mt == "ETF":
        return 0.0
    return max(0.0, float(cost.stamp_duty_bps or 0.0))


def effective_transfer_fee_bps(cost: CostConfig, *, market_type: str = "CN") -> float:
    """A 股双边过户费（默认 0.1 bps）；ETF / 港股默认免收 A 股过户费。"""
    mt = str(market_type or "CN").strip().upper()
    if mt in ("ETF", "HK"):
        return 0.0
    return max(0.0, float(getattr(cost, "transfer_fee_bps", 0.0) or 0.0))


def effective_commission_rate(
    cost: CostConfig,
    *,
    trade_notional: Optional[float] = None,
) -> float:
    """计算单边有效佣金率（小数）。

    当显式提供单笔名义金额 ``trade_notional > 0`` 且 ``commission_bps > 0`` 时，
    按 ``max(notional * comm, min_commission_cny) / notional`` 体现 A 股单笔最低 5 元佣金；
    未传 ``trade_notional`` 时退化为纯比例 ``commission_bps / 10000``（向后兼容旧调用）。
    """
    comm_bps = max(0.0, float(cost.commission_bps or 0.0))
    rate = comm_bps / 10000.0
    min_cny = max(0.0, float(getattr(cost, "min_commission_cny", 0.0) or 0.0))
    if comm_bps > 0 and min_cny > 0 and trade_notional is not None and float(trade_notional) > 0:
        min_rate = min_cny / float(trade_notional)
        return max(rate, min_rate)
    return rate


def calc_roundtrip_net_return(
    entry_price: float,
    exit_price: float,
    cost: CostConfig,
    *,
    market_type: str = "CN",
    trade_notional: Optional[float] = None,
) -> Dict[str, float]:
    """计算单腿全仓平仓的毛收益、扣费净收益与往返总费率(bps)。"""
    if entry_price <= 0:
        return {
            "gross_pnl_pct": 0.0,
            "net_pnl_pct": 0.0,
            "entry_exec_price": 0.0,
            "exit_exec_price": 0.0,
            "cost_bps_roundtrip": 0.0,
        }
    buy_comm = effective_commission_rate(cost, trade_notional=trade_notional)
    sell_notional = (
        float(trade_notional) * (float(exit_price) / float(entry_price))
        if (trade_notional is not None and float(trade_notional) > 0)
        else None
    )
    sell_comm = effective_commission_rate(cost, trade_notional=sell_notional)

    slip_bps = max(0.0, float(cost.slippage_bps or 0.0))
    slip = slip_bps / 10000.0
    stamp_bps = effective_stamp_duty_bps(cost, market_type=market_type)
    stamp = stamp_bps / 10000.0
    transfer_bps = effective_transfer_fee_bps(cost, market_type=market_type)
    transfer = transfer_bps / 10000.0

    gross = float(exit_price) / float(entry_price) - 1.0
    buy_unit_cost = float(entry_price) * (1.0 + slip) * (1.0 + buy_comm + transfer)
    sell_unit_proceeds = float(exit_price) * (1.0 - slip) * (1.0 - sell_comm - stamp - transfer)
    net = (sell_unit_proceeds / buy_unit_cost - 1.0) if buy_unit_cost > 0 else 0.0
    roundtrip_bps = (
        (buy_comm + sell_comm) * 10000.0
        + 2.0 * (slip_bps + transfer_bps)
        + stamp_bps
    )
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
    trade_notional: Optional[float] = None,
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
    cost_bps_acc = 0.0
    for lg in legs:
        w = max(0.0, float(lg.fraction)) / total_frac
        leg_notional = (float(trade_notional) * w) if (trade_notional is not None and float(trade_notional) > 0) else None
        r = calc_roundtrip_net_return(
            entry_price,
            float(lg.price),
            cost,
            market_type=market_type,
            trade_notional=leg_notional,
        )
        gross_acc += w * r["gross_pnl_pct"]
        net_acc += w * r["net_pnl_pct"]
        px_acc += w * float(lg.price)
        cost_bps_acc += w * r["cost_bps_roundtrip"]

    r_mult = 0.0
    if initial_stop_price is not None and 0 < float(initial_stop_price) < float(entry_price):
        init_risk = float(entry_price) - float(initial_stop_price)
        r_mult = (px_acc - float(entry_price)) / init_risk

    return {
        "gross_pnl_pct": gross_acc,
        "net_pnl_pct": net_acc,
        "blended_exit_price": px_acc,
        "cost_bps_roundtrip": cost_bps_acc,
        "r_multiple": r_mult,
    }
