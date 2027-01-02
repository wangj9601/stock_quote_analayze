"""Agent 对话编排器：管理多轮 Tool Calling 循环并产出 SSE 事件。"""

import asyncio
from contextlib import contextmanager
import json
import logging
import time
import uuid
from datetime import datetime
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional

from sqlalchemy.orm import Session

from backend_api.agent.config import get_agent_settings
from backend_api.agent.llm_client import LLMClientError, OpenAICompatibleClient
from backend_api.agent.models import AgentConversation, AgentMessage, AgentToolLog
from backend_api.agent.prompts import build_system_prompt
from backend_api.agent.schemas import PageContext
from backend_api.agent.tools import build_default_registry
from backend_api.database import SessionLocal

logger = logging.getLogger(__name__)

_MAX_HISTORY_MESSAGES = 16
_MAX_HISTORY_CHARS = 14000
_SSE_HEARTBEAT_SECONDS = 12.0


@contextmanager
def _short_db(external_db: Optional[Session]) -> Iterator[Session]:
    """优先使用短生命周期独立 Session，避免长 SSE 流占用数据库连接池；测试传入外部 db 时复用。"""
    if external_db is not None:
        yield external_db
        return
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


async def with_sse_heartbeat(
    source: AsyncIterator[str],
    interval_seconds: float = _SSE_HEARTBEAT_SECONDS,
) -> AsyncIterator[str]:
    """为 SSE 流注入定时注释心跳，防止首字等待或慢工具期间被代理/浏览器静默断开。"""
    queue: asyncio.Queue[Optional[str]] = asyncio.Queue()

    async def _pump() -> None:
        try:
            async for item in source:
                await queue.put(item)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("SSE 生成任务异常")
            await queue.put(format_sse("error", {"code": "stream_error", "message": f"流式输出异常: {exc}"}))
        finally:
            await queue.put(None)

    pump_task = asyncio.create_task(_pump())
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                yield ": ping\n\n"
                continue
            if item is None:
                break
            yield item
    finally:
        if not pump_task.done():
            pump_task.cancel()
            try:
                await pump_task
            except (asyncio.CancelledError, Exception):
                pass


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
    elif tool_name in ("propose_add_to_watchlist", "propose_trade_plan") and result_dict.get("pending_confirmation"):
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


def _load_history_for_llm(
    db: Session,
    conversation_id: str,
    max_messages: int = _MAX_HISTORY_MESSAGES,
    max_chars: int = _MAX_HISTORY_CHARS,
) -> List[Dict[str, Any]]:
    rows = (
        db.query(AgentMessage)
        .filter(
            AgentMessage.conversation_id == conversation_id,
            AgentMessage.role.in_(("user", "assistant")),
        )
        .order_by(AgentMessage.id.desc())
        .limit(max_messages)
        .all()
    )
    rows.reverse()
    merged: List[Dict[str, Any]] = []
    for r in rows:
        content = (r.content or "").strip()
        if not content:
            continue
        # 避免因上一轮中断产生连续相同角色消息（某些思考模型对角色交替有严格要求）
        if merged and merged[-1]["role"] == r.role:
            merged[-1]["content"] = f"{merged[-1]['content']}\n{content}"
        else:
            merged.append({"role": r.role, "content": content})

    # 按字符总预算从最新消息倒序保留，避免多轮长篇复盘导致上下文雪球膨胀
    if max_chars <= 0 or not merged:
        return merged
    selected_rev: List[Dict[str, Any]] = []
    used = 0
    for msg in reversed(merged):
        text = msg["content"]
        if used + len(text) <= max_chars:
            selected_rev.append(msg)
            used += len(text)
        else:
            remain = max_chars - used
            # 至少保留 300 字符才截断，否则停止纳入更早历史
            if remain >= 300:
                selected_rev.append(
                    {
                        "role": msg["role"],
                        "content": text[:remain] + "...(较早历史已裁剪)",
                    }
                )
                used = max_chars
            break
    selected_rev.reverse()
    return selected_rev


