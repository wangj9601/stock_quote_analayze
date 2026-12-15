# -*- coding: utf-8 -*-
"""CSB 策略优化（评分修正、浮盈延展、硬门、大盘滤波、报告总结）与回测工作流节点测试。"""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from backend_core.data_collectors.workflow.adapters import (
    _resolve_csb_backtest_window,
    exec_csb_backtest_cn,
)
from backend_core.data_collectors.workflow.context import WorkflowContext
from backend_core.data_collectors.workflow.node_registry import get_node
from backend_core.strategies.csb.backtest_factor_report import (
    build_backtest_analysis_report,
    build_exit_reason_breakdown,
    build_period_breakdown,
)
from backend_core.strategies.csb.backtest_pdf import build_csb_backtest_html
from backend_core.strategies.csb.backtest_runner import apply_csb_market_board_filters
from backend_core.strategies.csb.config import CSB_LPS, CSB_PROBE, get_default_csb_config
from backend_core.strategies.csb.defense_exit import evaluate_structure_exit_rules
from backend_core.strategies.csb.entry_detector import confirm_lps
from backend_core.strategies.csb.setup_detector import detect_setup
from backend_core.strategies.csb.strategy_engine import compute_score_detail


def test_probe_and_lps_shrinkage_vol_bonus_higher_when_quieter():
    cfg = get_default_csb_config()
    base = {
        "channel": {"squeeze_days": 20, "squeeze_pct": 0.02},
        "touch_count": 4,
        "dry_vol": {"dry_ok": True},
        "turnover_ok": True,
        "spring_ok": False,
    }
    quiet_probe = compute_score_detail({**base, "signal_type": CSB_PROBE, "vol_ratio_5_20": 0.30}, cfg)
    noisy_probe = compute_score_detail({**base, "signal_type": CSB_PROBE, "vol_ratio_5_20": 0.75}, cfg)
    assert quiet_probe["parts"]["vol_expand"]["score"] > noisy_probe["parts"]["vol_expand"]["score"]
    assert quiet_probe["total"] > noisy_probe["total"]

    quiet_lps = compute_score_detail({**base, "signal_type": CSB_LPS, "lps_vol_ratio": 0.35}, cfg)
    noisy_lps = compute_score_detail({**base, "signal_type": CSB_LPS, "lps_vol_ratio": 0.78}, cfg)
    assert quiet_lps["parts"]["vol_expand"]["score"] > noisy_lps["parts"]["vol_expand"]["score"]

    # confirm_lps 产出 lps_vol_ratio
    lps_res = confirm_lps(
        {"open": 10.1, "high": 10.6, "low": 10.05, "close": 10.5, "volume": 400},
        {"open": 10.0, "high": 10.8, "low": 9.9, "close": 10.7, "volume": 1000},
        channel_upper=10.0,
        config=cfg,
    )
    assert lps_res["entry_signal"] is True
    assert lps_res["lps_vol_ratio"] == 0.4


def test_structure_exit_extends_horizon_when_profitable_and_stops_when_flat():
    cfg = get_default_csb_config()
    cfg["defense"]["extend_horizon_days"] = 6
    cfg["defense"]["extend_min_gain"] = 0.03
    cfg["defense"]["trail_arm_gain"] = 0.08

    # 6 根可交易 K 线，基础观察期 base_horizon_days=3
    # 场景 1：第 3 根收盘浮盈 +4%（>= 3%），延展到第 6 根继续吃利润
    bars_up = [
        {"date": f"2026-11-{i + 1:02d}", "open": 10.0 + i * 0.12, "high": 10.1 + i * 0.15, "low": 9.95 + i * 0.1, "close": 10.1 + i * 0.15, "volume": 100, "turnover_rate": 1.0}
        for i in range(6)
    ]
    res_ext = evaluate_structure_exit_rules(
        entry_price=10.0,
        entry_low=9.5,
        channel_upper=10.2,
        bars_after_entry=bars_up,
        signal_date="2026-10-31",
        config=cfg,
        signal_type=CSB_PROBE,
        min_hold_bars=1,
        base_horizon_days=3,
    )
    assert res_ext["extended"] is True
    assert res_ext["exit_date"] == "2026-11-06"

    # 场景 2：第 3 根收盘仅 +1%（< 3%），按基础观察期到期平仓
    bars_flat = [
        {"date": f"2026-11-{i + 1:02d}", "open": 10.0, "high": 10.15, "low": 9.9, "close": 10.1, "volume": 100, "turnover_rate": 1.0}
        for i in range(6)
    ]
    res_flat = evaluate_structure_exit_rules(
        entry_price=10.0,
        entry_low=9.5,
        channel_upper=10.2,
        bars_after_entry=bars_flat,
        signal_date="2026-10-31",
        config=cfg,
        signal_type=CSB_PROBE,
        min_hold_bars=1,
        base_horizon_days=3,
    )
    assert res_flat["extended"] is False
    assert res_flat["exit_reason"] == "horizon_end"
    assert res_flat["exit_date"] == "2026-11-03"


