# -*- coding: utf-8 -*-
"""AI 投研助手可靠性与隐患回归测试。"""

import asyncio
import time
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend_api.agent.models import AgentConversation, AgentMessage
from backend_api.agent.orchestrator import (
    _build_cards_from_tool_result,
    _load_history_for_llm,
    with_sse_heartbeat,
)
from backend_api.agent.tools.registry import ToolDef, ToolRegistry, safe_int
from backend_api.database import Base


def test_safe_int_edge_cases():
    assert safe_int(None, 10, 1, 30) == 10
    assert safe_int("", 10, 1, 30) == 10
    assert safe_int("abc", 10, 1, 30) == 10
    assert safe_int(True, 10, 1, 30) == 10
    assert safe_int("15.9", 10, 1, 30) == 15
    assert safe_int(999, 10, 1, 30) == 30
    assert safe_int(-5, 10, 1, 30) == 1


def test_sync_tool_non_blocking_and_timeout():
    async def _run():
        reg = ToolRegistry()

        def slow_sync(args, db, uid):
            time.sleep(0.8)
            return {"ok": True}

        reg.register(
            ToolDef(
                name="slow_sync",
                label="慢同步工具",
                description="test",
                parameters={},
                handler=slow_sync,
            )
        )

        ticks = 0

        async def heartbeat():
            nonlocal ticks
            for _ in range(4):
                await asyncio.sleep(0.08)
                ticks += 1

        with patch("backend_api.agent.tools.registry.SessionLocal") as mock_sl:
            mock_sl.return_value = type("DummyDB", (), {"close": lambda self: None, "rollback": lambda self: None})()
            res, _ = await asyncio.gather(
                reg.execute("slow_sync", "{}", None, 1, timeout_seconds=0.35),
                heartbeat(),
            )
        assert res[0] == "timeout"
        assert ticks >= 3

    asyncio.run(_run())


def test_tool_required_permission_enforced():
    async def _run():
        called = False
        reg = ToolRegistry()

        def secret_handler(args, db, uid):
            nonlocal called
            called = True
            return {"secret": 1}

        reg.register(
            ToolDef(
                name="secret_tool",
                label="受限工具",
                description="test",
                parameters={},
                handler=secret_handler,
                required_permission="channel.trade",
            )
        )

        with (
            patch("backend_api.agent.tools.registry.SessionLocal") as mock_sl,
            patch(
                "backend_api.agent.tools.registry._check_tool_permission",
                return_value="当前账号缺少权限（channel.trade）",
            ),
        ):
            mock_sl.return_value = type("DummyDB", (), {"close": lambda self: None, "rollback": lambda self: None})()
            status, payload, _, err = await reg.execute("secret_tool", "{}", None, 1, timeout_seconds=5)
        assert status == "denied"
        assert not called
        assert "channel.trade" in (err or "")
        assert "error" in payload

    asyncio.run(_run())


def test_build_cards_supports_watchlist_and_trade_plan():
    wl_cards = _build_cards_from_tool_result(
        "propose_add_to_watchlist",
        {
            "pending_confirmation": True,
            "action_type": "add_to_watchlist",
            "title": "加入自选股",
            "description": "测试",
            "payload": {"stock_code": "000001"},
        },
    )
    assert len(wl_cards) == 1
    assert wl_cards[0]["type"] == "action_confirm"
    assert wl_cards[0]["action_type"] == "add_to_watchlist"

    plan_cards = _build_cards_from_tool_result(
        "propose_trade_plan",
        {
            "pending_confirmation": True,
            "action_type": "propose_trade_plan",
            "title": "交易观察计划草稿",
            "description": "测试计划",
            "payload": {"stock_code": "600519", "entry_zone": "1500-1520"},
        },
    )
    assert len(plan_cards) == 1
    assert plan_cards[0]["type"] == "action_confirm"
    assert plan_cards[0]["action_type"] == "propose_trade_plan"


def test_sse_heartbeat_emits_ping_during_idle():
    async def _slow_source():
        yield "event: meta\ndata: {}\n\n"
        await asyncio.sleep(0.25)
        yield "event: done\ndata: {}\n\n"

    async def _collect():
        out = []
        async for chunk in with_sse_heartbeat(_slow_source(), interval_seconds=0.1):
            out.append(chunk)
        return out

    chunks = asyncio.run(_collect())
    assert any(c.startswith(": ping") for c in chunks)
    assert chunks[0].startswith("event: meta")
    assert chunks[-1].startswith("event: done")


def test_load_history_merges_consecutive_same_role_and_skips_empty():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        bind=engine,
        tables=[AgentConversation.__table__, AgentMessage.__table__],
    )
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        conv = AgentConversation(id="c1", user_id=1, title="test")
        db.add(conv)
        db.commit()

        db.add_all(
            [
                AgentMessage(conversation_id="c1", role="user", content="问题1"),
                AgentMessage(conversation_id="c1", role="assistant", content=""),
                AgentMessage(conversation_id="c1", role="user", content="问题2"),
                AgentMessage(conversation_id="c1", role="assistant", content="回答2"),
            ]
        )
        db.commit()

        hist = _load_history_for_llm(db, "c1")
        assert len(hist) == 2
        assert hist[0] == {"role": "user", "content": "问题1\n问题2"}
        assert hist[1] == {"role": "assistant", "content": "回答2"}
    finally:
        db.close()


def test_load_history_respects_char_budget():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        bind=engine,
        tables=[AgentConversation.__table__, AgentMessage.__table__],
    )
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        conv = AgentConversation(id="c2", user_id=1, title="budget")
        db.add(conv)
        db.commit()

        db.add_all(
            [
                AgentMessage(conversation_id="c2", role="user", content="很早的问题"),
                AgentMessage(conversation_id="c2", role="assistant", content="A" * 2000),
                AgentMessage(conversation_id="c2", role="user", content="最近的问题"),
                AgentMessage(conversation_id="c2", role="assistant", content="最近的回答"),
            ]
        )
        db.commit()

        hist = _load_history_for_llm(db, "c2", max_chars=500)
        assert hist[-1] == {"role": "assistant", "content": "最近的回答"}
        assert hist[-2] == {"role": "user", "content": "最近的问题"}
        total_len = sum(len(m["content"]) for m in hist)
        assert total_len <= 550
    finally:
        db.close()


def test_corrupted_tool_args_detected():
    from backend_api.agent.llm_client import ToolCallChunk
    from backend_api.agent.orchestrator import _has_corrupted_tool_args

    assert not _has_corrupted_tool_args([ToolCallChunk(name="a", arguments='{"code":"000001"}')])
    assert not _has_corrupted_tool_args([ToolCallChunk(name="a", arguments="")])
    assert _has_corrupted_tool_args([ToolCallChunk(name="a", arguments='{"code":"000001"')])


def test_concurrent_stream_slot_guard():
    from fastapi import HTTPException
    from backend_api.agent.routes import _acquire_stream_slot, _release_stream_slot

    uid = 999999
    _acquire_stream_slot(uid, max_concurrent=2)
    _acquire_stream_slot(uid, max_concurrent=2)
    try:
        with pytest.raises(HTTPException) as exc_info:
            _acquire_stream_slot(uid, max_concurrent=2)
        assert exc_info.value.status_code == 429
    finally:
        _release_stream_slot(uid)
        _release_stream_slot(uid)
