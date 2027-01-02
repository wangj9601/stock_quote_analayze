"""内置 Agent（AI 助手）FastAPI 路由。"""

from datetime import date, datetime
import logging
import time
from collections import defaultdict, deque
from threading import Lock
from typing import Deque, Dict, List

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend_api.agent.config import get_agent_settings
from backend_api.agent.models import AgentConversation, AgentMessage, AgentToolLog
from backend_api.agent.orchestrator import run_chat_stream, with_sse_heartbeat
from backend_api.agent.schemas import (
    ChatStreamRequest,
    ConversationSummary,
    FeedbackRequest,
    MessageItem,
)
from backend_api.agent.tools import build_default_registry
from backend_api.auth import get_current_user
from backend_api.database import Base, engine, get_db
from backend_api.models import FrontendPermission, User
from backend_api.permissions import get_effective_permission_codes

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/agent", tags=["内置 Agent"])

_rate_buckets: Dict[int, Deque[float]] = defaultdict(deque)
_rate_lock = Lock()
_active_streams: Dict[int, int] = defaultdict(int)
_active_streams_lock = Lock()
_MAX_CONCURRENT_STREAMS_PER_USER = 2
_tables_ensured = False


def _ensure_tables() -> None:
    """确保 Agent 相关表存在（幂等建表，便于快速部署）。"""
    global _tables_ensured
    if _tables_ensured:
        return
    try:
        Base.metadata.create_all(
            bind=engine,
            tables=[
                AgentConversation.__table__,
                AgentMessage.__table__,
                AgentToolLog.__table__,
            ],
            checkfirst=True,
        )
        _tables_ensured = True
    except Exception as exc:
        logger.warning("Agent 自动建表跳过/失败: %s", exc)


def _check_agent_permission(db: Session, user: User) -> None:
    """若权限表中已注册 channel.agent，则严格校验；未同步时默认放行已登录用户。"""
    perm_exists = (
        db.query(FrontendPermission.id)
        .filter(
            FrontendPermission.code == "channel.agent",
            FrontendPermission.is_active.is_(True),
        )
        .first()
    )
    if not perm_exists:
        return
    codes = get_effective_permission_codes(db, user)
    if "channel.agent" not in codes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="暂无内置 AI 助手（channel.agent）使用权限",
        )


def _check_rate_limit(user_id: int, limit_per_min: int) -> None:
    now = time.monotonic()
    cutoff = now - 60.0
    with _rate_lock:
        dq = _rate_buckets[user_id]
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= limit_per_min:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"请求过于频繁，每分钟最多 {limit_per_min} 次对话",
            )
        dq.append(now)


@router.get("/status")
def agent_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _ensure_tables()
    _check_agent_permission(db, current_user)
    settings = get_agent_settings()
    registry = build_default_registry()
    return {
        "enabled": settings.enabled,
        "configured": bool(settings.api_key),
        "model": settings.model,
        "tools": [
            {"name": t.name, "label": t.label, "description": t.description}
            for t in registry.list_tools()
        ],
    }


def _acquire_stream_slot(user_id: int, max_concurrent: int = _MAX_CONCURRENT_STREAMS_PER_USER) -> None:
    with _active_streams_lock:
        current = _active_streams[user_id]
        if current >= max_concurrent:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"当前已有 {current} 个对话正在生成中，请等待完成或先停止后再发送",
            )
        _active_streams[user_id] = current + 1


def _release_stream_slot(user_id: int) -> None:
    with _active_streams_lock:
        current = _active_streams.get(user_id, 0)
        if current <= 1:
            _active_streams.pop(user_id, None)
        else:
            _active_streams[user_id] = current - 1


