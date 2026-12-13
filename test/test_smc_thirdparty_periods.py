# -*- coding: utf-8 -*-
"""第三方 SMC 周线、月线聚合参数。不依赖 smartmoneyconcepts，不写库。"""

from __future__ import annotations

from datetime import date, timedelta

from backend_core.analysis.smc_events.thirdparty_smc import resample_bars_for_period


def _daily_bars(n_calendar: int = 900):
    start = date(2023, 1, 3)
    out = []
    price = 10.0
    for i in range(n_calendar):
        day = start + timedelta(days=i)
        if day.weekday() >= 5:
            continue
        price += 0.02
        out.append(
            {
                "date": day.isoformat(),
                "open": round(price, 4),
                "high": round(price + 0.3, 4),
                "low": round(price - 0.2, 4),
                "close": round(price, 4),
                "volume": 1000.0,
            }
        )
    return out


def test_weekly_and_monthly_resample_accept_asof():
    daily = _daily_bars()
    asof = daily[-1]["date"]

    weekly = resample_bars_for_period(daily, "weekly", asof, 80)
    monthly = resample_bars_for_period(daily, "monthly", asof, 60)

    assert len(weekly) >= 30
    assert len(weekly) <= 80
    assert all(date.fromisoformat(b["date"]).weekday() == 4 for b in weekly)
    assert weekly[-1]["date"] <= asof

    assert len(monthly) >= 12
    assert len(monthly) <= 60
    assert monthly[-1]["date"] <= asof
    assert monthly[0]["date"] < monthly[-1]["date"]
