"""OpenAI 兼容流式 LLM 客户端（初始对接 DeepSeek）。"""

import json
import logging
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx

from backend_api.agent.config import AgentSettings

logger = logging.getLogger(__name__)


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
    """统一的流式事件：delta / finish。"""

    kind: str  # "delta" | "done"
    content: str = ""
    finish_reason: Optional[str] = None
    tool_calls: List[ToolCallChunk] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0


class OpenAICompatibleClient:
    """异步流式 OpenAI Chat Completions 客户端。"""

    def __init__(self, settings: AgentSettings) -> None:
        self.settings = settings

    async def stream_chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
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

        timeout = httpx.Timeout(
            connect=15.0,
            read=float(self.settings.timeout_seconds),
            write=15.0,
            pool=10.0,
        )

        tool_acc: Dict[int, ToolCallChunk] = {}
        finish_reason: Optional[str] = None
        prompt_tokens = 0
        completion_tokens = 0

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", url, headers=headers, json=payload) as resp:
                    if resp.status_code >= 400:
                        raw_body = await resp.aread()
                        err_text = raw_body.decode("utf-8", errors="replace")[:500]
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

                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        choice = choices[0]
                        if choice.get("finish_reason"):
                            finish_reason = choice["finish_reason"]

                        delta = choice.get("delta") or {}
                        text = delta.get("content")
                        if text:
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
            raise LLMClientError(f"LLM 请求超时（>{self.settings.timeout_seconds}s）") from exc
        except httpx.HTTPError as exc:
            raise LLMClientError(f"LLM 网络请求失败: {exc}") from exc

        ordered_tcs = [tool_acc[i] for i in sorted(tool_acc.keys())]
        yield StreamEvent(
            kind="done",
            finish_reason=finish_reason,
            tool_calls=ordered_tcs,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
