# 图像附件的读写：一轮对话用了哪些图片，按记录 ID 关联。

import time

from app.agent.documents.models import AgentFile
from app.agent.vision.models import AgentChatAttachment
from app.database import get_session


def save_attachments(
    record_id: int,
    session_id: str,
    user_id: str,
    file_ids: list[str],
) -> None:
    """保存一轮对话的图片关联；没有图片时什么都不做。"""
    if not file_ids:
        return

    now = time.time()
    with get_session() as db:
        for file_id in file_ids:
            db.add(
                AgentChatAttachment(
                    record_id=record_id,
                    session_id=session_id,
                    user_id=user_id,
                    file_id=file_id,
                    created_at=now,
                )
            )
        db.commit()


def attachments_for_records(record_ids: list[int]) -> dict[int, list[dict]]:
    """按记录 ID 批量取附件元数据（不含二进制）。"""
    if not record_ids:
        return {}

    with get_session() as db:
        rows = (
            db.query(AgentChatAttachment, AgentFile)
            .join(AgentFile, AgentFile.file_id == AgentChatAttachment.file_id)
            .filter(AgentChatAttachment.record_id.in_(record_ids))
            .order_by(AgentChatAttachment.id)
            .all()
        )

    result: dict[int, list[dict]] = {}
    for attachment, file_row in rows:
        result.setdefault(attachment.record_id, []).append(
            {
                "file_id": file_row.file_id,
                "name": file_row.original_name,
                "size": file_row.size,
            }
        )
    return result


def delete_for_session(session_id: str) -> None:
    """删除会话时一并清理附件关联。"""
    with get_session() as db:
        db.query(AgentChatAttachment).filter(
            AgentChatAttachment.session_id == session_id
        ).delete()
        db.commit()


def delete_for_records(record_ids: list[int]) -> None:
    """原地替换时清掉被删轮次的图片关联；文件本身留在用户文件区。"""
    if not record_ids:
        return
    with get_session() as db:
        db.query(AgentChatAttachment).filter(
            AgentChatAttachment.record_id.in_(record_ids)
        ).delete(synchronize_session=False)
        db.commit()
