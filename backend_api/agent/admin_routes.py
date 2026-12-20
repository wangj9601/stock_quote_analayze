"""内置 Agent 管理端运营统计与审计日志路由。"""

from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend_api.agent.models import AgentConversation, AgentMessage, AgentToolLog
from backend_api.agent.config import get_agent_settings
from backend_api.agent.routes import _ensure_tables
from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_api.models import Admin

router = APIRouter(prefix="/api/admin/agent", tags=["管理端-内置Agent"])


@router.get("/stats")
def get_agent_stats(
    days: int = Query(7, ge=1, le=90),
    _admin: Admin = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    _ensure_tables()
    since = datetime.now() - timedelta(days=days)
    settings = get_agent_settings()

    conv_count = (
        db.query(func.count(AgentConversation.id))
        .filter(AgentConversation.created_at >= since)
        .scalar()
        or 0
    )
    msg_stats = (
        db.query(
            func.count(AgentMessage.id),
            func.coalesce(func.sum(AgentMessage.prompt_tokens), 0),
            func.coalesce(func.sum(AgentMessage.completion_tokens), 0),
            func.avg(AgentMessage.latency_ms),
        )
        .filter(
            AgentMessage.role == "assistant",
            AgentMessage.created_at >= since,
        )
        .first()
    )
    fb_up = (
        db.query(func.count(AgentMessage.id))
        .filter(AgentMessage.feedback == 1, AgentMessage.created_at >= since)
        .scalar()
        or 0
    )
    fb_down = (
        db.query(func.count(AgentMessage.id))
        .filter(AgentMessage.feedback == -1, AgentMessage.created_at >= since)
        .scalar()
        or 0
    )
    tool_rows = (
        db.query(
            AgentToolLog.tool_name,
            AgentToolLog.status,
            func.count(AgentToolLog.id),
            func.avg(AgentToolLog.duration_ms),
        )
        .filter(AgentToolLog.created_at >= since)
        .group_by(AgentToolLog.tool_name, AgentToolLog.status)
        .all()
    )
    tool_breakdown = [
        {
            "tool_name": name,
            "status": st,
            "count": int(cnt or 0),
            "avg_duration_ms": round(float(avg_d or 0), 1),
        }
        for name, st, cnt, avg_d in tool_rows
    ]

    return {
        "days": days,
        "enabled": settings.enabled,
        "configured": bool(settings.api_key),
        "model": settings.model,
        "conversations": int(conv_count),
        "assistant_messages": int(msg_stats[0] or 0) if msg_stats else 0,
        "prompt_tokens": int(msg_stats[1] or 0) if msg_stats else 0,
        "completion_tokens": int(msg_stats[2] or 0) if msg_stats else 0,
        "avg_latency_ms": round(float(msg_stats[3] or 0), 1) if msg_stats else 0.0,
        "feedback_up": int(fb_up),
        "feedback_down": int(fb_down),
        "tool_breakdown": tool_breakdown,
    }


@router.get("/logs")
def get_agent_tool_logs(
    limit: int = Query(50, ge=1, le=200),
    tool_name: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    _admin: Admin = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    _ensure_tables()
    q = db.query(AgentToolLog)
    if tool_name:
        q = q.filter(AgentToolLog.tool_name == tool_name)
    if status:
        q = q.filter(AgentToolLog.status == status)
    rows = q.order_by(AgentToolLog.id.desc()).limit(limit).all()
    return [
        {
            "id": r.id,
            "conversation_id": r.conversation_id,
            "user_id": r.user_id,
            "tool_name": r.tool_name,
            "args_json": r.args_json,
            "status": r.status,
            "duration_ms": r.duration_ms,
            "error_message": r.error_message,
            "created_at": r.created_at.isoformat(sep=" ", timespec="seconds"),
        }
        for r in rows
    ]
