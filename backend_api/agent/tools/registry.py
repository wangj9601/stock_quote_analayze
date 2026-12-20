"""Agent Tool 注册中心与安全执行器。"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

ToolHandler = Callable[[Dict[str, Any], Session, int], Awaitable[Dict[str, Any]] | Dict[str, Any]]


@dataclass
class ToolDef:
    name: str
    label: str
    description: str
    parameters: Dict[str, Any]
    handler: ToolHandler
    required_permission: Optional[str] = None
    is_write: bool = False


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: Dict[str, ToolDef] = {}

    def register(self, tool: ToolDef) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[ToolDef]:
        return self._tools.get(name)

    def list_tools(self) -> List[ToolDef]:
        return list(self._tools.values())

    def to_openai_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in self._tools.values()
        ]

    async def execute(
        self,
        name: str,
        raw_args: str,
        db: Session,
        user_id: int,
        timeout_seconds: int = 12,
    ) -> Tuple[str, Dict[str, Any], int, Optional[str]]:
        """执行工具，返回 (status, result_dict, duration_ms, error_message)。"""
        tool = self._tools.get(name)
        if not tool:
            return "error", {"error": f"未知工具: {name}"}, 0, f"未知工具: {name}"

        try:
            args = json.loads(raw_args) if raw_args else {}
            if not isinstance(args, dict):
                args = {}
        except json.JSONDecodeError as exc:
            return "error", {"error": f"参数 JSON 解析失败: {exc}"}, 0, str(exc)

        t0 = time.perf_counter()
        try:
            maybe_coro = tool.handler(args, db, user_id)
            if asyncio.iscoroutine(maybe_coro):
                result = await asyncio.wait_for(maybe_coro, timeout=float(timeout_seconds))
            else:
                result = await asyncio.wait_for(
                    asyncio.to_thread(lambda: maybe_coro),
                    timeout=float(timeout_seconds),
                )
            duration_ms = int((time.perf_counter() - t0) * 1000)
            if not isinstance(result, dict):
                result = {"data": result}
            return "ok", result, duration_ms, None
        except asyncio.TimeoutError:
            duration_ms = int((time.perf_counter() - t0) * 1000)
            err = f"工具 {name} 执行超时（>{timeout_seconds}s）"
            logger.warning(err)
            return "timeout", {"error": err}, duration_ms, err
        except Exception as exc:
            duration_ms = int((time.perf_counter() - t0) * 1000)
            err = f"{type(exc).__name__}: {exc}"
            logger.exception("Agent 工具执行异常: %s", name)
            try:
                db.rollback()
            except Exception:
                pass
            return "error", {"error": err}, duration_ms, err
