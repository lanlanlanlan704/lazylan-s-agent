# 图像附件表：记录某一轮对话用了哪些图片。
# 图片本身仍在 agent_files + data/workspace，这里只存关联。

from sqlalchemy import Float, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AgentChatAttachment(Base):
    """一轮问答与图片的关联。"""

    __tablename__ = "agent_chat_attachments"

    __table_args__ = (
        Index("idx_agent_chat_attachments_record", "record_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    record_id: Mapped[int] = mapped_column(Integer, nullable=False)
    session_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)

    def __repr__(self) -> str:
        return f"<AgentChatAttachment record={self.record_id} file={self.file_id}>"
