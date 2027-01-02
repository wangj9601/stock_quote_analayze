"""内置 Agent（AI 助手）配置模块，参数均从环境变量 / .env 读取。"""

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

_project_root = Path(__file__).resolve().parent.parent.parent
if load_dotenv is not None:
    load_dotenv(_project_root / ".env", override=False)


def _env(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def _env_int(key: str, default: int) -> int:
    try:
        return int(os.getenv(key, str(default)))
    except ValueError:
        return default


def _env_float(key: str, default: float) -> float:
    try:
        return float(os.getenv(key, str(default)))
    except ValueError:
        return default


def _env_bool(key: str, default: bool = False) -> bool:
    v = (os.getenv(key) or "").lower().strip()
    if not v:
        return default
    return v in ("true", "1", "yes")


@dataclass(frozen=True)
class AgentSettings:
    enabled: bool
    api_key: str
    base_url: str
    model: str
    timeout_seconds: int
    max_tool_rounds: int
    tool_timeout_seconds: int
    temperature: float
    max_tokens: int
    rate_limit_per_minute: int
    thinking_mode: str = "auto"


def get_agent_settings() -> AgentSettings:
    base_url = _env("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    thinking_mode = _env("AGENT_THINKING_MODE", "auto").lower()
    if thinking_mode not in ("auto", "enabled", "disabled"):
        thinking_mode = "auto"
    return AgentSettings(
        enabled=_env_bool("AGENT_ENABLED", True),
        api_key=_env("DEEPSEEK_API_KEY", ""),
        base_url=base_url,
        model=_env("DEEPSEEK_MODEL", "deepseek-flash"),
        timeout_seconds=max(10, _env_int("AGENT_TIMEOUT_SECONDS", 180)),
        max_tool_rounds=max(1, min(12, _env_int("AGENT_MAX_TOOL_ROUNDS", 6))),
        tool_timeout_seconds=max(3, _env_int("AGENT_TOOL_TIMEOUT_SECONDS", 30)),
        temperature=max(0.0, min(1.5, _env_float("AGENT_TEMPERATURE", 0.2))),
        max_tokens=max(256, min(32768, _env_int("AGENT_MAX_TOKENS", 16384))),
        rate_limit_per_minute=max(5, _env_int("AGENT_RATE_LIMIT_PER_MINUTE", 20)),
        thinking_mode=thinking_mode,
    )


def get_project_root() -> Path:
    return _project_root
