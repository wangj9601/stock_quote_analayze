# -*- coding: utf-8 -*-
"""管理端 AI 助手监控：apiService.baseURL 已是 /api/admin，页面不得再写完整前缀。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIEW = ROOT / "admin" / "src" / "views" / "AgentMonitorView.vue"


def test_agent_monitor_uses_relative_admin_paths():
    text = VIEW.read_text(encoding="utf-8")
    assert "apiService.get" in text
    assert "'/agent/stats'" in text
    assert "'/agent/logs'" in text
    assert "/api/admin/agent/" not in text
