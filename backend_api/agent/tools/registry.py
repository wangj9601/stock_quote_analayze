"""Agent Tool 注册中心与安全执行器。"""

import asyncio
import inspect
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend_api.database import SessionLocal
from backend_api.models import FrontendPermission, User
from backend_api.permissions import get_effective_permission_codes

logger = logging.getLogger(__name__)


def safe_int(value: Any, default: int, min_val: int, max_val: int) -> int:
    """安全解析整数参数，避免 LLM 传入非数字或浮点字符串时抛异常。"""
    if value is None or isinstance(value, bool):
        return default
    try:
        v = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(min_val, min(max_val, v))


def _check_tool_permission(db: Session, user_id: int, perm_code: str) -> Optional[str]:
    """若权限表启用了该权限码，校验用户是否拥有；通过返回 None，否则返回拒绝原因。"""
    perm_exists = (
        db.query(FrontendPermission.id)
        .filter(
            FrontendPermission.code == perm_code,
            FrontendPermission.is_active.is_(True),
        )
        .first()
    )
    if not perm_exists:
        return None
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        return "用户不存在，无权调用该工具"
    codes = get_effective_permission_codes(db, user)
    if perm_code not in codes:
        return f"当前账号缺少权限（{perm_code}），无法执行此操作"
    return None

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

        # 权限校验（若工具声明了 required_permission）
        if tool.required_permission:
            def _verify_perm() -> Optional[str]:
                p_db = SessionLocal()
                try:
                    return _check_tool_permission(p_db, user_id, tool.required_permission or "")
                finally:
                    p_db.close()

            try:
                denied_reason = await asyncio.to_thread(_verify_perm)
            except Exception as exc:
                logger.warning("工具权限校验异常 (%s): %s", name, exc)
                denied_reason = None
            if denied_reason:
                return "denied", {"error": denied_reason}, 0, denied_reason

        t0 = time.perf_counter()
        try:
            if inspect.iscoroutinefunction(tool.handler):
                result = await asyncio.wait_for(
                    tool.handler(args, db, user_id),
                    timeout=float(timeout_seconds),
                )
            else:
                def _run_sync_in_thread() -> Any:
                    # 工作线程使用独立数据库 Session，避免与主事件循环线程共享连接导致死锁或阻塞
                    thread_db = SessionLocal()
                    try:
                        return tool.handler(args, thread_db, user_id)
                    except Exception:
                        try:
                            thread_db.rollback()
                        except Exception:
                            pass
                        raise
                    finally:
                        thread_db.close()

                result = await asyncio.wait_for(
                    asyncio.to_thread(_run_sync_in_thread),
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
