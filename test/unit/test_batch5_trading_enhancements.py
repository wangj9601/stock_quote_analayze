# -*- coding: utf-8 -*-
"""
Batch 5 实战能力增强与 AI 投研闭环单元测试：
1. 盘中预警守护：双云防重开关默认关闭、交易时段判定、触价人工建议文案、冷却期去重与失败重试；
2. 现行披露口径北向成交标准化（不含虚构净流入、含 2024-08-19 现行口径说明）；
3. AI 助手新注册工具（get_my_portfolio_and_observe 与 propose_trade_plan 确认卡）；
4. 用户站全局 `/` 股票搜索快捷键存在性校验。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from backend_api.agent.tools import build_default_registry
from backend_api.database import SessionLocal
from backend_core.data_collectors.akshare.northbound_turnover import (
    NORTHBOUND_DISCLOSURE_NOTE,
    normalize_northbound_turnover_rows,
)
from backend_core.services.intraday_alert_guard import (
    IntradayAlertCooldown,
    evaluate_price_alerts,
    is_a_share_trading_time,
    is_intraday_alert_enabled,
    send_alert_with_retry,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_intraday_alert_guard_rules_cooldown_and_retry(monkeypatch):
    """验证盘中预警默认关闭、交易时段过滤、触价人工建议文案、冷却期与重试。"""
    monkeypatch.delenv("ENABLE_INTRADAY_ALERT", raising=False)
    assert is_intraday_alert_enabled() is False
    monkeypatch.setenv("ENABLE_INTRADAY_ALERT", "true")
    assert is_intraday_alert_enabled() is True

    # 2027-01-04 为周一，2027-01-02 为周六
    assert is_a_share_trading_time(datetime(2027, 1, 4, 10, 15)) is True
    assert is_a_share_trading_time(datetime(2027, 1, 4, 12, 0)) is False
    assert is_a_share_trading_time(datetime(2027, 1, 4, 14, 30)) is True
    assert is_a_share_trading_time(datetime(2027, 1, 4, 15, 5)) is False
    assert is_a_share_trading_time(datetime(2027, 1, 2, 10, 15)) is False

    items = [
        {"user_id": 1, "code": "600519", "name": "贵州茅台", "stop_price": 1500.0, "target_price": 1700.0},
        {"user_id": 1, "code": "300750", "name": "宁德时代", "signal_snapshot_json": {"target_price": 220.0}},
    ]
    quotes = {
        "600519": {"current_price": 1495.0},
        "300750": {"current_price": 225.5},
    }
    alerts = evaluate_price_alerts(items, quotes)
    assert len(alerts) == 2
    assert alerts[0].alert_type == "stop_loss"
    assert "不自动下单" in alerts[0].message
    assert alerts[1].alert_type == "take_profit"
    assert "不自动下单" in alerts[1].message

    cd = IntradayAlertCooldown(cooldown_seconds=1800)
    assert cd.should_send(alerts[0], now_ts=1000.0) is True
    assert cd.should_send(alerts[0], now_ts=1500.0) is False
    assert cd.should_send(alerts[0], now_ts=3000.0) is True

    attempts = {"n": 0}

    def _flaky_sender(_alert):
        attempts["n"] += 1
        return attempts["n"] >= 2

    assert send_alert_with_retry(_flaky_sender, alerts[0], max_retries=2, retry_delay_sec=0.0) is True
    assert attempts["n"] == 2


def test_northbound_turnover_normalization_follows_post_2024_08_19_rules():
    """现行北向口径仅包含成交总额/笔数与口径说明，不包含已停更的日度净流入。"""
    rows = normalize_northbound_turnover_rows(
        [{"日期": "2026-12-31", "通道": "沪股通", "成交总额": "856.42", "成交笔数": "123456"}]
    )
    assert len(rows) == 1
    assert rows[0]["trade_date"] == "2026-12-31"
    assert rows[0]["turnover"] == 856.42
    assert rows[0]["trade_count"] == 123456
    assert rows[0]["disclosure_note"] == NORTHBOUND_DISCLOSURE_NOTE
    assert "net_inflow" not in rows[0]


def test_agent_registry_includes_batch5_portfolio_and_plan_tools():
    """AI 投研助手注册表包含持仓观察查询与交易计划确认卡工具，且计划卡不直接写库。"""
    reg = build_default_registry()
    t_port = reg.get("get_my_portfolio_and_observe")
    t_plan = reg.get("propose_trade_plan")
    assert t_port is not None and t_port.is_write is False
    assert t_plan is not None and t_plan.is_write is True

    db = SessionLocal()
    try:
        res_port = t_port.handler({"limit": 5}, db, 1)
        assert "open_positions" in res_port and "observe_stocks" in res_port

        res_plan = t_plan.handler(
            {"code": "600519", "entry_zone": "1500-1520", "stop_price": 1460, "target_price": 1650, "logic": "趋势回踩"},
            db,
            1,
        )
        assert res_plan.get("pending_confirmation") is True
        assert res_plan.get("action_type") == "propose_trade_plan"
        assert "绝不自动下单" in res_plan.get("note", "")
    finally:
        db.close()


def test_header_js_has_global_search_slash_hotkey():
    """验证用户站 header.js 已注册全局 `/` 股票搜索与 1/2/3/4 周期快捷键，以及策略多选共振。"""
    header_js = (PROJECT_ROOT / "frontend" / "components" / "header.js").read_text(encoding="utf-8")
    header_html = (PROJECT_ROOT / "frontend" / "components" / "header.html").read_text(encoding="utf-8")
    assert "__opsGlobalSearchHotkeyBound" in header_js
    assert "openStockSearchModal();" in header_js
    assert "PERIOD_KEY_MAP" in header_js
    assert "opsOverlayMultiToggle" in header_html
    assert "toggleMulti" in header_js


def test_admin_ops_overview_and_legacy_cleanup():
    """验证管理端 Dashboard 已切至系统运维概览首屏，且 8 个废弃文件已清理。"""
    dash_vue = (PROJECT_ROOT / "admin" / "src" / "views" / "DashboardView.vue").read_text(encoding="utf-8")
    ops_vue = (PROJECT_ROOT / "admin" / "src" / "components" / "OpsOverviewPanel.vue").read_text(encoding="utf-8")
    assert "OpsOverviewPanel" in dash_vue
    assert "ref('ops-overview')" in dash_vue
    assert "/api/admin/async-tasks" in ops_vue

    for rel in (
        "admin/datacollect.html",
        "admin/pvfrs-strategy.html",
        "admin/js/pvfrs-admin.js",
        "admin/src/views/DataCollectView.vue.backup",
        "admin/src/views/DataCollectView_temp.vue",
        "admin/src/views/AnnouncementsView.vue",
        "admin/src/views/ContentView.vue",
        "admin/src/views/TripleVolumeObserveView.vue",
    ):
        assert not (PROJECT_ROOT / rel).exists(), f"废弃文件仍存在: {rel}"
