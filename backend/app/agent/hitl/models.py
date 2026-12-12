# HITL 审批流数据模型：一条待人工确认的写操作。
# 类似 Django 的 models.py，表结构以这里为准。

from sqlalchemy import Float, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

# 审批状态：pending 待处理，approved / rejected 为人工结论，
# expired 超时未处理，failed 审批通过但执行目标工具时失败
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_EXPIRED = "expired"
STATUS_FAILED = "failed"

STATUSES = {STATUS_PENDING, STATUS_APPROVED, STATUS_REJECTED, STATUS_EXPIRED, STATUS_FAILED}


class AgentPendingAction(Base):
    """一次需要人工审批的写操作：发起人、目标工具、参数、风险与处理结果。"""

    __tablename__ = "agent_pending_actions"

    __table_args__ = (
        Index("idx_agent_pending_session", "session_id", "id"),
        Index("idx_agent_pending_user_status", "user_id", "status"),
        Index("idx_agent_pending_record", "record_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    record_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_role: Mapped[str] = mapped_column(Text, nullable=False, default="")
    username: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    args_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    risk_level: Mapped[str] = mapped_column(Text, nullable=False, default="medium")
    status: Mapped[str] = mapped_column(Text, nullable=False, default=STATUS_PENDING)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    resolved_by: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    resolved_at: Mapped[float | None] = mapped_column(Float, nullable=True)

    def __repr__(self) -> str:
        return f"<AgentPendingAction {self.id} {self.tool_name} {self.status}>"
