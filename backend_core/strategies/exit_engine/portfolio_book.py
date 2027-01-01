# -*- coding: utf-8 -*-
"""L1 统一逐日盯市（MTM）组合账本：抽离并升级自 RPE 逐日盯市引擎。

支持：
- 并发持仓槽位上限（max_positions）与单笔仓位比例上限（position_fraction）
- 每日先平仓释放现金、再按优先级建仓，最后按当日收盘价逐日盯市（MTM）
- 输出权益曲线、累计净收益、年化收益、最大回撤、回撤修复天数、夏普比率、Calmar 比率、平均资金利用率
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from .types import DEFAULT_SURVIVORSHIP_BIAS_DISCLOSURE


def simulate_mtm_portfolio(
    trades: Sequence[Dict[str, Any]],
    *,
    price_series_by_code: Optional[Dict[str, Dict[str, float]]] = None,
    max_positions: int = 5,
    position_fraction: Optional[float] = None,
    industry_map: Optional[Dict[str, str]] = None,
    max_industry_weight: Optional[float] = None,
    survivorship_disclosure: Optional[str] = DEFAULT_SURVIVORSHIP_BIAS_DISCLOSURE,
    entry_date_key: str = "entry_date",
    exit_date_key: str = "exit_date",
    entry_price_key: str = "entry_price",
    pnl_key: str = "net_pnl_pct",
    score_key: str = "score",
    code_key: str = "code",
) -> Dict[str, Any]:
    """对已完成单笔模拟的交易列表运行逐日盯市组合账本。

    当提供 ``price_series_by_code``（``{code: {date: close}}``）时，持仓期间每日按收盘价精确盯市；
    缺该映射时，平仓日按最终收益率结转、持仓期间按名义本金计价（平滑退化为事件驱动槽位账本）。
    """
    max_n = max(1, min(50, int(max_positions or 5)))
    if position_fraction is None or float(position_fraction) <= 0:
        frac = 1.0 / float(max_n)
    else:
        frac = min(1.0, max(0.01, float(position_fraction)))

    normalized: List[Dict[str, Any]] = []
    date_set = set()
    for idx, t in enumerate(trades or []):
        ed = str(t.get(entry_date_key) or t.get("date") or "")[:10]
        xd = str(t.get(exit_date_key) or ed)[:10]
        code = str(t.get(code_key) or "")
        if not ed or not code:
            continue
        if xd < ed:
            xd = ed
        try:
            pnl = float(t.get(pnl_key) if t.get(pnl_key) is not None else (t.get("pnl_pct") or 0.0))
        except (TypeError, ValueError):
            pnl = 0.0
        try:
            entry_px = float(t.get(entry_price_key) or t.get("entry") or 0.0)
        except (TypeError, ValueError):
            entry_px = 0.0
        try:
            score = float(t.get(score_key) or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        normalized.append(
            {
                "idx": idx,
                "code": code,
                "entry_date": ed,
                "exit_date": xd,
                "entry_price": entry_px,
                "pnl": pnl,
                "score": score,
                "raw": t,
            }
        )
        date_set.add(ed)
        date_set.add(xd)

    if price_series_by_code:
        min_d = min(date_set) if date_set else ""
        max_d = max(date_set) if date_set else ""
        for code_map in price_series_by_code.values():
            for d in code_map.keys():
                ds = str(d)[:10]
                if min_d <= ds <= max_d:
                    date_set.add(ds)

    all_dates = sorted(date_set)
    if not all_dates:
        return {
            "equity": 1.0,
            "total_return": 0.0,
            "annualized_return": 0.0,
            "max_drawdown": 0.0,
            "max_drawdown_recovery_bars": 0,
            "sharpe": 0.0,
            "calmar": 0.0,
            "avg_utilization": 0.0,
            "taken": 0,
            "skipped": 0,
            "skipped_by_industry_cap": 0,
            "max_positions": max_n,
            "position_fraction": round(frac, 6),
            "max_industry_weight": max_industry_weight,
            "survivorship_bias_disclosure": survivorship_disclosure,
            "equity_curve": [],
            "utilization_curve": [],
        }

    by_entry_date: Dict[str, List[Dict[str, Any]]] = {}
    for row in normalized:
        by_entry_date.setdefault(row["entry_date"], []).append(row)
    for lst in by_entry_date.values():
        lst.sort(key=lambda r: (-r["score"], r["code"], r["idx"]))

    cash = 1.0
    open_pos: List[Dict[str, Any]] = []
    taken = 0
    skipped = 0
    skipped_by_industry_cap = 0
    equity_curve: List[Dict[str, Any]] = []
    util_curve: List[Dict[str, Any]] = []

    def _pos_value(pos: Dict[str, Any], asof: str) -> float:
        if price_series_by_code and pos["entry_price"] > 0:
            px_map = price_series_by_code.get(pos["code"])
            if px_map and asof in px_map and px_map[asof] > 0:
                pos["last_close"] = float(px_map[asof])
            if pos.get("last_close", 0.0) > 0:
                return pos["notional"] * (pos["last_close"] / pos["entry_price"])
        return pos["notional"]

    def _mtm_equity(asof: str) -> float:
        return cash + sum(_pos_value(p, asof) for p in open_pos)

    peak = 1.0
    max_dd = 0.0
    in_recovery = False
    cur_recovery = 0
    max_recovery = 0

    for d in all_dates:
        # 1) 先释放当日到期/平仓持仓
        still: List[Dict[str, Any]] = []
        for pos in open_pos:
            if pos["exit_date"] <= d:
                cash += pos["notional"] * (1.0 + pos["pnl"])
            else:
                still.append(pos)
        open_pos = still

        # 2) 按评分降序建仓
        cands = by_entry_date.get(d) or []
        if cands:
            eq_now = _mtm_equity(d)
            slot_budget = eq_now * frac
            for row in cands:
                if len(open_pos) >= max_n or eq_now <= 0 or cash <= 1e-12:
                    skipped += 1
                    row["raw"]["book_accepted"] = False
                    continue
                alloc = min(slot_budget, cash)
                if alloc <= 1e-12:
                    skipped += 1
                    row["raw"]["book_accepted"] = False
                    continue
                # 组合风控（回测/建议口径）：单行业集中度上限约束
                if industry_map and max_industry_weight is not None and float(max_industry_weight) > 0:
                    ind = industry_map.get(row["code"]) or row["raw"].get("industry")
                    if ind:
                        ind_val = sum(
                            _pos_value(p, d) for p in open_pos if p.get("industry") == ind
                        )
                        if (ind_val + alloc) / eq_now > float(max_industry_weight) + 1e-9:
                            skipped += 1
                            skipped_by_industry_cap += 1
                            row["raw"]["book_accepted"] = False
                            row["raw"]["book_skip_reason"] = "industry_cap"
                            continue
                cash -= alloc
                open_pos.append(
                    {
                        "code": row["code"],
                        "industry": (industry_map.get(row["code"]) if industry_map else None) or row["raw"].get("industry"),
                        "exit_date": row["exit_date"],
                        "entry_price": row["entry_price"],
                        "last_close": row["entry_price"],
                        "notional": alloc,
                        "pnl": row["pnl"],
                    }
                )
                row["raw"]["book_accepted"] = True
                taken += 1

        # 3) 逐日盯市记账
        eq = _mtm_equity(d)
        invested = max(0.0, eq - cash)
        if eq > peak:
            peak = eq
            if in_recovery:
                max_recovery = max(max_recovery, cur_recovery)
                in_recovery = False
                cur_recovery = 0
        dd = (eq / peak - 1.0) if peak > 0 else 0.0
        if dd < max_dd:
            max_dd = dd
        if dd < 0:
            in_recovery = True
            cur_recovery += 1

        equity_curve.append({"date": d, "equity": round(eq, 6), "drawdown": round(dd, 6)})
        util_curve.append({"date": d, "utilization": round((invested / eq) if eq > 0 else 0.0, 6)})

    # 结转剩余持仓
    for pos in open_pos:
        cash += pos["notional"] * (1.0 + pos["pnl"])
    if in_recovery:
        max_recovery = max(max_recovery, cur_recovery)

    eq_vals = [pt["equity"] for pt in equity_curve] or [1.0]
    daily_rets: List[float] = []
    for i in range(1, len(eq_vals)):
        if eq_vals[i - 1] > 0:
            daily_rets.append(eq_vals[i] / eq_vals[i - 1] - 1.0)

    ann_ret = 0.0
    sharpe = 0.0
    if daily_rets:
        mu = sum(daily_rets) / len(daily_rets)
        var = sum((r - mu) ** 2 for r in daily_rets) / len(daily_rets)
        sd = math.sqrt(var)
        ann_ret = (1.0 + mu) ** 252 - 1.0
        sharpe = (mu / sd * math.sqrt(252)) if sd > 1e-12 else 0.0

    abs_dd = abs(max_dd)
    calmar = (ann_ret / abs_dd) if abs_dd > 1e-9 else 0.0
    avg_util = (sum(u["utilization"] for u in util_curve) / len(util_curve)) if util_curve else 0.0

    return {
        "equity": round(eq_vals[-1], 6),
        "total_return": round(eq_vals[-1] - 1.0, 6),
        "annualized_return": round(ann_ret, 6),
        "max_drawdown": round(abs_dd, 6),
        "max_drawdown_recovery_bars": int(max_recovery),
        "sharpe": round(sharpe, 4),
        "calmar": round(calmar, 4),
        "avg_utilization": round(avg_util, 6),
        "taken": taken,
        "skipped": skipped,
        "skipped_by_industry_cap": skipped_by_industry_cap,
        "max_positions": max_n,
        "position_fraction": round(frac, 6),
        "max_industry_weight": max_industry_weight,
        "survivorship_bias_disclosure": survivorship_disclosure,
        "equity_curve": equity_curve,
        "utilization_curve": util_curve,
    }
