"""定时任务调度规则工具测试。"""

from __future__ import annotations

import pytest
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from backend_core.job_manager.schedule_util import (
    build_trigger,
    describe_schedule,
    should_skip_holiday,
    validate_schedule,
)
from types import SimpleNamespace


def _job(**kw):
    base = dict(trigger_type="cron", cron_expr=None, interval_seconds=None)
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.mark.parametrize(
    "tt,cron,interval",
    [
        ("cron", {"hour": "99"}, None),
        ("cron", {"minute": 61}, None),
        ("cron", None, None),
        ("cron", {}, None),
        ("interval", None, 10),
        ("interval", None, None),
        ("bogus", None, None),
    ],
)
def test_invalid_schedule_rejected(tt, cron, interval):
    with pytest.raises(ValueError):
        validate_schedule(tt, cron, interval)


def test_manual_always_valid():
    validate_schedule("manual", None, None)


def test_valid_cron_builds_trigger():
    cron = {"day_of_week": "mon-fri", "hour": "16", "minute": 30}
    validate_schedule("cron", cron, None)
    trig = build_trigger(_job(cron_expr=cron))
    assert isinstance(trig, CronTrigger)


def test_interval_builds_trigger():
    trig = build_trigger(_job(trigger_type="interval", interval_seconds=1800))
    assert isinstance(trig, IntervalTrigger)


def test_manual_trigger_none():
    assert build_trigger(_job(trigger_type="manual")) is None


def test_describe_schedule():
    s = describe_schedule(_job(cron_expr={"day_of_week": "mon-fri", "hour": "16", "minute": 30}))
    assert "16:30" in s and "周一至周五" in s
    assert "30" in describe_schedule(_job(trigger_type="interval", interval_seconds=1800))
    assert describe_schedule(_job(trigger_type="manual")) == "仅手动触发"


def test_skip_holiday_none_false():
    assert should_skip_holiday("NONE") == (False, "")
    assert should_skip_holiday("") == (False, "")