def _has_corrupted_tool_args(tool_calls: List[Any]) -> bool:
    """检测截断时是否产生未闭合/非法 JSON 的 tool_calls 参数。"""
    for tc in tool_calls:
        raw = (getattr(tc, "arguments", "") or "").strip()
        if not raw:
            continue
        try:
            json.loads(raw)
        except json.JSONDecodeError:
            return True
    return False


async def run_chat_stream(
    db: Optional[Session],
    user_id: int,
    user_message: str,
    conversation_id: Optional[str] = None,
    page_context: Optional[PageContext] = None,
    thinking_mode: Optional[str] = None,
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

    # 短事务初始化会话、历史上下文与占位消息，随即释放 DB 连接
    with _short_db(db) as s:
        conv: Optional[AgentConversation] = None
        if conversation_id:
            conv = (
                s.query(AgentConversation)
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
            s.add(conv)
            s.commit()
            s.refresh(conv)
        elif ctx_dict:
            conv.page_context_json = ctx_dict
            conv.updated_at = datetime.now()
            s.commit()

        conv_id = conv.id
        history_msgs = _load_history_for_llm(s, conv_id)
        user_msg_row = AgentMessage(
            conversation_id=conv_id,
            role="user",
            content=user_message.strip(),
        )
        s.add(user_msg_row)
        s.commit()

        assistant_row = AgentMessage(
            conversation_id=conv_id,
            role="assistant",
            content="",
            model=settings.model,
        )
        s.add(assistant_row)
        s.commit()
        s.refresh(assistant_row)
        assistant_msg_id = assistant_row.id

    yield format_sse(
        "meta",
        {
            "conversation_id": conv_id,
            "message_id": assistant_msg_id,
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
    total_reasoning_tokens = 0
    last_finish_reason: Optional[str] = None
    hit_max_rounds_with_tools = False

    try:
        for round_idx in range(settings.max_tool_rounds):
            round_tool_calls = []
            round_text_parts: List[str] = []
            round_reasoning_parts: List[str] = []

            async for ev in client.stream_chat(
                messages,
                tools=openai_tools,
                thinking_mode=thinking_mode,
            ):
                if ev.kind == "reasoning":
                    round_reasoning_parts.append(ev.content)
                    yield format_sse("reasoning", {"content": ev.content})
                elif ev.kind == "delta":
                    round_text_parts.append(ev.content)
                    full_content_parts.append(ev.content)
                    yield format_sse("delta", {"content": ev.content})
                elif ev.kind == "done":
                    round_tool_calls = ev.tool_calls
                    last_finish_reason = ev.finish_reason
                    total_prompt_tokens += ev.prompt_tokens
                    total_completion_tokens += ev.completion_tokens
                    total_reasoning_tokens += ev.reasoning_tokens

            if not round_tool_calls:
                break

            # 若因触及长度上限导致 tool_calls 参数被截断为非法 JSON，直接停止避免无效执行
            if last_finish_reason == "length" and _has_corrupted_tool_args(round_tool_calls):
                logger.warning("模型输出截断导致 tool_calls 参数不完整，终止本轮工具执行")
                break

            # 组装 assistant tool_calls 消息并执行每个工具
            # DeepSeek 思考模式下，同一轮次的多步工具调用必须回传 reasoning_content
            assistant_tc_payload = [
                {
                    "id": tc.id or f"call_{round_idx}_{i}",
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.arguments or "{}"},
                }
                for i, tc in enumerate(round_tool_calls)
            ]
            assistant_msg: Dict[str, Any] = {
                "role": "assistant",
                "content": "".join(round_text_parts) or "",
                "tool_calls": assistant_tc_payload,
            }
            if round_reasoning_parts:
                assistant_msg["reasoning_content"] = "".join(round_reasoning_parts)
            messages.append(assistant_msg)
            all_tool_calls_log.extend(assistant_tc_payload)

            # 1. 先统一解析参数并推送 tool_start，前端立刻展示所有待执行芯片
            prepared_calls: List[Dict[str, Any]] = []
            for tc_payload in assistant_tc_payload:
                tc_id = tc_payload["id"]
                tc_name = tc_payload["function"]["name"]
                tc_raw_args = tc_payload["function"]["arguments"]
                tool_def = registry.get(tc_name)
                try:
                    parsed_args = json.loads(tc_raw_args) if tc_raw_args else {}
                except json.JSONDecodeError:
                    parsed_args = {"raw": tc_raw_args}
                try:
                    dedup_key = (
                        tc_name,
                        json.dumps(parsed_args, ensure_ascii=False, sort_keys=True, default=str),
                    )
                except Exception:
                    dedup_key = (tc_name, tc_raw_args)

                prepared_calls.append(
                    {
                        "id": tc_id,
                        "name": tc_name,
                        "raw_args": tc_raw_args,
                        "parsed_args": parsed_args,
                        "tool_def": tool_def,
                        "is_write": bool(tool_def and tool_def.is_write),
                        "dedup_key": dedup_key,
                    }
                )
                yield format_sse(
                    "tool_start",
                    {
                        "call_id": tc_id,
                        "tool": tc_name,
                        "label": tool_def.label if tool_def else tc_name,
                        "args": parsed_args,
                    },
                )

            # 2. 同轮只读工具去重并并发执行；写工具保持顺序执行
            unique_readonly: Dict[tuple, Dict[str, Any]] = {}
            for item in prepared_calls:
                if not item["is_write"] and item["dedup_key"] not in unique_readonly:
                    unique_readonly[item["dedup_key"]] = item

            readonly_results: Dict[tuple, tuple] = {}
            if unique_readonly:
                ro_keys = list(unique_readonly.keys())
                ro_coros = [
                    registry.execute(
                        name=unique_readonly[k]["name"],
                        raw_args=unique_readonly[k]["raw_args"],
                        db=db,
                        user_id=user_id,
                        timeout_seconds=settings.tool_timeout_seconds,
                    )
                    for k in ro_keys
                ]
                ro_outputs = await asyncio.gather(*ro_coros)
                for k, out in zip(ro_keys, ro_outputs):
                    readonly_results[k] = out

            # 3. 按原顺序消费结果、写审计日志、推送 tool_end 与卡片
            round_tool_chars_budget = 20000
            seen_ro_keys: set = set()
            for item in prepared_calls:
                tc_id = item["id"]
                tc_name = item["name"]
                parsed_args = item["parsed_args"]
                tool_def = item["tool_def"]

                if item["is_write"]:
                    status, result_dict, duration_ms, err_msg = await registry.execute(
                        name=tc_name,
                        raw_args=item["raw_args"],
                        db=db,
                        user_id=user_id,
                        timeout_seconds=settings.tool_timeout_seconds,
                    )
                else:
                    status, result_dict, duration_ms, err_msg = readonly_results[item["dedup_key"]]
                    if item["dedup_key"] in seen_ro_keys:
                        duration_ms = 0
                    else:
                        seen_ro_keys.add(item["dedup_key"])

                # 写入审计日志（独立短事务）
                try:
                    with _short_db(db) as s:
                        log_row = AgentToolLog(
                            conversation_id=conv_id,
                            message_id=assistant_msg_id,
                            user_id=user_id,
                            tool_name=tc_name,
                            args_json=parsed_args if isinstance(parsed_args, dict) else {"raw": str(parsed_args)},
                            status=status,
                            duration_ms=duration_ms,
                            error_message=err_msg,
                        )
                        s.add(log_row)
                        s.commit()
                except Exception:
                    logger.warning("写入 AgentToolLog 失败: %s", tc_name, exc_info=True)

                yield format_sse(
                    "tool_end",
                    {
                        "call_id": tc_id,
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
                # 防止单工具或同轮多工具结果过长挤爆上下文、拖慢思考耗时
                per_tool_limit = min(8000, max(2000, round_tool_chars_budget))
                if len(result_str) > per_tool_limit:
                    result_str = result_str[:per_tool_limit] + "...(内容已截断)"
                round_tool_chars_budget = max(0, round_tool_chars_budget - len(result_str))

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": tc_name,
                        "content": result_str,
                    }
                )

            if round_idx == settings.max_tool_rounds - 1:
                hit_max_rounds_with_tools = True

        # 若用完最大工具轮次仍未输出正文，则不带 tools 做一次收尾总结
        if hit_max_rounds_with_tools:
            async for ev in client.stream_chat(
                messages,
                tools=None,
                thinking_mode=thinking_mode,
            ):
                if ev.kind == "reasoning":
                    yield format_sse("reasoning", {"content": ev.content})
                elif ev.kind == "delta":
                    full_content_parts.append(ev.content)
                    yield format_sse("delta", {"content": ev.content})
                elif ev.kind == "done":
                    last_finish_reason = ev.finish_reason
                    total_prompt_tokens += ev.prompt_tokens
                    total_completion_tokens += ev.completion_tokens
                    total_reasoning_tokens += ev.reasoning_tokens

        truncated = last_finish_reason == "length"
        if truncated:
            trunc_note = (
                f"\n\n> ⚠️ 回复已触及单次输出上限（`max_tokens={settings.max_tokens}`）而截断，"
                "可发送「继续」接着输出。"
            )
            full_content_parts.append(trunc_note)
            yield format_sse("delta", {"content": trunc_note})

        latency_ms = int((time.perf_counter() - t_start) * 1000)
        with _short_db(db) as s:
            msg_row = s.query(AgentMessage).filter(AgentMessage.id == assistant_msg_id).first()
            if msg_row is not None:
                msg_row.content = "".join(full_content_parts)
                msg_row.cards_json = all_cards or None
                msg_row.tool_calls_json = all_tool_calls_log or None
                msg_row.prompt_tokens = total_prompt_tokens
                msg_row.completion_tokens = total_completion_tokens
                msg_row.latency_ms = latency_ms
            conv_row = s.query(AgentConversation).filter(AgentConversation.id == conv_id).first()
            if conv_row is not None:
                conv_row.updated_at = datetime.now()
            s.commit()

        yield format_sse(
            "done",
            {
                "conversation_id": conv_id,
                "message_id": assistant_msg_id,
                "prompt_tokens": total_prompt_tokens,
                "completion_tokens": total_completion_tokens,
                "reasoning_tokens": total_reasoning_tokens,
                "latency_ms": latency_ms,
                "finish_reason": last_finish_reason,
                "truncated": truncated,
            },
        )
    except (asyncio.CancelledError, GeneratorExit):
        # 客户端主动停止或断开连接：清理空占位消息或保存已生成部分
        try:
            partial = "".join(full_content_parts).strip()
            with _short_db(db) as s:
                msg_row = s.query(AgentMessage).filter(AgentMessage.id == assistant_msg_id).first()
                if msg_row is not None:
                    if partial:
                        msg_row.content = partial
                        msg_row.cards_json = all_cards or None
                        msg_row.tool_calls_json = all_tool_calls_log or None
                        msg_row.latency_ms = int((time.perf_counter() - t_start) * 1000)
                    else:
                        s.delete(msg_row)
                    s.commit()
        except Exception:
            pass
        raise
    except LLMClientError as exc:
        logger.warning("Agent LLM 调用失败: %s", exc)
        try:
            with _short_db(db) as s:
                msg_row = s.query(AgentMessage).filter(AgentMessage.id == assistant_msg_id).first()
                if msg_row is not None:
                    msg_row.content = ("".join(full_content_parts) + f"\n\n[调用失败: {exc}]").strip()
                    msg_row.latency_ms = int((time.perf_counter() - t_start) * 1000)
                    s.commit()
        except Exception:
            pass
        yield format_sse("error", {"code": "llm_error", "message": str(exc)})
    except Exception as exc:
        logger.exception("Agent 编排异常")
        yield format_sse("error", {"code": "internal_error", "message": f"内部错误: {exc}"})
