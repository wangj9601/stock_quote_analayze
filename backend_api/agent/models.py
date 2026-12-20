"""内置 Agent 数据库 ORM 模型。"""

from datetime import datetime
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.orm import relationship

from backend_api.database import Base


class AgentConversation(Base):
    """Agent 会话表。"""

    __tablename__ = "agent_conversations"

    id = Column(String(36), primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    title = Column(String(120), nullable=False, default="新对话")
    page_context_json = Column(JSON, nullable=True)
    is_archived = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    messages = relationship(
        "AgentMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="AgentMessage.id.asc()",
    )


class AgentMessage(Base):
    """Agent 消息表。"""

    __tablename__ = "agent_messages"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    conversation_id = Column(
        String(36),
        ForeignKey("agent_conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role = Column(String(16), nullable=False)  # user | assistant | tool
    content = Column(Text, nullable=False, default="")
    cards_json = Column(JSON, nullable=True)
    tool_calls_json = Column(JSON, nullable=True)
    tool_name = Column(String(64), nullable=True)
    model = Column(String(64), nullable=True)
    prompt_tokens = Column(Integer, nullable=True)
    completion_tokens = Column(Integer, nullable=True)
    latency_ms = Column(Integer, nullable=True)
    feedback = Column(SmallInteger, nullable=True)  # 1=赞, -1=踩
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    conversation = relationship("AgentConversation", back_populates="messages")


class AgentToolLog(Base):
    """Agent 工具调用审计表。"""

    __tablename__ = "agent_tool_logs"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    conversation_id = Column(String(36), nullable=False, index=True)
    message_id = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=True)
    user_id = Column(Integer, nullable=False, index=True)
    tool_name = Column(String(64), nullable=False, index=True)
    args_json = Column(JSON, nullable=True)
    status = Column(String(16), nullable=False)  # ok | error | denied | timeout
    duration_ms = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
