# -*- coding: utf-8 -*-
"""SMC 结构事件工作流节点（含指定日期单独重跑）与管理端 API 单元测试。"""

from __future__ import annotations

from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend_api.admin.smc_events_admin_routes import _require_admin, router as smc_router
from backend_api.database import get_db
from backend_core.data_collectors.workflow.adapters import (
    exec_smc_events_cn,
    exec_smc_events_monthly_cn,
    exec_smc_events_weekly_cn,
)
from backend_core.data_collectors.workflow.context import WorkflowContext
from backend_core.data_collectors.workflow.engine import _bypass_holiday_skip
from backend_core.data_collectors.workflow.node_registry import get_node
import importlib.util
from pathlib import Path

_batch_path = Path(__file__).resolve().with_name("test_smc_events_batch.py")
_batch_spec = importlib.util.spec_from_file_location("smc_events_batch_helpers", _batch_path)
_batch = importlib.util.module_from_spec(_batch_spec)
assert _batch_spec and _batch_spec.loader
_batch_spec.loader.exec_module(_batch)
_make_sqlite_session = _batch._make_sqlite_session
from backend_core.analysis.smc_events.storage import upsert_smc_events


def test_smc_events_node_registered_with_date_schema():
    node = get_node("smc_events_cn")
    assert node is not None
    assert node.category == "strategy"
    props = node.param_schema.get("properties") or {}
    assert "trade_date" in props
    assert "start_date" in props
    assert "end_date" in props
    assert "force" in props
    weekly = get_node("smc_events_weekly_cn")
    assert weekly is not None
    assert weekly.category == "strategy"
    monthly = get_node("smc_events_monthly_cn")
    assert monthly is not None
    assert monthly.category == "strategy"


def test_workflow_bypass_holiday_skip_when_override_has_date():
    assert _bypass_holiday_skip([], {"trade_date": "2026-11-20"}) is True
    assert _bypass_holiday_skip([], {"start_date": "2026-11-18", "end_date": "2026-11-20"}) is True
    assert _bypass_holiday_skip([], {}) is False


def test_exec_smc_events_cn_skips_holiday_without_explicit_date():
    ctx = WorkflowContext(run_id="r1", workflow_id=1, trigger_source="cron", node_params={})
    with patch(
        "backend_core.data_collectors.workflow.adapters.cn_session_closed_today",
        return_value=True,
    ):
        res = exec_smc_events_cn(ctx)
    assert res.success is True
    assert res.skipped is True
    assert "休市" in res.message


def test_exec_smc_events_cn_bypasses_holiday_with_explicit_trade_date():
    ctx = WorkflowContext(
        run_id="r2",
        workflow_id=1,
        trigger_source="manual",
        node_params={"trade_date": "2026-11-20"},
    )
    fake_out = {
        "ok": True,
        "trade_date": "2026-11-20",
        "screened": 5576,
        "hit_count": 320,
        "saved": 320,
        "deleted_stale": 0,
    }
    with patch(
        "backend_core.data_collectors.workflow.adapters.cn_session_closed_today",
        return_value=True,
    ), patch(
        "backend_core.analysis.smc_events.scheduled_precompute.run_smc_events_precompute",
        return_value=fake_out,
    ) as mock_run:
        res = exec_smc_events_cn(ctx)
    assert res.success is True
    assert res.skipped is False
    mock_run.assert_called_once()
    kwargs = mock_run.call_args.kwargs
    assert kwargs["trade_date"] == "2026-11-20"
    assert kwargs["period"] == "daily"
    assert res.data.get("signal_written") == 320


def test_exec_smc_events_weekly_cn_passes_period_weekly():
    ctx = WorkflowContext(
        run_id="r2w",
        workflow_id=1,
        trigger_source="manual",
        node_params={"trade_date": "2026-11-28"},
    )
    fake_out = {
        "ok": True,
        "trade_date": "2026-11-28",
        "period": "weekly",
        "screened": 100,
        "hit_count": 12,
        "saved": 12,
        "deleted_stale": 0,
    }
    with patch(
        "backend_core.data_collectors.workflow.adapters.cn_session_closed_today",
        return_value=True,
    ), patch(
        "backend_core.analysis.smc_events.scheduled_precompute.run_smc_events_precompute",
        return_value=fake_out,
    ) as mock_run:
        res = exec_smc_events_weekly_cn(ctx)
    assert res.success is True
    assert res.skipped is False
    kwargs = mock_run.call_args.kwargs
    assert kwargs["period"] == "weekly"
    assert kwargs["trade_date"] == "2026-11-28"
    assert res.data.get("period") == "weekly"


def test_exec_smc_events_monthly_cn_passes_period_monthly():
    ctx = WorkflowContext(
        run_id="r2m",
        workflow_id=1,
        trigger_source="manual",
        node_params={"trade_date": "2026-11-28"},
    )
    fake_out = {
        "ok": True,
        "trade_date": "2026-10-31",
        "period": "monthly",
        "screened": 80,
        "hit_count": 5,
        "saved": 5,
        "deleted_stale": 0,
    }
    with patch(
        "backend_core.data_collectors.workflow.adapters.cn_session_closed_today",
        return_value=True,
    ), patch(
        "backend_core.analysis.smc_events.scheduled_precompute.run_smc_events_precompute",
        return_value=fake_out,
    ) as mock_run:
        res = exec_smc_events_monthly_cn(ctx)
    assert res.success is True
    assert res.skipped is False
    kwargs = mock_run.call_args.kwargs
    assert kwargs["period"] == "monthly"
    assert kwargs["trade_date"] == "2026-11-28"
    assert res.data.get("period") == "monthly"