@router.post("/chat/stream")
async def agent_chat_stream(
    body: ChatStreamRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _ensure_tables()
    _check_agent_permission(db, current_user)
    settings = get_agent_settings()
    _check_rate_limit(current_user.id, settings.rate_limit_per_minute)
    _acquire_stream_slot(current_user.id)

    # 传入 db=None 让编排器按需使用短事务 Session，避免长 SSE 流占用数据库连接池
    raw_stream = run_chat_stream(
        db=None,
        user_id=current_user.id,
        user_message=body.message,
        conversation_id=body.conversation_id,
        page_context=body.page_context,
        thinking_mode=body.thinking_mode,
    )
    heartbeat_stream = with_sse_heartbeat(raw_stream)

    async def _guarded_stream():
        try:
            async for chunk in heartbeat_stream:
                yield chunk
        finally:
            _release_stream_slot(current_user.id)

    return StreamingResponse(
        _guarded_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/conversations", response_model=List[ConversationSummary])
def list_conversations(
    limit: int = 30,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _ensure_tables()
    _check_agent_permission(db, current_user)
    rows = (
        db.query(AgentConversation)
        .filter(
            AgentConversation.user_id == current_user.id,
            AgentConversation.is_archived.is_(False),
        )
        .order_by(AgentConversation.updated_at.desc())
        .limit(max(1, min(100, limit)))
        .all()
    )
    return [
        ConversationSummary(
            id=r.id,
            title=r.title,
            page_context_json=r.page_context_json,
            created_at=r.created_at.isoformat(sep=" ", timespec="seconds"),
            updated_at=r.updated_at.isoformat(sep=" ", timespec="seconds"),
        )
        for r in rows
    ]


@router.get("/conversations/{conversation_id}/messages", response_model=List[MessageItem])
def get_conversation_messages(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _ensure_tables()
    _check_agent_permission(db, current_user)
    conv = (
        db.query(AgentConversation)
        .filter(
            AgentConversation.id == conversation_id,
            AgentConversation.user_id == current_user.id,
        )
        .first()
    )
    if not conv:
        raise HTTPException(status_code=404, detail="会话不存在")
    rows = (
        db.query(AgentMessage)
        .filter(
            AgentMessage.conversation_id == conversation_id,
            AgentMessage.role.in_(("user", "assistant")),
        )
        .order_by(AgentMessage.id.asc())
        .all()
    )
    return [
        MessageItem(
            id=r.id,
            role=r.role,
            content=r.content,
            cards_json=r.cards_json,
            tool_name=r.tool_name,
            model=r.model,
            prompt_tokens=r.prompt_tokens,
            completion_tokens=r.completion_tokens,
            latency_ms=r.latency_ms,
            feedback=r.feedback,
            created_at=r.created_at.isoformat(sep=" ", timespec="seconds"),
        )
        for r in rows
    ]


@router.delete("/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _ensure_tables()
    _check_agent_permission(db, current_user)
    conv = (
        db.query(AgentConversation)
        .filter(
            AgentConversation.id == conversation_id,
            AgentConversation.user_id == current_user.id,
        )
        .first()
    )
    if not conv:
        raise HTTPException(status_code=404, detail="会话不存在")
    conv.is_archived = True
    db.commit()
    return {"success": True}


@router.post("/messages/{message_id}/feedback")
def submit_feedback(
    message_id: int,
    body: FeedbackRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _ensure_tables()
    _check_agent_permission(db, current_user)
    msg = (
        db.query(AgentMessage)
        .join(AgentConversation, AgentMessage.conversation_id == AgentConversation.id)
        .filter(
            AgentMessage.id == message_id,
            AgentConversation.user_id == current_user.id,
        )
        .first()
    )
    if not msg:
        raise HTTPException(status_code=404, detail="消息不存在")
    msg.feedback = body.feedback
    db.commit()
    return {"success": True, "feedback": msg.feedback}


@router.post("/actions/confirm")
def confirm_agent_action(
    body: Dict[str, object],
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """执行经过用户手动点击确认的轻量写操作（绝不含自动下单）。"""
    _ensure_tables()
    _check_agent_permission(db, current_user)

    action_type = str(body.get("action_type") or "").strip()
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
    conversation_id = str(body.get("conversation_id") or "")
    card_id = str(body.get("card_id") or "")

    if action_type == "add_to_watchlist":
        # 若权限表已配置自选股添加权限，则严格校验
        wl_perm = (
            db.query(FrontendPermission.id)
            .filter(
                FrontendPermission.code == "channel.watchlist.tab.default.btn.add",
                FrontendPermission.is_active.is_(True),
            )
            .first()
        )
        if wl_perm:
            codes = get_effective_permission_codes(db, current_user)
            if "channel.watchlist.tab.default.btn.add" not in codes:
                raise HTTPException(status_code=403, detail="暂无添加自选股权限")

        stock_code = str(payload.get("stock_code") or "").strip()
        stock_name = str(payload.get("stock_name") or stock_code).strip()
        group_name = str(payload.get("group_name") or "default").strip()[:32] or "default"
        if not stock_code:
            raise HTTPException(status_code=400, detail="缺少 stock_code")

        from backend_api.models import Watchlist

        exists = (
            db.query(Watchlist)
            .filter(
                Watchlist.user_id == current_user.id,
                Watchlist.stock_code == stock_code,
            )
            .first()
        )
        if exists:
            msg_text = f"{stock_code} {stock_name} 已在自选股中"
            already = True
        else:
            row = Watchlist(
                user_id=current_user.id,
                stock_code=stock_code,
                stock_name=stock_name,
                group_name=group_name,
            )
            db.add(row)
            db.commit()
            msg_text = f"已将 {stock_code} {stock_name} 加入自选股分组「{group_name}」"
            already = False

        # 记录操作审计日志
        try:
            db.add(
                AgentToolLog(
                    conversation_id=conversation_id or "confirm_action",
                    user_id=current_user.id,
                    tool_name="confirm:add_to_watchlist",
                    args_json={"stock_code": stock_code, "group_name": group_name, "card_id": card_id},
                    status="ok",
                    duration_ms=0,
                )
            )
            db.commit()
        except Exception:
            db.rollback()

        # 同步更新历史消息中的卡片状态
        if conversation_id and card_id:
            try:
                msgs = (
                    db.query(AgentMessage)
                    .filter(
                        AgentMessage.conversation_id == conversation_id,
                        AgentMessage.role == "assistant",
                        AgentMessage.cards_json.isnot(None),
                    )
                    .all()
                )
                for m in msgs:
                    if not isinstance(m.cards_json, list):
                        continue
                    changed = False
                    new_cards = []
                    for c in m.cards_json:
                        if isinstance(c, dict) and c.get("card_id") == card_id:
                            nc = dict(c)
                            nc["status"] = "confirmed"
                            new_cards.append(nc)
                            changed = True
                        else:
                            new_cards.append(c)
                    if changed:
                        m.cards_json = new_cards
                        db.commit()
            except Exception:
                db.rollback()

        return {"success": True, "already_exists": already, "message": msg_text}

    if action_type == "propose_trade_plan":
        trade_perm = (
            db.query(FrontendPermission.id)
            .filter(
                FrontendPermission.code == "channel.trade",
                FrontendPermission.is_active.is_(True),
            )
            .first()
        )
        if trade_perm:
            codes = get_effective_permission_codes(db, current_user)
            if "channel.trade" not in codes:
                raise HTTPException(status_code=403, detail="暂无交易决策台（channel.trade）权限")

        stock_code = str(payload.get("stock_code") or "").strip()
        stock_name = str(payload.get("stock_name") or stock_code).strip()
        if not stock_code:
            raise HTTPException(status_code=400, detail="缺少 stock_code")

        from backend_api.models import TradeObserveStock

        plan_extra = {
            "entry_zone": str(payload.get("entry_zone") or "").strip()[:64],
            "stop_price": payload.get("stop_price"),
            "target_price": payload.get("target_price"),
            "logic": str(payload.get("logic") or "").strip()[:240],
            "confirmed_at": datetime.now().isoformat(timespec="seconds"),
        }
        exists = (
            db.query(TradeObserveStock)
            .filter(
                TradeObserveStock.user_id == current_user.id,
                TradeObserveStock.market == "CN",
                TradeObserveStock.code == stock_code,
                TradeObserveStock.source == "agent_plan",
            )
            .first()
        )
        if exists:
            exists.name = stock_name or exists.name
            exists.signal_date = date.today()
            exists.extra_json = plan_extra
            exists.updated_at = datetime.now()
            db.commit()
            msg_text = f"已更新 {stock_code} {stock_name} 的交易观察计划草稿"
            already = True
        else:
            row = TradeObserveStock(
                user_id=current_user.id,
                market="CN",
                code=stock_code,
                name=stock_name,
                source="agent_plan",
                signal_date=date.today(),
                extra_json=plan_extra,
            )
            db.add(row)
            db.commit()
            msg_text = f"已将 {stock_code} {stock_name} 的交易计划草稿记录至交易观察池（不含自动下单）"
            already = False

        try:
            db.add(
                AgentToolLog(
                    conversation_id=conversation_id or "confirm_action",
                    user_id=current_user.id,
                    tool_name="confirm:propose_trade_plan",
                    args_json={"stock_code": stock_code, "card_id": card_id, **plan_extra},
                    status="ok",
                    duration_ms=0,
                )
            )
            db.commit()
        except Exception:
            db.rollback()

        if conversation_id and card_id:
            try:
                msgs = (
                    db.query(AgentMessage)
                    .filter(
                        AgentMessage.conversation_id == conversation_id,
                        AgentMessage.role == "assistant",
                        AgentMessage.cards_json.isnot(None),
                    )
                    .all()
                )
                for m in msgs:
                    if not isinstance(m.cards_json, list):
                        continue
                    changed = False
                    new_cards = []
                    for c in m.cards_json:
                        if isinstance(c, dict) and c.get("card_id") == card_id:
                            nc = dict(c)
                            nc["status"] = "confirmed"
                            new_cards.append(nc)
                            changed = True
                        else:
                            new_cards.append(c)
                    if changed:
                        m.cards_json = new_cards
                        db.commit()
            except Exception:
                db.rollback()

        return {"success": True, "already_exists": already, "message": msg_text}

    raise HTTPException(status_code=400, detail=f"不支持的确认动作类型: {action_type}")

