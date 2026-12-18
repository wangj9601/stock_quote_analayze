# -*- coding: utf-8 -*-
"""SMC 独立策略回测因子归因报告：按买点类型、S/A/B等级、IDM、确认形态、盈亏比、出场原因拆解。"""

from __future__ import annotations

import statistics
from typing import Any, Callable, Dict, List, Optional, Sequence

from .config import (
    exit_reason_label_zh,
    retest_pattern_label_zh,
    signal_type_label_zh,
)


def _bucket_stats(trades: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    valid = [t for t in trades if t.get("return_pct") is not None]
    n = len(valid)
    if n == 0:
        return {
            "count": 0,
            "win_count": 0,
            "loss_count": 0,
            "win_rate": None,
            "avg_return_pct": None,
            "median_return_pct": None,
            "profit_factor": None,
            "avg_hold_days": None,
            "avg_max_up_pct": None,
            "avg_max_drawdown_pct": None,
            "max_win_pct": None,
            "max_loss_pct": None,
        }
    rets = [float(t["return_pct"]) for t in valid]
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(r for r in rets if r < 0))
    pf = round(gross_profit / gross_loss, 2) if gross_loss > 1e-9 else (99.0 if gross_profit > 0 else 0.0)
    holds = [int(t["hold_days"]) for t in valid if t.get("hold_days") is not None]
    ups = [float(t["max_up_pct"]) for t in valid if t.get("max_up_pct") is not None]
    dds = [float(t["max_drawdown_pct"]) for t in valid if t.get("max_drawdown_pct") is not None]
    return {
        "count": n,
        "win_count": len(wins),
        "loss_count": len(losses),
        "win_rate": round(len(wins) / n * 100.0, 2),
        "avg_return_pct": round(sum(rets) / n, 2),
        "median_return_pct": round(statistics.median(rets), 2),
        "profit_factor": pf,
        "avg_hold_days": round(sum(holds) / len(holds), 2) if holds else None,
        "avg_max_up_pct": round(sum(ups) / len(ups), 2) if ups else None,
        "avg_max_drawdown_pct": round(sum(dds) / len(dds), 2) if dds else None,
        "max_win_pct": round(max(rets), 2),
        "max_loss_pct": round(min(rets), 2),
    }


def _group_by(
    trades: Sequence[Dict[str, Any]],
    key_fn: Callable[[Dict[str, Any]], str],
) -> Dict[str, Dict[str, Any]]:
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for t in trades:
        k = str(key_fn(t) or "unknown")
        buckets.setdefault(k, []).append(t)
    return {k: _bucket_stats(v) for k, v in sorted(buckets.items(), key=lambda kv: -len(kv[1]))}


def build_factor_report(
    trades: Sequence[Dict[str, Any]],
    *,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """生成完整的 SMC 回测汇总与多因子归因字典。"""
    overall = _bucket_stats(trades)
    return {
        **(meta or {}),
        "overall": overall,
        "total_trades": overall["count"],
        "win_rate": overall["win_rate"],
        "avg_return_pct": overall["avg_return_pct"],
        "median_return_pct": overall["median_return_pct"],
        "profit_factor": overall["profit_factor"],
        "avg_hold_days": overall["avg_hold_days"],
        "by_signal_type": _group_by(
            trades,
            lambda t: signal_type_label_zh(t.get("signal_type") or "unknown"),
        ),
        "by_trade_grade": _group_by(trades, lambda t: str(t.get("trade_grade") or "none")),
        "by_exit_reason": _group_by(
            trades,
            lambda t: exit_reason_label_zh(t.get("exit_reason") or "unknown"),
        ),
        "by_idm": _group_by(
            trades,
            lambda t: (
                "扫单后二次诱盘"
                if (t.get("detail") or {}).get("idm_detected")
                else "无二次诱盘"
            ),
        ),
        "by_retest_pattern": _group_by(
            trades,
            lambda t: retest_pattern_label_zh(
                (t.get("detail") or {}).get("retest_pattern") or "none"
            ),
        ),
        "by_rr_grade": _group_by(
            trades,
            lambda t: str((t.get("detail") or {}).get("rr_grade") or "unknown"),
        ),
        "by_displacement_kind": _group_by(
            trades,
            lambda t: str((t.get("detail") or {}).get("displacement_kind") or "none"),
        ),
        "by_pd_zone": _group_by(
            trades,
            lambda t: str((t.get("detail") or {}).get("pd_zone") or "unknown"),
        ),
        "by_weekly_bear": _group_by(
            trades,
            lambda t: "weekly_bear" if (t.get("detail") or {}).get("weekly_bear") else "weekly_non_bear",
        ),
        "by_ob_volume": _group_by(
            trades,
            lambda t: "vol_confirmed" if (t.get("detail") or {}).get("ob_volume_confirmed") else "vol_normal",
        ),
        "by_market_regime": _group_by(
            trades,
            lambda t: str((t.get("detail") or {}).get("market_regime") or "unknown"),
        ),
    }