def test_exec_smc_events_cn_skip_count_does_not_skip_node():
    """K 线不足的只数不能让整步被工作流标成跳过。"""
    ctx = WorkflowContext(run_id="r2b", workflow_id=1, trigger_source="cron", node_params={})
    fake_out = {
        "ok": True,
        "trade_date": "2026-11-30",
        "screened": 5400,
        "skipped_count": 120,
        "hit_count": 800,
        "saved": 800,
        "deleted_stale": 0,
    }
    with patch(
        "backend_core.data_collectors.workflow.adapters.cn_session_closed_today",
        return_value=False,
    ), patch(
        "backend_core.analysis.smc_events.scheduled_precompute.run_smc_events_precompute",
        return_value=fake_out,
    ):
        res = exec_smc_events_cn(ctx)
    assert res.success is True
    assert res.skipped is False
    assert "完成" in (res.message or "")


def test_exec_smc_events_cn_supports_date_range():
    ctx = WorkflowContext(
        run_id="r3",
        workflow_id=1,
        trigger_source="manual",
        node_params={"start_date": "2026-11-18", "end_date": "2026-11-20"},
    )
    fake_out = {
        "ok": True,
        "dates": ["2026-11-18", "2026-11-19", "2026-11-20"],
        "hit_count": 900,
        "saved": 900,
    }
    with patch(
        "backend_core.data_collectors.workflow.adapters.cn_session_closed_today",
        return_value=True,
    ), patch(
        "backend_core.analysis.smc_events.scheduled_precompute.run_smc_events_precompute",
        return_value=fake_out,
    ) as mock_run:
        res = exec_smc_events_cn(ctx)
    assert res.success is True
    assert res.skipped is False
    kwargs = mock_run.call_args.kwargs
    assert kwargs["start_date"] == "2026-11-18"
    assert kwargs["end_date"] == "2026-11-20"


def test_smc_events_admin_routes_end_to_end():
    db = _make_sqlite_session()
    upsert_smc_events(
        db,
        [
            {
                "code": "600519",
                "name": "贵州茅台",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2026-11-20",
                "event_type": "choch",
                "direction": "bullish",
                "event_key": "choch_bullish",
                "event_key_label": "看涨性质转换",
                "level": 1520.0,
                "level_date": "2026-11-10",
                "close": 1540.0,
                "excess_pct": 1.316,
                "buffer_mult": 1.005,
                "atr": 25.0,
                "trend": "downtrend",
                "trend_label": "下降趋势",
                "structure_bias": "bearish",
                "structure_bias_label": "看跌",
                "price_adjust": "qfq",
                "active_ob_count": 2,
                "open_fvg_count": 1,
                "smc_summary": "最近结构事件 CHOCH（看涨性质转换）@ 1520.0",
                "detail": {"order_blocks": [{"direction": "bullish", "low": 1480, "high": 1500, "status": "active"}]},
            },
            {
                "code": "000002",
                "name": "ST样例",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2026-11-20",
                "event_type": "bos",
                "direction": "bearish",
                "event_key": "bos_bearish",
                "event_key_label": "看跌结构延续",
                "level": 8.0,
                "level_date": "2026-11-12",
                "close": 7.5,
                "excess_pct": -6.25,
                "price_adjust": "none",
                "active_ob_count": 0,
                "open_fvg_count": 0,
            },
        ],
    )
    db.commit()

    app = FastAPI()
    app.include_router(smc_router)
    app.dependency_overrides[_require_admin] = lambda: object()

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    try:
        r_list = client.get("/api/admin/smc-events")
        assert r_list.status_code == 200
        body = r_list.json()
        assert body["success"] is True
        assert body["data"]["total"] == 2
        assert body["data"]["summary"]["by_event_key"]["choch_bullish"] == 1
        assert body["data"]["summary"]["by_event_key"]["bos_bearish"] == 1

        r_filter = client.get("/api/admin/smc-events?exclude_st=true&event_key=choch_bullish")
        assert r_filter.status_code == 200
        f_data = r_filter.json()["data"]
        assert f_data["total"] == 1
        assert f_data["items"][0]["code"] == "600519"
        eid = f_data["items"][0]["id"]

        r_detail = client.get(f"/api/admin/smc-events/{eid}")
        assert r_detail.status_code == 200
        assert len(r_detail.json()["data"]["detail"]["order_blocks"]) == 1

        r_dates = client.get("/api/admin/smc-events/dates")
        assert r_dates.status_code == 200
        assert r_dates.json()["data"]["items"][0]["trade_date"] == "2026-11-20"

        r_csv = client.get("/api/admin/smc-events/export?exclude_st=true")
        assert r_csv.status_code == 200
        assert "600519" in r_csv.text
        assert "000002" not in r_csv.text

        r_need_code = client.post("/api/admin/smc-events/recompute", json={"full_history": True})
        assert r_need_code.status_code == 400
        assert "代码" in r_need_code.json()["detail"]

        r_too_many = client.post(
            "/api/admin/smc-events/recompute",
            json={
                "full_history": True,
                "market_types": ["CN"],
                "stock_codes": [f"{i:06d}" for i in range(11)],
            },
        )
        assert r_too_many.status_code == 400

        r_missing = client.post(
            "/api/admin/smc-events/recompute",
            json={"full_history": True, "market_type": "CN", "stock_codes": ["600519"]},
        )
        assert r_missing.status_code == 400
        assert "没有可用日线" in r_missing.json()["detail"]
    finally:
        db.close()
