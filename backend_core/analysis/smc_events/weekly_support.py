# -*- coding: utf-8 -*-
"""SMC 周线事件：已收盘周解析、日→周聚合参数与窗口常量。

与分析页周线现算口径对齐：
- 周 K 日期 = 日历周五标签（``week_label=friday``）
- 仅处理已收盘周（复用 GMS ``week_calendar``）
- ``max_bars=120``、``min_swing_bars=DEFAULT_MIN_SWING_BARS//2``
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend_core.analysis.market_structure import aggregate_daily_to_weekly
from backend_core.analysis.swing_zigzag import DEFAULT_MIN_SWING_BARS
from backend_core.strategies.gms.week_calendar import (
    friday_label_for_date,
    is_week_closed,
    normalize_date_str,
    resolve_closed_week_friday,
)

WEEKLY_LOOKBACK_BARS = 120
WEEKLY_MIN_SWING_BARS = max(1, DEFAULT_MIN_SWING_BARS // 2 or 1)
# 约 120 根周 K + 缓冲（含长假）
WEEKLY_LOOKBACK_CALENDAR_DAYS = 1000


def _as_date(value: Any) -> Optional[date]:
    s = normalize_date_str(value)
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def week_monday_for_friday(friday_label: str) -> str:
    fri = _as_date(friday_label)
    if fri is None:
        return ""
    return (fri - timedelta(days=4)).isoformat()


def week_span_for_friday(friday_label: str) -> Tuple[str, str]:
    """返回自然周 [周一, 周五标签]。"""
    fri_s = normalize_date_str(friday_label)
    mon_s = week_monday_for_friday(fri_s)
    return mon_s, fri_s


def resolve_smc_weekly_target_friday(
    as_of: Optional[str],
    trade_dates: Sequence[str],
) -> Optional[str]:
    """解析 SMC 周线目标周五：截至 as_of 的最近已收盘周。

    约束周五标签 ``F <= as_of``，避免交易日样本未覆盖未来时，
    ``is_week_closed`` 把尚未到来的周五误判为已收盘。
    """
    a = normalize_date_str(as_of)
    if not a:
        return None
    td = [normalize_date_str(x) for x in trade_dates if normalize_date_str(x)]
    td_set = set(td)
    end = date.fromisoformat(a)
    start = end - timedelta(days=400)
    best: Optional[str] = None
    cur = start
    while cur <= end:
        if cur.weekday() == 4:
            fri = cur.isoformat()
            if is_week_closed(fri, a, td_set):
                best = fri
        cur += timedelta(days=1)
    if best is not None:
        return best
    # 回退：仍走 GMS 解析，但丢弃晚于 as_of 的结果
    got = resolve_closed_week_friday(a, td)
    if got and got <= a:
        return got
    return None


def list_closed_week_fridays_in_range(
    start_date: str,
    end_date: str,
    trade_dates: Sequence[str],
    *,
    as_of: Optional[str] = None,
) -> List[str]:
    """枚举 [start, end] 内、且相对 as_of（默认 end）已收盘的周五标签。"""
    s = normalize_date_str(start_date)
    e = normalize_date_str(end_date)
    if not s or not e:
        return []
    if s > e:
        s, e = e, s
    a = normalize_date_str(as_of) or e
    td_set = {normalize_date_str(x) for x in trade_dates if normalize_date_str(x)}
    if not td_set:
        return []

    start_d = date.fromisoformat(s)
    end_d = date.fromisoformat(e)
    # 向前扩到周一，避免漏掉 start 所在周
    cur = start_d - timedelta(days=start_d.weekday())
    out: List[str] = []
    while cur <= end_d + timedelta(days=7):
        if cur.weekday() == 4:
            fri = cur.isoformat()
            if s <= fri <= e and fri <= a and is_week_closed(fri, a, td_set):
                out.append(fri)
        cur += timedelta(days=1)
    return out


def daily_bars_to_weekly_for_smc(
    daily_bars: Sequence[Dict[str, Any]],
    *,
    through_friday: Optional[str] = None,
    max_bars: int = WEEKLY_LOOKBACK_BARS,
) -> List[Dict[str, Any]]:
    """日线 → SMC 周五标签周线；可选截断到 through_friday 及最近 max_bars 根。"""
    cutoff = normalize_date_str(through_friday) if through_friday else ""
    clipped: List[Dict[str, Any]] = []
    for b in daily_bars or []:
        if not isinstance(b, dict):
            continue
        ds = normalize_date_str(b.get("date") or b.get("trade_date"))
        if not ds:
            continue
        if cutoff and ds > cutoff:
            continue
        clipped.append(b)
    weekly = aggregate_daily_to_weekly(clipped, week_label="friday")
    if through_friday:
        fri = normalize_date_str(through_friday)
        weekly = [w for w in weekly if str(w.get("date") or "")[:10] <= fri]
    mb = max(40, int(max_bars or WEEKLY_LOOKBACK_BARS))
    if len(weekly) > mb:
        weekly = weekly[-mb:]
    return weekly


def last_daily_date_on_or_before(
    daily_bars: Sequence[Dict[str, Any]],
    day: str,
) -> Optional[str]:
    """取日线序列中 <= day 的最近日期。"""
    target = normalize_date_str(day)
    if not target:
        return None
    best: Optional[str] = None
    for b in daily_bars or []:
        ds = normalize_date_str(b.get("date") or b.get("trade_date"))
        if not ds or ds > target:
            continue
        if best is None or ds > best:
            best = ds
    return best


def infer_friday_candidates_from_trade_dates(
    trade_dates: Sequence[str],
) -> List[str]:
    """由交易日推导覆盖区间内的周五标签候选。"""
    fridays = set()
    for t in trade_dates:
        f = friday_label_for_date(t)
        if f:
            fridays.add(f)
    return sorted(fridays)
