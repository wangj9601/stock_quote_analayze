"""结构资金周/月推荐：未到收盘日不出数。"""

from __future__ import annotations

import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend_core.recommend.structure_store import withhold_structure_horizon


def _patch_calendar(monkeypatch, holidays=()):
    closed = {date.fromisoformat(day) for day in holidays}

    def is_closed(db, market, d):
        return d.weekday() >= 5 or d in closed

    monkeypatch.setattr(
        "backend_api.utils.trading_calendar_utils.is_market_session_closed",
        is_closed,
    )


def test_weekly_withheld_before_friday(monkeypatch):
    _patch_calendar(monkeypatch)
    assert withhold_structure_horizon(None, "2026-12-10", "weekly") == "week_not_closed"
    assert withhold_structure_horizon(None, "2026-12-11", "weekly") is None
    assert withhold_structure_horizon(None, "2026-12-10", "daily") is None


def test_weekly_thursday_counts_when_friday_is_holiday(monkeypatch):
    """周五休市：周四收盘即本周收盘，周推荐要出数；周三仍不出。"""
    _patch_calendar(monkeypatch, holidays=("2024-05-10",))
    assert withhold_structure_horizon(None, "2024-05-08", "weekly") == "week_not_closed"
    assert withhold_structure_horizon(None, "2024-05-09", "weekly") is None


def test_weekly_wednesday_counts_when_thu_and_fri_are_holidays(monkeypatch):
    _patch_calendar(monkeypatch, holidays=("2024-05-09", "2024-05-10"))
    assert withhold_structure_horizon(None, "2024-05-08", "weekly") is None
    assert withhold_structure_horizon(None, "2024-05-07", "weekly") == "week_not_closed"


def test_weekly_year_boundary_friday_holiday(monkeypatch):
    """2026-12-31 周四，2027-01-01 周五休市，跨年仍算本周已收盘。"""
    _patch_calendar(monkeypatch, holidays=("2027-01-01",))
    assert withhold_structure_horizon(None, "2026-12-31", "weekly") is None
    assert withhold_structure_horizon(None, "2026-12-30", "weekly") == "week_not_closed"


def test_monthly_withheld_before_month_end(monkeypatch):
    _patch_calendar(monkeypatch)
    assert withhold_structure_horizon(None, "2026-12-10", "monthly") == "month_not_closed"
    assert withhold_structure_horizon(None, "2026-12-31", "monthly") is None
