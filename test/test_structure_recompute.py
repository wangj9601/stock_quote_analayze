"""结构资金前台重新计算：日/周/月共用截至日清单。"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend_core.recommend.structure_recompute import (
    StructureRecomputeBusy,
    normalize_structure_asof,
    normalize_structure_horizon,
    recompute_structure_ideas,
)


def test_horizon_accepts_daily_weekly_monthly():
    assert normalize_structure_horizon("daily") == "daily"
    assert normalize_structure_horizon("Weekly") == "weekly"
    assert normalize_structure_horizon("monthly") == "monthly"
    with pytest.raises(ValueError):
        normalize_structure_horizon("hourly")


def test_asof_accepts_empty_and_iso_date():
    assert normalize_structure_asof(None) is None
    assert normalize_structure_asof("  ") is None
    assert normalize_structure_asof("2026-12-17") == "2026-12-17"
    with pytest.raises(ValueError):
        normalize_structure_asof("2026/12/17")


def test_recompute_persists_and_reports_weekly_withheld(monkeypatch):
    calls = {}

    def fake_generate(db, asof_date=None, persist=True):
        calls["asof"] = asof_date
        calls["persist"] = persist
        return {
            "asof_date": asof_date or "2026-12-17",
            "ideas": [
                {
                    "idea_key": "rotation_repair",
                    "idea_name": "轮动修复",
                    "items": [{"code": "002815"}],
                    "summary": {"counts": {"executable": 1, "watch": 0}},
                }
            ],
        }

    monkeypatch.setattr(
        "backend_core.recommend.structure_ideas.generate_structure_ideas",
        fake_generate,
    )
    monkeypatch.setattr(
        "backend_core.recommend.structure_store.withhold_structure_horizon",
        lambda db, asof, horizon: "week_not_closed" if horizon == "weekly" else None,
    )

    daily = recompute_structure_ideas(None, asof_date="2026-12-17", horizon="daily")
    assert calls == {"asof": "2026-12-17", "persist": True}
    assert daily["horizon"] == "daily"
    assert daily["withheld"] is None
    assert daily["ideas"][0]["item_count"] == 1

    weekly = recompute_structure_ideas(None, asof_date="2026-12-16", horizon="weekly")
    assert weekly["horizon"] == "weekly"
    assert weekly["asof_date"] == "2026-12-16"
    assert weekly["withheld"] == "week_not_closed"

    monthly = recompute_structure_ideas(None, asof_date="2026-12-17", horizon="monthly")
    assert monthly["horizon"] == "monthly"
    assert monthly["withheld"] is None


def test_recompute_rejects_second_call_while_busy(monkeypatch):
    import backend_core.recommend.structure_recompute as mod

    started = {"n": 0}

    def fake_generate(db, asof_date=None, persist=True):
        started["n"] += 1
        raise AssertionError("busy path should not generate")

    monkeypatch.setattr(
        "backend_core.recommend.structure_ideas.generate_structure_ideas",
        fake_generate,
    )
    assert mod._LOCK.acquire(blocking=False)
    try:
        with pytest.raises(StructureRecomputeBusy):
            recompute_structure_ideas(None, asof_date="2026-12-17", horizon="daily")
    finally:
        mod._LOCK.release()
    assert started["n"] == 0
