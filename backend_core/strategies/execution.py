"""回测成交口径：涨停买不到、跳空按开盘价、止损与目标价。

选股条件不放在这里。各策略回测在得到下一根 K 线后调用。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def limit_up_ratio(code: str) -> float:
    """A 股涨跌幅上限。未识别的代码按主板 10%。"""
    raw = str(code or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return 0.10
    if len(digits) <= 5:
        return 0.0  # 港股无此涨跌停
    c = digits.zfill(6)[-6:]
    if c.startswith(("300", "301", "688", "689")):
        return 0.20
    if c.startswith(("43", "83", "87", "88", "92")) or c.startswith(("8", "4")):
        return 0.30
    return 0.10


def unfillable_limit_up(code: str, prev_close: Any, bar: Optional[Dict[str, Any]]) -> bool:
    """开盘封在涨停且最低价没有离开开盘，视为买不到。缺前收则不拦截。"""
    if not bar or prev_close is None:
        return False
    try:
        prev = float(prev_close)
        op = float(bar.get("open"))
    except (TypeError, ValueError):
        return False
    if prev <= 0 or op <= 0:
        return False
    ratio = limit_up_ratio(code)
    if ratio <= 0:
        return False
    limit_px = prev * (1.0 + ratio)
    if op < limit_px * 0.998:
        return False
    try:
        lo = bar.get("low")
        if lo is None:
            return True
        return float(lo) >= op * 0.999
    except (TypeError, ValueError):
        return True


def gap_up_exceeds(prev_close: Any, open_px: Any, max_gap: float = 0.03) -> bool:
    """次日高开超过 max_gap 则放弃追价。缺前收不拦截。"""
    if prev_close is None or open_px is None:
        return False
    try:
        prev = float(prev_close)
        op = float(open_px)
    except (TypeError, ValueError):
        return False
    if prev <= 0 or op <= 0:
        return False
    return op / prev - 1.0 > float(max_gap) + 1e-12


def stop_fill_price(bar: Dict[str, Any], stop_price: float) -> float:
    """开盘已跌破止损按开盘价，否则按止损价。"""
    try:
        op = bar.get("open")
        if op is not None and float(op) > 0 and float(op) <= float(stop_price):
            return float(op)
    except (TypeError, ValueError):
        pass
    return float(stop_price)


def target_fill_price(bar: Dict[str, Any], target_price: float) -> float:
    """开盘已高于目标价按开盘价，否则按目标价。"""
    try:
        op = bar.get("open")
        if op is not None and float(op) > 0 and float(op) >= float(target_price):
            return float(op)
    except (TypeError, ValueError):
        pass
    return float(target_price)


def board_bucket(code: str) -> str:
    raw = "".join(ch for ch in str(code or "") if ch.isdigit())
    c = raw.zfill(6)[-6:] if raw else ""
    if c.startswith(("300", "301")):
        return "cyb"
    if c.startswith(("688", "689")):
        return "star"
    if c.startswith(("43", "83", "87", "88", "92")) or (c.startswith(("8", "4")) and len(c) == 6):
        return "bj"
    if c.startswith("6"):
        return "sh_main"
    return "sz_main"


def cap_signals_by_board(
    signals: List[Dict[str, Any]],
    max_per_board: int,
    *,
    score_key: str = "score",
) -> List[Dict[str, Any]]:
    """同一交易日、同一板块桶最多保留得分最高的若干条。0 或负数表示不限制。"""
    if not signals or int(max_per_board or 0) <= 0:
        return list(signals or [])
    ranked = sorted(
        signals,
        key=lambda s: float(s.get(score_key) or 0),
        reverse=True,
    )
    kept: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}
    for row in ranked:
        bucket = board_bucket(str(row.get("code") or ""))
        n = counts.get(bucket, 0)
        if n >= int(max_per_board):
            continue
        counts[bucket] = n + 1
        kept.append(row)
    return kept


def cap_loss_stop(entry_price: float, stop_price: Optional[float], max_loss_pct: float) -> Optional[float]:
    """止损价不低于入场价 × (1 - 最大亏损)。更近的结构止损保留。"""
    if entry_price <= 0:
        return stop_price
    try:
        cap = float(max_loss_pct)
    except (TypeError, ValueError):
        cap = 0.06
    if cap <= 0:
        return stop_price
    floor_px = float(entry_price) * (1.0 - cap)
    if stop_price is None:
        return floor_px
    try:
        return max(float(stop_price), floor_px)
    except (TypeError, ValueError):
        return floor_px


def simulate_slot_book(
    trades: List[Dict[str, Any]],
    *,
    position_fraction: float = 1.0,
    max_positions: int = 5,
    pnl_key: str = "pnl_pct",
    entry_key: str = "entry_date",
    exit_key: str = "exit_date",
) -> Dict[str, Any]:
    """有上限的组合账本：每笔占用权益的固定比例，仓位或现金不够就放弃。

    平仓日早于或等于下一笔开仓日时先释放现金。收益率按价格盈亏计，
    不再把重叠交易逐笔复利到满仓。回撤为负值（净值/峰值 - 1）。
    """
    try:
        frac = float(position_fraction)
    except (TypeError, ValueError):
        frac = 1.0
    if frac <= 0 or frac > 1:
        frac = 1.0
    try:
        max_n = int(max_positions)
    except (TypeError, ValueError):
        max_n = 5
    max_n = max(1, min(50, max_n))

    rows: List[tuple] = []
    for i, trade in enumerate(trades or []):
        entry = str(trade.get(entry_key) or trade.get("date") or "")[:10]
        exit_d = str(trade.get(exit_key) or entry)[:10]
        try:
            pnl = float(trade.get(pnl_key) or 0.0)
        except (TypeError, ValueError):
            pnl = 0.0
        rows.append((entry, i, exit_d, pnl, trade))
    rows.sort(key=lambda x: (x[0], x[1]))

    cash = 1.0
    open_pos: List[Dict[str, Any]] = []
    taken = 0
    skipped = 0
    equity_curve: List[Dict[str, Any]] = []
    peak = 1.0
    max_dd = 0.0
    in_recovery = False
    cur_recovery = 0
    recovery_bars = 0

    def _mark(date: str, equity: float) -> None:
        nonlocal peak, max_dd, in_recovery, cur_recovery, recovery_bars
        if equity > peak:
            peak = equity
            if in_recovery:
                recovery_bars = max(recovery_bars, cur_recovery)
                in_recovery = False
                cur_recovery = 0
        dd = (equity / peak - 1.0) if peak > 0 else 0.0
        if dd < max_dd:
            max_dd = dd
        if dd < 0:
            in_recovery = True
            cur_recovery += 1
        equity_curve.append(
            {
                "step": len(equity_curve) + 1,
                "date": date,
                "equity": round(equity, 6),
                "drawdown": round(dd, 6),
            }
        )

    def _equity() -> float:
        return cash + sum(float(p["notional"]) for p in open_pos)

    def _release(asof: str) -> None:
        nonlocal cash
        still: List[Dict[str, Any]] = []
        closed: List[Dict[str, Any]] = []
        for pos in open_pos:
            if str(pos["exit"]) <= asof:
                closed.append(pos)
            else:
                still.append(pos)
        open_pos[:] = still
        closed.sort(key=lambda p: (str(p["exit"]), int(p["i"])))
        for pos in closed:
            cash += float(pos["notional"]) * (1.0 + float(pos["pnl"]))
            _mark(str(pos["exit"]), _equity())

    for entry, i, exit_d, pnl, trade in rows:
        _release(entry)
        equity = _equity()
        reserve = frac * equity
        if len(open_pos) >= max_n or equity <= 0 or cash + 1e-9 < reserve:
            skipped += 1
            trade["book_accepted"] = False
            continue
        cash -= reserve
        open_pos.append({"exit": exit_d, "notional": reserve, "pnl": pnl, "i": i})
        trade["book_accepted"] = True
        taken += 1

    _release("9999-12-31")
    if in_recovery:
        recovery_bars = max(recovery_bars, cur_recovery)
    final_equity = cash + sum(float(p["notional"]) for p in open_pos)
    return {
        "equity": final_equity,
        "total_return": final_equity - 1.0,
        "max_drawdown": max_dd,
        "max_drawdown_recovery_bars": int(recovery_bars),
        "equity_curve": equity_curve,
        "taken": taken,
        "skipped": skipped,
        "max_positions": max_n,
        "position_fraction": frac,
    }
