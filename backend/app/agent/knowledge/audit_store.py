# 知识库审计日志：记录上传、删除、重试、权限修改和重建操作。

import time

from sqlalchemy import Float, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, get_engine, get_session


class KnowledgeAuditLog(Base):
    __tablename__ = "knowledge_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    action: Mapped[str] = mapped_column(Text, nullable=False)
    doc_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[float] = mapped_column(Float, nullable=False)


def ensure_schema() -> None:
    """按需建表；审计表很轻，不放进 app.database 的公共模型列表。"""
    Base.metadata.create_all(bind=get_engine(), tables=[KnowledgeAuditLog.__table__])


def record(action: str, *, user_id: str = "", doc_id: str = "", detail: str = "") -> None:
    """写一条审计日志；失败只记日志，不影响主流程。"""
    try:
        ensure_schema()
        with get_session() as session:
            session.add(
                KnowledgeAuditLog(
                    user_id=user_id or "",
                    action=action,
                    doc_id=doc_id or "",
                    detail=(detail or "")[:2000],
                    created_at=time.time(),
                )
            )
            session.commit()
    except Exception:
        import logging

        logging.getLogger(__name__).exception("knowledge audit record failed")


def list_logs(limit: int = 100) -> list[dict]:
    ensure_schema()
    with get_session() as session:
        rows = (
            session.query(KnowledgeAuditLog)
            .order_by(KnowledgeAuditLog.created_at.desc(), KnowledgeAuditLog.id.desc())
            .limit(max(1, min(500, limit)))
            .all()
        )
        return [
            {
                "id": row.id,
                "user_id": row.user_id,
                "action": row.action,
                "doc_id": row.doc_id,
                "detail": row.detail,
                "created_at": row.created_at,
            }
            for row in rows
        ]
