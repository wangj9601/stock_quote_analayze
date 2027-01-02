"""内置 Agent Pydantic 请求/响应模型。"""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class PageContext(BaseModel):
    page: Optional[str] = None
    route_tab: Optional[str] = None
    stock_code: Optional[str] = None
    stock_name: Optional[str] = None
    board_code: Optional[str] = None
    strategy_tab: Optional[str] = None
    review_date: Optional[str] = None
    overlay_strategy: Optional[str] = None
    adj_type: Optional[str] = "qfq"


class ChatStreamRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    conversation_id: Optional[str] = None
    page_context: Optional[PageContext] = None
    thinking_mode: Optional[str] = Field(
        default=None,
        description="可选：auto | enabled | disabled，用于按需切换深度思考与极速响应",
    )


class FeedbackRequest(BaseModel):
    feedback: int = Field(..., ge=-1, le=1)


class ConversationSummary(BaseModel):
    id: str
    title: str
    page_context_json: Optional[Dict[str, Any]] = None
    created_at: str
    updated_at: str


class MessageItem(BaseModel):
    id: int
    role: str
    content: str
    cards_json: Optional[List[Dict[str, Any]]] = None
    tool_name: Optional[str] = None
    model: Optional[str] = None
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    latency_ms: Optional[int] = None
    feedback: Optional[int] = None
    created_at: str
