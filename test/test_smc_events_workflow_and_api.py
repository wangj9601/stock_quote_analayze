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


def test_smc_events_list_returns_up_to_3_active_obs_and_open_fvgs():
    db = _make_sqlite_session()
    upsert_smc_events(
        db,
        [
            {
                "code": "605289",
                "name": "罗曼股份",
                "market_type": "CN",
                "period": "monthly",
                "trade_date": "2026-10-30",
                "event_type": "bos",
                "direction": "bearish",
                "event_key": "structure_shift_unconfirmed",
                "event_key_label": "结构位移未确认",
                "level": 77.94,
                "close": 57.92,
                "price_adjust": "qfq",
                "active_ob_count": 4,
                "open_fvg_count": 4,
                "nearest_ob_direction": "bearish",
                "nearest_ob_low": 55.0,
                "nearest_ob_high": 60.0,
                "nearest_fvg_direction": "bullish",
                "nearest_fvg_low": 57.34,
                "nearest_fvg_high": 66.81,
                "detail": {
                    "order_blocks": [
                        {"direction": "bearish", "low": 120.0, "high": 130.0, "status": "active", "bar_date": "2026-01-30"},
                        {"direction": "bullish", "low": 40.0, "high": 45.0, "status": "mitigated", "bar_date": "2026-02-28"},
                        {"direction": "bearish", "low": 80.81, "high": 117.49, "status": "active", "bar_date": "2026-03-31"},
                        {"direction": "bullish", "low": 55.0, "high": 60.0, "status": "active", "bar_date": "2026-04-30"},
                        {"direction": "bearish", "low": 33.36, "high": 50.0, "status": "active", "bar_date": "2026-05-29"},
                    ],
                    "fvgs": [
                        {"direction": "bearish", "low": 90.0, "high": 95.0, "status": "open", "end_date": "2026-01-30"},
                        {"direction": "bullish", "low": 57.34, "high": 66.81, "status": "open", "end_date": "2026-04-30"},
                        {"direction": "bearish", "low": 22.95, "high": 24.47, "status": "partial", "end_date": "2026-02-28"},
                        {"direction": "bullish", "low": 50.0, "high": 52.0, "status": "filled", "end_date": "2026-03-31"},
                        {"direction": "bullish", "low": 45.0, "high": 48.0, "status": "open", "end_date": "2026-05-29"},
                    ],
                },
            },
            {
                "code": "600000",
                "name": "回退样例",
                "market_type": "CN",
                "period": "monthly",
                "trade_date": "2026-10-30",
                "event_type": "bos",
                "direction": "bullish",
                "event_key": "bos_bullish",
                "close": 10.0,
                "price_adjust": "qfq",
                "active_ob_count": 1,
                "open_fvg_count": 1,
                "nearest_ob_direction": "bullish",
                "nearest_ob_low": 9.2,
                "nearest_ob_high": 9.6,
                "nearest_fvg_direction": "bearish",
                "nearest_fvg_low": 10.5,
                "nearest_fvg_high": 11.0,
                "detail": {},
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
        resp = client.get("/api/admin/smc-events?period=monthly&trade_date=2026-10-30")
        assert resp.status_code == 200
        items = {it["code"]: it for it in resp.json()["data"]["items"]}

        it1 = items["605289"]
        # 过滤掉 mitigated，按距 close=57.92 由近到远排序并截断为最多 3 个
        assert len(it1["active_obs"]) == 3
        assert [(z["low"], z["high"]) for z in it1["active_obs"]] == [
            (55.0, 60.0),      # 带内距离 0
            (33.36, 50.0),     # 距离 7.92
            (80.81, 117.49),   # 距离 22.89
        ]

        # 过滤掉 filled，保留 open/partial，按距离由近到远最多 3 个
        assert len(it1["open_fvgs"]) == 3
        assert [(z["low"], z["high"]) for z in it1["open_fvgs"]] == [
            (57.34, 66.81),    # 带内距离 0
            (45.0, 48.0),      # 距离 9.92
            (90.0, 95.0),      # 距离 32.08
        ]

        # detail 为空时自动回退到 nearest_ob_* / nearest_fvg_*
        it2 = items["600000"]
        assert len(it2["active_obs"]) == 1
        assert it2["active_obs"][0]["low"] == 9.2
        assert len(it2["open_fvgs"]) == 1
        assert it2["open_fvgs"][0]["low"] == 10.5
    finally:
        db.close()


def test_smc_events_watchlist_market_type_filter():
    from sqlalchemy import text

    db = _make_sqlite_session()
    db.execute(
        text(
            """
            CREATE TABLE watchlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                stock_code VARCHAR(32)
            )
            """
        )
    )
    db.execute(
        text(
            "INSERT INTO watchlist (user_id, stock_code) VALUES "
            "(1, 'SH600519'), (2, '600519'), (1, '00700.HK')"
        )
    )
    upsert_smc_events(
        db,
        [
            {
                "code": "600519",
                "name": "贵州茅台",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2026-12-28",
                "event_type": "choch",
                "direction": "bullish",
                "event_key": "choch_bullish",
                "close": 1540.0,
                "price_adjust": "qfq",
            },
            {
                "code": "000001",
                "name": "平安银行",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2026-12-28",
                "event_type": "bos",
                "direction": "bearish",
                "event_key": "bos_bearish",
                "close": 10.5,
                "price_adjust": "qfq",
            },
            {
                "code": "00700",
                "name": "腾讯控股",
                "market_type": "HK",
                "period": "daily",
                "trade_date": "2026-12-28",
                "event_type": "bos",
                "direction": "bullish",
                "event_key": "bos_bullish",
                "close": 410.0,
                "price_adjust": "qfq",
            },
            {
                "code": "600519",
                "name": "同名指数占位",
                "market_type": "CN_IDX",
                "period": "daily",
                "trade_date": "2026-12-28",
                "event_type": "bos",
                "direction": "bearish",
                "event_key": "bos_bearish",
                "close": 3000.0,
                "price_adjust": "none",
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
        r_list = client.get("/api/admin/smc-events?market_type=WATCHLIST&period=daily")
        assert r_list.status_code == 200
        data = r_list.json()["data"]
        assert data["total"] == 2
        assert {it["code"] for it in data["items"]} == {"600519", "00700"}
        assert {it["market_type"] for it in data["items"]} == {"CN", "HK"}
        assert data["summary"]["total"] == 2
        assert data["summary"]["bullish"] == 2

        r_dates = client.get("/api/admin/smc-events/dates?market_type=WATCHLIST&period=daily")
        assert r_dates.status_code == 200
        dates = r_dates.json()["data"]["items"]
        assert len(dates) == 1
        assert dates[0]["trade_date"] == "2026-12-28"
        assert dates[0]["total"] == 2

        r_csv = client.get("/api/admin/smc-events/export?market_type=WATCHLIST&period=daily")
        assert r_csv.status_code == 200
        assert "600519" in r_csv.text
        assert "00700" in r_csv.text
        assert "000001" not in r_csv.text
        assert "同名指数占位" not in r_csv.text

        # 清空自选股后，安全返回空列表和空日期
        db.execute(text("DELETE FROM watchlist"))
        db.commit()
        r_empty = client.get("/api/admin/smc-events?market_type=WATCHLIST&period=daily")
        assert r_empty.status_code == 200
        assert r_empty.json()["data"]["total"] == 0
        assert r_empty.json()["data"]["items"] == []
        r_empty_dates = client.get("/api/admin/smc-events/dates?market_type=WATCHLIST&period=daily")
        assert r_empty_dates.status_code == 200
        assert r_empty_dates.json()["data"]["items"] == []
    finally:
        db.close()