def test_setup_optional_hard_gates_width_and_max_touches():
    cfg = get_default_csb_config()
    cfg["channel"]["min_squeeze_pct"] = 0.015
    cfg["channel"]["min_channel_width_pct"] = 0.02
    cfg["channel"]["max_touches"] = 5
    bars = [
        {
            "date": (date(2025, 1, 1) + timedelta(days=i)).isoformat(),
            "open": 10.0,
            "high": 10.1,
            "low": 9.9,
            "close": 10.0,
            "volume": 100 if i < 250 else 40,
            "turnover_rate": 1.5,
        }
        for i in range(260)
    ]
    # 通道极窄（upper=10.05, lower=9.95 -> 宽 1% < 2%），被 width_ok 拦下
    narrow_ch = {
        "ok": True,
        "squeeze_ok": True,
        "squeeze_pct": 0.01,
        "squeeze_days": 20,
        "upper": 10.05,
        "lower": 9.95,
    }
    res = detect_setup(bars, cfg, channel=narrow_ch)
    assert res["setup_ok"] is False
    assert res["squeeze_min_ok"] is False
    assert res["width_ok"] is False


def test_market_board_filter_hard_drop_vs_soft_tag():
    sigs = [
        {"code": "000001", "score": 90, "board_name": "银行"},
        {"code": "000002", "score": 85, "board_name": "银行"},
    ]
    assert apply_csb_market_board_filters(sigs, index_above_ma20=False, drop_on_weak_market=True) == []
    tagged = apply_csb_market_board_filters(sigs, index_above_ma20=False, drop_on_weak_market=False)
    assert len(tagged) == 2
    assert all(s["market_filter_blocked"] is True for s in tagged)


def test_backtest_analysis_report_and_pdf_render():
    details = [
        {"signal_date": "2026-01-10", "signal_type": CSB_PROBE, "score": 85, "pnl_pct": -4.0, "max_gain_pct": 1.2, "hit_target": False, "exit_reason": "channel_fail", "bars_held": 5},
        {"signal_date": "2026-02-15", "signal_type": CSB_PROBE, "score": 88, "pnl_pct": -5.5, "max_gain_pct": 0.8, "hit_target": False, "exit_reason": "baseline_stop", "bars_held": 4},
        {"signal_date": "2026-04-12", "signal_type": CSB_PROBE, "score": 78, "pnl_pct": 6.2, "max_gain_pct": 8.0, "hit_target": True, "exit_reason": "horizon_end", "bars_held": 10},
    ]
    periods = build_period_breakdown(details)
    assert [q["quarter"] for q in periods["by_quarter"]] == ["2026-Q1", "2026-Q2"]
    exits = build_exit_reason_breakdown(details)
    assert exits[0]["total"] == 1

    summary = {"start_date": "2026-01-01", "end_date": "2026-06-30"}
    report = build_backtest_analysis_report(summary, details)
    assert report["overall_grade"] == "样本不足"
    assert "2026-01-01" in report["conclusion"]
    assert any("结构失效" in x for x in report["issues"])
    assert any("BREAKOUT" in x for x in report["issues"])
    assert len(report["suggestions"]) >= 2

    html_doc = build_csb_backtest_html(
        {"name": "测试报告", "config": summary, "summary": {**summary, "analysis_report": report}}
    )
    assert "回测总结与优化建议" in html_doc
    assert "优化建议" in html_doc


