"""调度规则校验、触发器构造与可读化描述。"""

from __future__ import annotations

from typing import Any, Optional, Tuple

from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

TZ = "Asia/Shanghai"
MIN_INTERVAL_SECONDS = 30
_CRON_FIELDS = {"year", "month", "day", "week", "day_of_week", "hour", "minute", "second"}
_VALID_TRIGGERS = ("cron", "interval", "manual")


def validate_schedule(
    trigger_type: str,
    cron_expr: Optional[dict],
    interval_seconds: Optional[int],
) -> None:
    """校验调度规则，非法抛 ValueError。"""
    if trigger_type not in _VALID_TRIGGERS:
        raise ValueError(f"不支持的触发类型: {trigger_type}")
    if trigger_type == "manual":
        return
    if trigger_type == "interval":
        if interval_seconds is None or int(interval_seconds) < MIN_INTERVAL_SECONDS:
            raise ValueError(f"间隔秒数不得小于 {MIN_INTERVAL_SECONDS}")
        return
    # cron
    if not cron_expr:
        raise ValueError("cron 触发必须提供 cron_expr")
    unknown = set(cron_expr) - _CRON_FIELDS
    if unknown:
        raise ValueError(f"cron_expr 含未知字段: {sorted(unknown)}")
    try:
        CronTrigger(timezone=TZ, **{k: v for k, v in cron_expr.items() if v not in (None, "")})
    except Exception as e:  # APScheduler 抛 ValueError/TypeError
        raise ValueError(f"cron 表达式非法: {e}") from e


def build_trigger(job: Any):
    """按任务定义构造 APScheduler 触发器；manual 返回 None。"""
    if job.trigger_type == "cron":
        expr = {k: v for k, v in (job.cron_expr or {}).items() if v not in (None, "")}
        return CronTrigger(timezone=TZ, **expr)
    if job.trigger_type == "interval":
        return IntervalTrigger(seconds=int(job.interval_seconds), timezone=TZ)
    return None


_DOW_TEXT = {
    "mon-fri": "周一至周五",
    "mon-sun": "每天",
    "*": "每天",
    "sat": "周六",
    "sun": "周日",
    "mon": "周一",
    "tue": "周二",
    "wed": "周三",
    "thu": "周四",
    "fri": "周五",
}


def describe_schedule(job: Any) -> str:
    """将调度规则转为中文可读文本。"""
    if job.trigger_type == "manual":
        return "仅手动触发"
    if job.trigger_type == "interval":
        sec = int(job.interval_seconds or 0)
        if sec % 3600 == 0:
            return f"每 {sec // 3600} 小时"
        if sec % 60 == 0:
            return f"每 {sec // 60} 分钟"
        return f"每 {sec} 秒"
    e = job.cron_expr or {}
    parts = []
    if e.get("month") not in (None, "", "*"):
        parts.append(f"{e['month']} 月")
    if e.get("day") not in (None, "", "*"):
        parts.append(f"{e['day']} 日")
    dow = e.get("day_of_week")
    if dow not in (None, ""):
        parts.append(_DOW_TEXT.get(str(dow), str(dow)))
    hour = e.get("hour")
    minute = e.get("minute", 0)
    if hour in (None, ""):
        parts.append(f"每小时第 {minute} 分")
    else:
        try:
            parts.append(f"{int(hour):02d}:{int(minute):02d}")
        except (TypeError, ValueError):
            parts.append(f"{hour} 时 {minute} 分")
    return " ".join(parts) or "cron"


def should_skip_holiday(policy: Optional[str]) -> Tuple[bool, str]:
    """休市跳过判定，复用采集流程的 session_guard。返回 (是否跳过, 原因)。"""
    p = (policy or "NONE").upper()
    if p == "NONE":
        return False, ""
    from backend_core.data_collectors.workflow.session_guard import should_skip_for_holiday

    return should_skip_for_holiday(p)
