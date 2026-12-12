# 办公 Agent 的数据模型：会话 + 消息。
# 类似 Django 的 models.py，表结构以这里为准。

from sqlalchemy import Boolean, Float, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AgentSession(Base):
    """一次对话会话：标题、归属用户、创建/最后活跃时间。"""

    __tablename__ = "agent_sessions"

    #索引
    __table_args__ = (
        Index("idx_agent_sessions_user_time", "user_id", "updated_at"),
    )

    session_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)


class AgentChatRecord(Base):
    """一轮对话：用户问题 + 实际发给模型的完整输入 + 模型输出。"""

    __tablename__ = "agent_chat_records"

    __table_args__ = (
        Index("idx_agent_chat_session", "session_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    username: Mapped[str] = mapped_column(Text, nullable=False)
    user_message: Mapped[str] = mapped_column(Text, nullable=False)
    input: Mapped[str] = mapped_column(Text, nullable=False)
    output: Mapped[str | None] = mapped_column(Text, nullable=True)
    thinking: Mapped[str | None] = mapped_column(Text, nullable=True)
    tools_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    sources_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    grounding_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    trace_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 本轮产出的 Generative UI 卡片（[{widget_id, type, title, data}]），前端刷新历史时还原
    widgets_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)

    def __repr__(self) -> str:
        return f"<AgentChatRecord id={self.id} session={self.session_id}>"


class CompactionCheckpoint(Base):
    """一次上下文压缩的检查点：热摘要覆盖到哪条记录。

    只插入、不更新、不删除；同一会话取 created_at 最新的一条参与组装。
    """

    __tablename__ = "compaction_checkpoints"

    __table_args__ = (
        Index("idx_compaction_checkpoints_session", "session_id", "created_at"),
    )

    checkpoint_id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    end_message_id: Mapped[int] = mapped_column(Integer, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    covered_turns: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)

    def __repr__(self) -> str:
        return f"<CompactionCheckpoint {self.checkpoint_id} end={self.end_message_id}>"
