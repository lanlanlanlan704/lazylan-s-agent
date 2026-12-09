# 文档修改模块的数据模型：用户上传/系统产出的文件。
# 表结构以这里为准；真实文件落在 DOC_WORKSPACE_DIR 下，库里只存相对路径。

from sqlalchemy import Float, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AgentFile(Base):
    """一个可被读取/修改的文档；parent_file_id 串起版本链。"""

    __tablename__ = "agent_files"

    __table_args__ = (
        Index("idx_agent_files_user_time", "user_id", "created_at"),
    )

    file_id: Mapped[str] = mapped_column(Text, primary_key=True)  # 文件id
    user_id: Mapped[str] = mapped_column(Text, nullable=False)    # 所属用户Id
    original_name: Mapped[str] = mapped_column(Text, nullable=False) # 原始名字
    ext: Mapped[str] = mapped_column(Text, nullable=False)           # 扩展名
    media_type: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    stored_path: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="upload")  # 来源 ：上传（默认）/系统产出
    parent_file_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    session_id: Mapped[str | None] = mapped_column(Text, nullable=True)  # 产出它的会话
    created_at: Mapped[float] = mapped_column(Float, nullable=False)

    def __repr__(self) -> str:
        return f"<AgentFile {self.file_id} {self.original_name}>"
