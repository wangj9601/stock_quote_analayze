# -*- coding: utf-8 -*-
"""统一回测出场执行与撮合底座（L1）核心数据契约。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional

StopTrigger = Literal["close", "intraday"]

DEFAULT_SURVIVORSHIP_BIAS_DISCLOSURE = (
    "回测股票池仅含当前在市样本，尚未完整纳入历史退市股，回测绩效存在一定幸存者偏差，仅供投研参考。"
)


@dataclass(frozen=True)
class CostConfig:
    """A 股交易成本模型配置：
    - commission_bps: 双边佣金（默认 5 bps = 万分之五）
    - slippage_bps: 双边滑点（默认 5 bps）
    - stamp_duty_bps: A 股卖出单边印花税（默认 5 bps，ETF 免征）
    - transfer_fee_bps: A 股双边过户费（默认 0.1 bps = 十万分之一，ETF 免征）
    - min_commission_cny: A 股单笔最低佣金（默认 5.0 元；仅在传入 trade_notional > 0 时生效）
    """

    commission_bps: float = 5.0
    slippage_bps: float = 5.0
    stamp_duty_bps: float = 5.0
    transfer_fee_bps: float = 0.0
    min_commission_cny: float = 0.0

    @classmethod
    def a_share_standard(cls) -> "CostConfig":
        """中国 A 股完整四费标准口径（双边佣金 5bps + 最低 5 元 + 双边过户费 0.1bps + 双边滑点 5bps + 卖出印花税 5bps）。"""
        return cls(
            commission_bps=5.0,
            slippage_bps=5.0,
            stamp_duty_bps=5.0,
            transfer_fee_bps=0.1,
            min_commission_cny=5.0,
        )

    @classmethod
    def zero(cls) -> "CostConfig":
        """零费用口径（兼容旧基线对比）。"""
        return cls(
            commission_bps=0.0,
            slippage_bps=0.0,
            stamp_duty_bps=0.0,
            transfer_fee_bps=0.0,
            min_commission_cny=0.0,
        )

    @classmethod
    def from_dict(cls, raw: Optional[Dict[str, Any]], *, default_zero: bool = False) -> "CostConfig":
        if not isinstance(raw, dict):
            return cls.zero() if default_zero else cls()
        def_comm = 0.0 if default_zero else 5.0
        def_slip = 0.0 if default_zero else 5.0
        def_stamp = 0.0 if default_zero else 5.0
        return cls(
            commission_bps=max(0.0, float(raw.get("commission_bps", def_comm) or 0.0)),
            slippage_bps=max(0.0, float(raw.get("slippage_bps", def_slip) or 0.0)),
            stamp_duty_bps=max(0.0, float(raw.get("stamp_duty_bps", def_stamp) or 0.0)),
            transfer_fee_bps=max(0.0, float(raw.get("transfer_fee_bps", 0.0) or 0.0)),
            min_commission_cny=max(0.0, float(raw.get("min_commission_cny", 0.0) or 0.0)),
        )


@dataclass
class ExitLeg:
    """单次平仓腿（支持分批止盈与全仓平仓）。"""

    date: str
    price: float
    fraction: float
    reason: str
    signal_type: Optional[str] = None


@dataclass
class ExitDecision:
    """单日出场判定结果。"""

    action: Literal["hold", "partial", "full"] = "hold"
    reason: str = ""
    price: Optional[float] = None
    fraction: float = 1.0
    signal_type: Optional[str] = None
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PositionState:
    """统一持仓状态（由 runner.py 维护，供策略插件与通用积木读取）。"""

    code: str
    entry_date: str
    entry_price: float
    name: Optional[str] = None
    stop_price: Optional[float] = None
    initial_stop_price: Optional[float] = None
    target_price: Optional[float] = None
    running_high: float = 0.0
    running_low: float = 0.0
    remaining_fraction: float = 1.0
    bars_held: int = 0
    exit_delay_days: int = 0
    pending_exit: Optional[ExitDecision] = None
    legs: List[ExitLeg] = field(default_factory=list)
    extra: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.running_high <= 0:
            self.running_high = float(self.entry_price)
        if self.running_low <= 0:
            self.running_low = float(self.entry_price)
        if self.initial_stop_price is None and self.stop_price is not None:
            self.initial_stop_price = float(self.stop_price)


@dataclass
class TradeResult:
    """统一单笔回测交易结果。"""

    code: str
    entry_date: str
    entry_price: float
    exit_date: str
    exit_price: float
    exit_reason: str
    bars_held: int
    gross_pnl_pct: float
    net_pnl_pct: float
    cost_bps_roundtrip: float
    r_multiple: float
    mfe_pct: float
    mae_pct: float
    partial_taken: bool = False
    exit_blocked: bool = False
    signal_type: Optional[str] = None
    legs: List[ExitLeg] = field(default_factory=list)
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "entry_date": self.entry_date,
            "entry_price": round(float(self.entry_price), 4),
            "exit_date": self.exit_date,
            "exit_price": round(float(self.exit_price), 4),
            "exit_reason": self.exit_reason,
            "bars_held": int(self.bars_held),
            "gross_pnl_pct": round(float(self.gross_pnl_pct), 6),
            "net_pnl_pct": round(float(self.net_pnl_pct), 6),
            "cost_bps_roundtrip": round(float(self.cost_bps_roundtrip), 2),
            "r_multiple": round(float(self.r_multiple), 4),
            "max_favorable_excursion_pct": round(float(self.mfe_pct), 6),
            "max_adverse_excursion_pct": round(float(self.mae_pct), 6),
            "partial_taken": bool(self.partial_taken),
            "exit_blocked": bool(self.exit_blocked),
            "signal_type": self.signal_type,
            "legs": [
                {
                    "date": lg.date,
                    "price": round(float(lg.price), 4),
                    "fraction": round(float(lg.fraction), 4),
                    "reason": lg.reason,
                    "signal_type": lg.signal_type,
                }
                for lg in self.legs
            ],
            "extra": dict(self.extra),
        }
