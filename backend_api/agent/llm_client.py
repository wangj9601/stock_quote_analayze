"""OpenAI 兼容流式 LLM 客户端（初始对接 DeepSeek）。"""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx

from backend_api.agent.config import AgentSettings

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES = {429, 502, 503, 504}


class LLMClientError(RuntimeError):
    """LLM 请求失败异常。"""


@dataclass
class ToolCallChunk:
    id: str = ""
    type: str = "function"
    name: str = ""
    arguments: str = ""


@dataclass
class StreamEvent:
    """统一的流式事件：delta / reasoning / done。"""

    kind: str  # "delta" | "reasoning" | "done"
    content: str = ""
    finish_reason: Optional[str] = None
    tool_calls: List[ToolCallChunk] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0


class OpenAICompatibleClient:
    """异步流式 OpenAI Chat Completions 客户端。"""

    def __init__(self, settings: AgentSettings) -> None:
        self.settings = settings

    async def stream_chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        thinking_mode: Optional[str] = None,
    ) -> AsyncIterator[StreamEvent]:
        if not self.settings.api_key:
            raise LLMClientError("未配置 DEEPSEEK_API_KEY，请在 .env 中设置。")

        url = f"{self.settings.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        payload: Dict[str, Any] = {
            "model": self.settings.model,
            "messages": messages,
            "temperature": self.settings.temperature,
            "max_tokens": self.settings.max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        effective_thinking = (thinking_mode or self.settings.thinking_mode or "auto").strip().lower()
        if effective_thinking in ("enabled", "disabled"):
            payload["thinking"] = {"type": effective_thinking}

        timeout = httpx.Timeout(
            connect=15.0,
            read=float(self.settings.timeout_seconds),
            write=15.0,
            pool=10.0,
        )

        max_attempts = 2
        for attempt in range(max_attempts):
            tool_acc: Dict[int, ToolCallChunk] = {}
            finish_reason: Optional[str] = None
            prompt_tokens = 0
            completion_tokens = 0
            reasoning_tokens = 0
            emitted_any = False

            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    async with client.stream("POST", url, headers=headers, json=payload) as resp:
                        if resp.status_code >= 400:
                            raw_body = await resp.aread()
                            err_text = raw_body.decode("utf-8", errors="replace")[:500]
                            if (
                                resp.status_code in _RETRYABLE_STATUS_CODES
                                and attempt + 1 < max_attempts
                            ):
                                logger.warning(
                                    "LLM 返回可重试状态 HTTP %s，1.2s 后自动重试（第 %d/%d 次）",
                                    resp.status_code,
                                    attempt + 1,
                                    max_attempts,
                                )
                                await asyncio.sleep(1.2)
                                continue
                            raise LLMClientError(
                                f"LLM 服务返回 HTTP {resp.status_code}: {err_text}"
                            )

                        async for line in resp.aiter_lines():
                            if not line:
                                continue
                            if not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if not data_str or data_str == "[DONE]":
                                continue
                            try:
                                chunk = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue

                            usage = chunk.get("usage")
                            if isinstance(usage, dict):
                                prompt_tokens = int(usage.get("prompt_tokens") or prompt_tokens)
                                completion_tokens = int(
                                    usage.get("completion_tokens") or completion_tokens
                                )
                                details = usage.get("completion_tokens_details")
                                if (
                                    isinstance(details, dict)
                                    and details.get("reasoning_tokens") is not None
                                ):
                                    reasoning_tokens = int(
                                        details.get("reasoning_tokens") or reasoning_tokens
                                    )

                            choices = chunk.get("choices") or []
                            if not choices:
                                continue
                            choice = choices[0]
                            if choice.get("finish_reason"):
                                finish_reason = choice["finish_reason"]

                            delta = choice.get("delta") or {}
                            reasoning_text = delta.get("reasoning_content")
                            if reasoning_text:
                                emitted_any = True
                                yield StreamEvent(kind="reasoning", content=reasoning_text)
                            text = delta.get("content")
                            if text:
                                emitted_any = True
                                yield StreamEvent(kind="delta", content=text)

                            raw_tcs = delta.get("tool_calls") or []
                            for tc in raw_tcs:
                                idx = int(tc.get("index", 0))
                                acc = tool_acc.setdefault(idx, ToolCallChunk())
                                if tc.get("id"):
                                    acc.id = tc["id"]
                                if tc.get("type"):
                                    acc.type = tc["type"]
                                fn = tc.get("function") or {}
                                if fn.get("name"):
                                    acc.name += fn["name"]
                                if fn.get("arguments"):
                                    acc.arguments += fn["arguments"]

            except LLMClientError:
                raise
            except httpx.TimeoutException as exc:
                if not emitted_any and attempt + 1 < max_attempts:
                    logger.warning("LLM 首字前超时，1.2s 后自动重试一次")
                    await asyncio.sleep(1.2)
                    continue
                raise LLMClientError(f"LLM 请求超时（>{self.settings.timeout_seconds}s）") from exc
            except httpx.HTTPError as exc:
                if not emitted_any and attempt + 1 < max_attempts:
                    logger.warning("LLM 首字前网络异常 (%s)，1.2s 后自动重试一次", exc)
                    await asyncio.sleep(1.2)
                    continue
                raise LLMClientError(f"LLM 网络请求失败: {exc}") from exc

            ordered_tcs = [tool_acc[i] for i in sorted(tool_acc.keys())]
            yield StreamEvent(
                kind="done",
                finish_reason=finish_reason,
                tool_calls=ordered_tcs,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                reasoning_tokens=reasoning_tokens,
            )
            return