def test_workflow_node_window_resolution_and_execution():
    ref = date(2026, 12, 15)
    assert _resolve_csb_backtest_window(period_mode="year", year=2025, today=ref) == ("2025-01-01", "2025-12-31", "2025年")
    assert _resolve_csb_backtest_window(period_mode="year", year=2026, today=ref) == ("2026-01-01", "2026-12-15", "2026年")
    assert _resolve_csb_backtest_window(period_mode="range", start_date="2026-03-01", end_date="2026-06-30", today=ref) == ("2026-03-01", "2026-06-30", "2026-03-01~2026-06-30")

    node = get_node("csb_backtest_cn")
    assert node is not None
    assert node.category == "strategy"

    fake_summary = {
        "total_signals": 12,
        "hit_rate": 0.4167,
        "win_rate": 0.5833,
        "avg_pnl_pct": 1.85,
        "bad_rate": 0.25,
        "analysis_report": {
            "overall_grade": "样本不足",
            "conclusion": "测试总结",
            "suggestions": [{"priority": "P1", "title": "扩大样本", "reason": "r", "action": "a"}],
        },
    }
    ctx = WorkflowContext(
        run_id="run-1",
        workflow_id=1,
        trigger_source="manual",
        params={},
        node_params={"period_mode": "year", "year": 2025, "exit_mode": "structure_exit"},
    )
    with (
        patch("backend_api.database.SessionLocal", return_value=MagicMock()),
        patch("backend_core.strategies.csb.backtest_storage.create_task", return_value="task-csb-001") as m_create,
        patch("backend_core.strategies.csb.backtest_storage.update_task_progress"),
        patch("backend_core.strategies.csb.backtest_storage.complete_task") as m_complete,
        patch("backend_core.strategies.csb.backtest_runner.run_csb_backtest", return_value={"summary": fake_summary, "details": []}) as m_run,
    ):
        res = exec_csb_backtest_cn(ctx)
    assert res.success is True
    assert res.data["task_id"] == "task-csb-001"
    assert res.data["start_date"] == "2025-01-01"
    assert res.data["end_date"] == "2025-12-31"
    assert res.data["conclusion"] == "测试总结"
    m_create.assert_called_once()
    m_run.assert_called_once()
    m_complete.assert_called_once()


def test_default_backtest_baseline_and_long_range_index_ma20_query():
    from backend_core.strategies.csb.backtest_runner import _index_above_ma20_map
    from backend_core.strategies.csb.config import CSBConfigManager

    cfg = get_default_csb_config()
    bt = cfg["backtest"]
    assert bt["min_touch_count"] == 4
    assert bt["max_touch_count"] == 5
    assert bt["min_channel_width_pct"] == 0.02
    assert bt["max_signals_per_board"] == 3

    mgr = CSBConfigManager()
    upgraded = mgr._apply_v2_runtime(
        {"backtest": {"min_touch_count": 0, "max_touch_count": 0, "min_channel_width_pct": None, "max_signals_per_board": 8}}
    )
    assert upgraded["backtest"]["min_touch_count"] == 4
    assert upgraded["backtest"]["max_touch_count"] == 5
    assert upgraded["backtest"]["min_channel_width_pct"] == 0.02
    assert upgraded["backtest"]["max_signals_per_board"] == 3

    # 验证 _index_above_ma20_map 不再使用 LIMIT 400，按 start_buf..end 覆盖 3 年长区间
    captured = {}

    class _FakeDB:
        def execute(self, stmt, params):
            captured["sql"] = str(stmt)
            captured["params"] = dict(params)
            m = MagicMock()
            m.fetchall.return_value = []
            return m

    _index_above_ma20_map(_FakeDB(), ["2023-12-15", "2026-12-15"])
    assert "LIMIT" not in captured["sql"].upper()
    assert captured["params"]["start_buf"] == "2023-10-16"
    assert captured["params"]["end"] == "2026-12-15"
