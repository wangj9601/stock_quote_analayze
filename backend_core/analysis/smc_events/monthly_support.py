# -*- coding: utf-8 -*-
"""SMC 月线事件：已收盘月解析、日→月聚合参数与窗口常量。

口径：
- 月 K 日期 = 该自然月最后一个交易日
- 仅处理已收盘月（as_of 达到该月末交易日；当月未收盘则取上一月）
- 月末若落在 A 股节假日，最后一个交易日收盘即视为该月已收盘
- ``max_bars=60``、``min_swing_bars=DEFAULT_MIN_SWING_BARS//2``
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from backend_core.analysis.market_structure import aggregate_daily_to_monthly
from backend_core.analysis.swing_zigzag import DEFAULT_MIN_SWING_BARS
from backend_core.strategies.gms.week_calendar import normalize_date_str

MONTHLY_LOOKBACK_BARS = 60
MONTHLY_MIN_SWING_BARS = max(1, DEFAULT_MIN_SWING_BARS // 2 or 1)
# 约 60 根月 K + 缓冲（含长假）
MONTHLY_LOOKBACK_CALENDAR_DAYS = 2200


def _as_date(value: Any) -> Optional[date]:
    s = normalize_date_str(value)
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _calendar_month_end(ym: str) -> Optional[date]:
    s = str(ym or "").strip()
    if len(s) < 7:
        return None
    try:
        y = int(s[:4])
        m = int(s[5:7])
    except ValueError:
        return None
    if m == 12:
        return date(y, 12, 31)
    return date(y, m + 1, 1) - timedelta(days=1)


def _holiday_set(holidays: Optional[Iterable[str]]) -> Set[str]:
    out: Set[str] = set()
    for raw in holidays or []:
        ds = normalize_date_str(raw)
        if ds:
            out.add(ds)
    return out


def _has_open_session_after(day: date, month_end: date, holidays: Set[str]) -> bool:
    """day 之后到自然月末是否还有未休市的工作日。节假日与周末都算休市。"""
    cur = day + timedelta(days=1)
    while cur <= month_end:
        if cur.weekday() < 5 and cur.isoformat() not in holidays:
            return True
        cur += timedelta(days=1)
    return False


def month_span_for_month_end(month_end_label: str) -> Tuple[str, str]:
    """返回自然月 [月初首个日历日, 月末交易日标签]。"""
    end_s = normalize_date_str(month_end_label)
    end_d = _as_date(end_s)
    if end_d is None:
        return "", end_s or ""
    start_s = date(end_d.year, end_d.month, 1).isoformat()
    return start_s, end_s


def month_end_labels_from_trade_dates(trade_dates: Sequence[str]) -> Dict[str, str]:
    """YYYY-MM → 该月最后一个交易日。"""
    out: Dict[str, str] = {}
    for raw in trade_dates or []:
        ds = normalize_date_str(raw)
        if not ds or len(ds) < 7:
            continue
        ym = ds[:7]
        prev = out.get(ym)
        if prev is None or ds > prev:
            out[ym] = ds
    return out


def is_month_closed(
    month_end_label: str,
    as_of: str,
    trade_dates: Set[str],
    holidays: Optional[Iterable[str]] = None,
) -> bool:
    """月末标签 L 相对 as_of 是否已收盘。

    - L 必须是 trade_dates 中该月真正的最后交易日
    - as_of 必须达到 L
    - 若 as_of 仍在该自然月内：仅当 as_of==L，且该月剩余日没有还要开市的工作日
      （周末，以及 holidays 中的 A 股节假日，都算休市）
    - 若 as_of 已进入更晚的自然月：视为已收盘
    """
    me = normalize_date_str(month_end_label)
    a = normalize_date_str(as_of)
    if not me or not a or me > a:
        return False
    ym = me[:7]
    for t in trade_dates:
        ts = normalize_date_str(t)
        if ts and ts[:7] == ym and ts > me:
            return False
    if a[:7] > ym:
        return True
    if a[:7] < ym:
        return False
    if a != me:
        return False
    cal_end = _calendar_month_end(ym)
    if cal_end is None:
        return False
    return not _has_open_session_after(date.fromisoformat(a), cal_end, _holiday_set(holidays))


def resolve_smc_monthly_target_month_end(
    as_of: Optional[str],
    trade_dates: Sequence[str],
    holidays: Optional[Iterable[str]] = None,
) -> Optional[str]:
    """解析 SMC 月线目标月末：截至 as_of 的最近已收盘月。"""
    a = normalize_date_str(as_of)
    if not a:
        return None
    td = [normalize_date_str(x) for x in trade_dates if normalize_date_str(x)]
    td_set = set(td)
    if not td_set:
        return None
    labels = month_end_labels_from_trade_dates(td)
    best: Optional[str] = None
    for ym in sorted(labels):
        label = labels[ym]
        if label <= a and is_month_closed(label, a, td_set, holidays):
            best = label
    return best


def list_closed_month_ends_in_range(
    start_date: str,
    end_date: str,
    trade_dates: Sequence[str],
    *,
    as_of: Optional[str] = None,
    holidays: Optional[Iterable[str]] = None,
) -> List[str]:
    """枚举 [start, end] 内、且相对 as_of（默认 end）已收盘的月末交易日标签。"""
    s = normalize_date_str(start_date)
    e = normalize_date_str(end_date)
    if not s or not e:
        return []
    if s > e:
        s, e = e, s
    a = normalize_date_str(as_of) or e
    td = [normalize_date_str(x) for x in trade_dates if normalize_date_str(x)]
    td_set = set(td)
    if not td_set:
        return []
    labels = month_end_labels_from_trade_dates(td)
    out: List[str] = []
    for ym in sorted(labels):
        label = labels[ym]
        if s <= label <= e and label <= a and is_month_closed(label, a, td_set, holidays):
            out.append(label)
    return out


def daily_bars_to_monthly_for_smc(
    daily_bars: Sequence[Dict[str, Any]],
    *,
    through_month_end: Optional[str] = None,
    max_bars: int = MONTHLY_LOOKBACK_BARS,
) -> List[Dict[str, Any]]:
    """日线 → SMC 月末交易日标签月线；可选截断到 through_month_end 及最近 max_bars 根。"""
    cutoff = normalize_date_str(through_month_end) if through_month_end else ""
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
    monthly = aggregate_daily_to_monthly(clipped)
    if through_month_end:
        end = normalize_date_str(through_month_end)
        monthly = [m for m in monthly if str(m.get("date") or "")[:10] <= end]
    mb = max(20, int(max_bars or MONTHLY_LOOKBACK_BARS))
    if len(monthly) > mb:
        monthly = monthly[-mb:]
    return monthly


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
