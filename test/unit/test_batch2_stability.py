# -*- coding: utf-8 -*-
"""
Batch 2 稳定性与工程卫生单测：
1. PushScheduler 短生命周期 push_service_factory 每次调用独立创建并关闭 Session（无常驻长会话）；
2. PushScheduler 仍向后兼容旧版直接传 push_service 实例；
3. check_slow_queries_and_indexes.py 安全守卫仅允许单条 CREATE [UNIQUE] INDEX CONCURRENTLY；
4. 前端假数据清理、admin/package.json 异常自引用清理、以及 PDF 导出依赖字体 NotoSansSC-Subset.ttf 完好保留。
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend_core.scheduler.push_scheduler import PushScheduler
from scripts.db.check_slow_queries_and_indexes import run_concurrent_index_ddl

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_push_scheduler_uses_short_lived_factory_per_job():
    """每次读取推送时间或执行推送任务，都必须独立进入并退出上下文，确保 DB Session 释放。"""
    events = []

    class _FakeConfigService:
        def get_all_distinct_push_times(self):
            events.append("read_times")
            return ["09:30", "15:30"]

    class _FakePushService:
        def __init__(self):
            self.config_service = _FakeConfigService()

        def execute_scheduled_push(self, push_time: str):
            events.append(f"push:{push_time}")
            return SimpleNamespace(
                total_users=1,
                success_count=1,
                failed_count=0,
                skipped_count=0,
                error_summary=[],
            )

    @contextmanager
    def _factory():
        events.append("open")
        try:
            yield _FakePushService()
        finally:
            events.append("close")

    sched = PushScheduler(
        push_service=None,
        default_push_times=["09:30"],
        push_service_factory=_factory,
    )

    times = sched._get_push_times_from_config()
    assert times == ["09:30", "15:30"]
    assert events == ["open", "read_times", "close"]

    events.clear()
    sched._execute_push_job("15:30")
    assert events == ["open", "push:15:30", "close"]


def test_push_scheduler_backward_compatible_with_direct_instance():
    """未传 push_service_factory 时仍兼容直接传 push_service 实例。"""
    fake_svc = SimpleNamespace(
        config_service=SimpleNamespace(get_all_distinct_push_times=lambda: ["10:00"])
    )
    sched = PushScheduler(push_service=fake_svc, default_push_times=[])
    assert sched._get_push_times_from_config() == ["10:00"]


@pytest.mark.parametrize(
    "bad_sql",
    [
        "CREATE INDEX idx_bad ON historical_quotes(date)",
        "DROP TABLE historical_quotes",
        "CREATE INDEX CONCURRENTLY idx_a ON t(a); DROP TABLE t",
    ],
)
def test_concurrent_index_ddl_guard_rejects_unsafe_sql(bad_sql: str):
    """独立建索引脚本必须拒绝非 CONCURRENTLY 或多语句 DDL。"""
    with pytest.raises(ValueError):
        run_concurrent_index_ddl(bad_sql)


def test_batch2_hygiene_invariants():
    """验证 Batch 2 清理结果且未误删 PDF 导出字体。"""
    # 1. admin/package.json 无自引用异常依赖
    pkg = json.loads((PROJECT_ROOT / "admin" / "package.json").read_text(encoding="utf-8"))
    assert "admin-modern" not in pkg.get("dependencies", {})

    # 2. markets.html 无写死北向假数据
    markets_html = (PROJECT_ROOT / "frontend" / "markets.html").read_text(encoding="utf-8")
    assert "+45.67亿" not in markets_html

    # 3. watchlist.html 无硬编码平安银行/招商银行假卡片
    watchlist_html = (PROJECT_ROOT / "frontend" / "watchlist.html").read_text(encoding="utf-8")
    assert "平安银行" not in watchlist_html
    assert "招商银行" not in watchlist_html

    # 4. NotoSansSC-Subset.ttf 仍被 PDF 导出使用，必须保留
    assert (PROJECT_ROOT / "frontend" / "assets" / "fonts" / "NotoSansSC-Subset.ttf").exists()
