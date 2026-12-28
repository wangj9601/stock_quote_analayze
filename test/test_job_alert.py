"""失败/超时告警测试（注入假发送器）。"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend_core.job_manager import alert
from backend_core.models.scheduled_job import ScheduledJob, ScheduledJobRun, create_tables


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    create_tables(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


def _pair(db, status="failed", run_id="r1", **job_kw):
    base = dict(job_key="j", name="测试任务", owner_node="core-scheduler",
                alert_enabled=True, alert_channels=["wechat", "email"],
                alert_config={"wechat_users": ["u1"], "emails": ["a@x.com"]})
    base.update(job_kw)
    job = ScheduledJob(**base)
    db.add(job)
    db.commit()
    run = ScheduledJobRun(run_id=run_id, job_id=job.id, job_key="j", job_name="测试任务",
                          owner_node="core-scheduler", trigger_source="cron", status=status,
                          error_message="boom", log_tail="trace line", duration_ms=1500)
    db.add(run)
    db.commit()
    return run, job


class Rec:
    def __init__(self, ok=True):
        self.calls, self.ok = [], ok

    def wechat(self, users, text):
        self.calls.append(("wechat", users, text))
        if not self.ok:
            raise RuntimeError("down")
        return True

    def email(self, to, subject, html):
        self.calls.append(("email", to, subject, html))
        return True


@pytest.mark.parametrize("status", ["completed", "skipped", "cancelled", "running"])
def test_alert_only_failed_or_timeout(db, status):
    run, job = _pair(db, status)
    r = Rec()
    assert alert.send_failure_alert(db, run, job, wechat=r.wechat, email=r.email) is False
    assert r.calls == []


@pytest.mark.parametrize("status", ["failed", "timeout"])
def test_alert_sent_for_failure(db, status):
    run, job = _pair(db, status)
    r = Rec()
    assert alert.send_failure_alert(db, run, job, wechat=r.wechat, email=r.email) is True
    assert {c[0] for c in r.calls} == {"wechat", "email"}
    assert run.alert_sent is True
    text = r.calls[0][2]
    assert "测试任务" in text and "core-scheduler" in text and "boom" in text


def test_alert_dedup(db):
    run, job = _pair(db)
    r = Rec()
    assert alert.send_failure_alert(db, run, job, wechat=r.wechat, email=r.email) is True
    assert alert.send_failure_alert(db, run, job, wechat=r.wechat, email=r.email) is False
    assert len(r.calls) == 2


def test_alert_disabled(db):
    run, job = _pair(db, alert_enabled=False)
    r = Rec()
    assert alert.send_failure_alert(db, run, job, wechat=r.wechat, email=r.email) is False
    assert r.calls == []


def test_recipient_priority(db, monkeypatch):
    monkeypatch.setenv("JOB_ALERT_WECHAT_USERS", "g1, g2")
    monkeypatch.setenv("JOB_ALERT_EMAILS", "g@x.com")
    _, job = _pair(db)
    assert alert.resolve_recipients(job) == {"wechat_users": ["u1"], "emails": ["a@x.com"]}
    _, job2 = _pair(db, run_id="rk", job_key="k", alert_config={})
    assert alert.resolve_recipients(job2) == {"wechat_users": ["g1", "g2"], "emails": ["g@x.com"]}


def test_alert_channel_failure_does_not_raise(db):
    run, job = _pair(db)
    r = Rec(ok=False)
    # 企微抛错，邮件成功 → 仍视为已告警
    assert alert.send_failure_alert(db, run, job, wechat=r.wechat, email=r.email) is True
    run2, job2 = _pair(db, run_id="r2", job_key="k2", alert_channels=["wechat"])
    assert alert.send_failure_alert(db, run2, job2, wechat=r.wechat, email=r.email) is False
    assert run2.alert_sent is False


def test_test_alert(db):
    _, job = _pair(db)
    r = Rec()
    res = alert.send_test_alert(job, wechat=r.wechat, email=r.email)
    assert res["wechat"] is True and res["email"] is True
    assert "测试" in r.calls[0][2]
