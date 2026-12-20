"""Agent 对话编排器：管理多轮 Tool Calling 循环并产出 SSE 事件。"""

import json
import logging
import time
import uuid
from datetime import datetime
from typing import Any, AsyncIterator, Dict, List, Optional

from sqlalchemy.orm import Session

from backend_api.agent.config import get_agent_settings
from backend_api.agent.llm_client import LLMClientError, OpenAICompatibleClient
from backend_api.agent.models import AgentConversation, AgentMessage, AgentToolLog
from backend_api.agent.prompts import build_system_prompt
from backend_api.agent.schemas import PageContext
from backend_api.agent.tools import build_default_registry

logger = logging.getLogger(__name__)

_MAX_HISTORY_MESSAGES = 16


def format_sse(event: str, data: Dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"


def _build_cards_from_tool_result(
    tool_name: str, result_dict: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """根据工具返回结果提取可渲染的前端结构化卡片。"""
    cards: List[Dict[str, Any]] = []
    if tool_name == "get_stock_multi_strategy_signals" and isinstance(
        result_dict.get("signals"), list
    ):
        rows = []
        for s in result_dict["signals"]:
            rec = s.get("latest_record") or {}
            rows.append(
                {
                    "strategy": s.get("strategy"),
                    "has_signal": bool(s.get("has_signal")),
                    "trace_url": s.get("trace_url"),
                    "date": rec.get("trade_date") or rec.get("signal_date") or rec.get("date"),
                    "score": rec.get("total_score") if rec.get("total_score") is not None else rec.get("score"),
                    "status": rec.get("phase_state") or rec.get("status") or rec.get("signal_type"),
                }
            )
        cards.append(
            {
                "type": "strategy_matrix",
                "title": f"{result_dict.get('code', '')} 多策略信号矩阵",
                "data": {
                    "code": result_dict.get("code"),
                    "hit_count": result_dict.get("strategies_with_records", 0),
                    "total_checked": result_dict.get("strategies_checked", len(rows)),
                    "rows": rows,
                },
            }
        )
    elif tool_name == "propose_add_to_watchlist" and result_dict.get("pending_confirmation"):
        cards.append(
            {
                "type": "action_confirm",
                "card_id": str(uuid.uuid4()),
                "action_type": result_dict.get("action_type"),
                "title": result_dict.get("title"),
                "description": result_dict.get("description"),
                "reason": result_dict.get("reason") or "",
                "payload": result_dict.get("payload") or {},
                "status": "pending",
            }
        )
    return cards


def _load_history_for_llm(db: Session, conversation_id: str) -> List[Dict[str, Any]]:
    rows = (
        db.query(AgentMessage)
        .filter(
            AgentMessage.conversation_id == conversation_id,
            AgentMessage.role.in_(("user", "assistant")),
        )
        .order_by(AgentMessage.id.desc())
        .limit(_MAX_HISTORY_MESSAGES)
        .all()
    )
    rows.reverse()
    out: List[Dict[str, Any]] = []
    for r in rows:
        if r.content:
            out.append({"role": r.role, "content": r.content})
    return out


async def run_chat_stream(
    db: Session,
    user_id: int,
    user_message: str,
    conversation_id: Optional[str] = None,
    page_context: Optional[PageContext] = None,
) -> AsyncIterator[str]:
    settings = get_agent_settings()
    if not settings.enabled:
        yield format_sse("error", {"code": "disabled", "message": "内置 AI 助手当前已停用"})
        return
    if not settings.api_key:
        yield format_sse(
            "error",
            {"code": "missing_api_key", "message": "服务端未配置 DEEPSEEK_API_KEY"},
        )
        return

    t_start = time.perf_counter()
    ctx_dict = page_context.model_dump(exclude_none=True) if page_context else None

    # 获取或创建会话
    conv: Optional[AgentConversation] = None
    if conversation_id:
        conv = (
            db.query(AgentConversation)
            .filter(
                AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id,
            )
            .first()
        )
    if conv is None:
        title = user_message.strip().replace("\n", " ")[:48] or "新对话"
        conv = AgentConversation(
            id=str(uuid.uuid4()),
            user_id=user_id,
            title=title,
            page_context_json=ctx_dict,
        )
        db.add(conv)
        db.commit()
        db.refresh(conv)
    elif ctx_dict:
        conv.page_context_json = ctx_dict
        conv.updated_at = datetime.now()
        db.commit()

    # 先读取历史，再落库本轮 user 消息（避免重复）
    history_msgs = _load_history_for_llm(db, conv.id)
    user_msg_row = AgentMessage(
        conversation_id=conv.id,
        role="user",
        content=user_message.strip(),
    )
    db.add(user_msg_row)
    db.commit()

    # 预先创建占位 assistant 消息，便于返回 message_id 给前端做反馈
    assistant_row = AgentMessage(
        conversation_id=conv.id,
        role="assistant",
        content="",
        model=settings.model,
    )
    db.add(assistant_row)
    db.commit()
    db.refresh(assistant_row)

    yield format_sse(
        "meta",
        {
            "conversation_id": conv.id,
            "message_id": assistant_row.id,
            "model": settings.model,
        },
    )

    registry = build_default_registry()
    openai_tools = registry.to_openai_tools()
    client = OpenAICompatibleClient(settings)

    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": build_system_prompt(page_context)},
        *history_msgs,
        {"role": "user", "content": user_message.strip()},
    ]

    full_content_parts: List[str] = []
    all_tool_calls_log: List[Dict[str, Any]] = []
    all_cards: List[Dict[str, Any]] = []
    total_prompt_tokens = 0
    total_completion_tokens = 0

    try:
        for round_idx in range(settings.max_tool_rounds):
            round_tool_calls = []
            round_text_parts: List[str] = []

            async for ev in client.stream_chat(messages, tools=openai_tools):
                if ev.kind == "delta":
                    round_text_parts.append(ev.content)
                    full_content_parts.append(ev.content)
                    yield format_sse("delta", {"content": ev.content})
                elif ev.kind == "done":
                    round_tool_calls = ev.tool_calls
                    total_prompt_tokens += ev.prompt_tokens
                    total_completion_tokens += ev.completion_tokens

            if not round_tool_calls:
                break

            # 组装 assistant tool_calls 消息并执行每个工具
            assistant_tc_payload = [
                {
                    "id": tc.id or f"call_{round_idx}_{i}",
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.arguments or "{}"},
                }
                for i, tc in enumerate(round_tool_calls)
            ]
            messages.append(
                {
                    "role": "assistant",
                    "content": "".join(round_text_parts) or None,
                    "tool_calls": assistant_tc_payload,
                }
            )
            all_tool_calls_log.extend(assistant_tc_payload)

            for tc_payload in assistant_tc_payload:
                tc_id = tc_payload["id"]
                tc_name = tc_payload["function"]["name"]
                tc_raw_args = tc_payload["function"]["arguments"]
                tool_def = registry.get(tc_name)

                try:
                    parsed_args = json.loads(tc_raw_args) if tc_raw_args else {}
                except json.JSONDecodeError:
                    parsed_args = {"raw": tc_raw_args}

                yield format_sse(
                    "tool_start",
                    {
                        "tool": tc_name,
                        "label": tool_def.label if tool_def else tc_name,
                        "args": parsed_args,
                    },
                )

                status, result_dict, duration_ms, err_msg = await registry.execute(
                    name=tc_name,
                    raw_args=tc_raw_args,
                    db=db,
                    user_id=user_id,
                    timeout_seconds=settings.tool_timeout_seconds,
                )

                # 写入审计日志
                try:
                    log_row = AgentToolLog(
                        conversation_id=conv.id,
                        message_id=assistant_row.id,
                        user_id=user_id,
                        tool_name=tc_name,
                        args_json=parsed_args if isinstance(parsed_args, dict) else {"raw": str(parsed_args)},
                        status=status,
                        duration_ms=duration_ms,
                        error_message=err_msg,
                    )
                    db.add(log_row)
                    db.commit()
                except Exception:
                    try:
                        db.rollback()
                    except Exception:
                        pass

                yield format_sse(
                    "tool_end",
                    {
                        "tool": tc_name,
                        "label": tool_def.label if tool_def else tc_name,
                        "status": status,
                        "duration_ms": duration_ms,
                    },
                )

                if status == "ok":
                    for card in _build_cards_from_tool_result(tc_name, result_dict):
                        all_cards.append(card)
                        yield format_sse("card", card)

                result_str = json.dumps(result_dict, ensure_ascii=False, default=str)
                # 防止单工具结果过长挤爆上下文
                if len(result_str) > 12000:
                    result_str = result_str[:12000] + "...(内容已截断)"

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": tc_name,
                        "content": result_str,
                    }
                )

        latency_ms = int((time.perf_counter() - t_start) * 1000)
        assistant_row.content = "".join(full_content_parts)
        assistant_row.cards_json = all_cards or None
        assistant_row.tool_calls_json = all_tool_calls_log or None
        assistant_row.prompt_tokens = total_prompt_tokens
        assistant_row.completion_tokens = total_completion_tokens
        assistant_row.latency_ms = latency_ms
        conv.updated_at = datetime.now()
        db.commit()

        yield format_sse(
            "done",
            {
                "conversation_id": conv.id,
                "message_id": assistant_row.id,
                "prompt_tokens": total_prompt_tokens,
                "completion_tokens": total_completion_tokens,
                "latency_ms": latency_ms,
            },
        )
    except LLMClientError as exc:
        logger.warning("Agent LLM 调用失败: %s", exc)
        assistant_row.content = ("".join(full_content_parts) + f"\n\n[调用失败: {exc}]").strip()
        assistant_row.latency_ms = int((time.perf_counter() - t_start) * 1000)
        try:
            db.commit()
        except Exception:
            db.rollback()
        yield format_sse("error", {"code": "llm_error", "message": str(exc)})
    except Exception as exc:
        logger.exception("Agent 编排异常")
        try:
            db.rollback()
        except Exception:
            pass
        yield format_sse("error", {"code": "internal_error", "message": f"内部错误: {exc}"})
