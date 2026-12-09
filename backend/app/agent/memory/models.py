# 用户记忆数据模型：跨会话生效的长期事实。

from sqlalchemy import Float, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AgentUserMemory(Base):
    """跟随用户、跨会话生效的一条长期记忆。"""

    __tablename__ = "agent_user_memories"

    __table_args__ = (
        Index("uq_agent_user_memories", "user_id", "content", unique=True),
        Index("idx_agent_user_memories_user_time", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
