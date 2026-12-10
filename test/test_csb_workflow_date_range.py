# -*- coding: utf-8 -*-
"""CSB 工作流节点：支持单日/区间预计算参数。"""

from __future__ import annotations

from unittest.mock import patch

from backend_core.data_collectors.workflow.adapters import exec_csb_cn
from backend_core.data_collectors.workflow.context import WorkflowContext
from backend_core.data_collectors.workflow.engine import _bypass_holiday_skip
from backend_core.data_collectors.workflow.node_registry import get_node
from backend_core.strategies.csb import scheduled_precompute as sp


def test_csb_node_registered_with_date_range_schema():
    node = get_node("csb_signals_cn")
    assert node is not None
    props = (node.param_schema or {}).get("properties") or {}
    assert "trade_date" in props
    assert "start_date" in props
    assert "end_date" in props
    assert "purge_first" in props
    assert "force" in props


def test_bypass_holiday_skip_when_node_has_start_end_dates():
    class _N:
        params = {"start_date": "2026-11-27", "end_date": "2026-12-03"}

    assert _bypass_holiday_skip([_N()], None) is True
    assert _bypass_holiday_skip([], {}) is False


def test_scheduled_csb_range_runs_each_trading_day(monkeypatch):
    calls = []

    monkeypatch.setattr(
        sp,
        "list_precompute_config_ids",
        lambda db: [1],
    )
    monkeypatch.setattr(
        "backend_api.database.SessionLocal",
        lambda: type("DB", (), {"close": lambda self: None})(),
    )
    monkeypatch.setattr(
        "backend_core.strategies.csb.backtest_runner._trading_dates",
        lambda db, start, end: ["2026-12-01", "2026-12-02", "2026-12-03"],
    )

    def _run(cid, *, trade_date=None, limit=None):
        calls.append({"cid": cid, "trade_date": trade_date})
        return {
            "success": True,
            "config_id": cid,
            "trade_date": trade_date,
            "hits": 0,
            "setup_written": 5,
            "written": 5,
        }

    monkeypatch.setattr(sp, "run_csb_precompute_for_config", _run)
    purged = []

    def _purge(db, *, config_id, start_date, end_date):
        purged.append((config_id, start_date, end_date))
        return 1

    monkeypatch.setattr(
        "backend_core.strategies.csb.trace_store.delete_trace_for_config_in_range",
        _purge,
    )

    out = sp.scheduled_csb_signals_cn(
        start_date="2026-12-01",
        end_date="2026-12-03",
        purge_first=True,
    )
    assert out.get("success") is True
    assert [c["trade_date"] for c in calls] == [
        "2026-12-01",
        "2026-12-02",
        "2026-12-03",
    ]
    assert purged == [(1, "2026-12-01", "2026-12-03")]


def test_exec_csb_cn_passes_date_range_from_node_params():
    ctx = WorkflowContext(
        run_id="r1",
        workflow_id=1,
        trigger_source="manual",
        node_params={
            "start_date": "2026-11-27",
            "end_date": "2026-12-03",
            "purge_first": True,
        },
    )
    with patch(
        "backend_core.strategies.csb.scheduled_precompute.scheduled_csb_signals_cn"
    ) as mock_sched:
        mock_sched.return_value = {
            "success": True,
            "results": [
                {
                    "success": True,
                    "hits": 0,
                    "setup_written": 8,
                    "written": 8,
                }
            ],
        }
        res = exec_csb_cn(ctx)
    assert res.success is True
    assert res.skipped is False
    kwargs = mock_sched.call_args.kwargs
    assert kwargs.get("start_date") == "2026-11-27"
    assert kwargs.get("end_date") == "2026-12-03"
    assert kwargs.get("purge_first") is True
