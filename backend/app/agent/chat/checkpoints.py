# 压缩检查点的读写：只插入、不更新、不删除。
# 同一会话取 created_at 最新的一条参与上下文组装。

import secrets
import time

from app.agent.chat.models import CompactionCheckpoint
from app.database import get_session


def _new_id() -> str:
    return f"cp-{time.strftime('%Y%m%d')}-{secrets.token_hex(3)}"


def new_id() -> str:
    """预生成一个检查点 ID，供拼锚点用。"""
    return _new_id()


def _as_dict(row: CompactionCheckpoint) -> dict:
    return {
        "checkpoint_id": row.checkpoint_id,
        "session_id": row.session_id,
        "user_id": row.user_id,
        "end_message_id": row.end_message_id,
        "summary": row.summary,
        "covered_turns": row.covered_turns,
        "created_at": row.created_at,
    }


def latest(session_id: str) -> dict | None:
    """取会话的最新检查点；没有返回 None。"""
    with get_session() as db:
        row = (
            db.query(CompactionCheckpoint)
            .filter(CompactionCheckpoint.session_id == session_id)
            .order_by(CompactionCheckpoint.created_at.desc())
            .first()
        )
        return _as_dict(row) if row is not None else None


def save(
    user_id: str,
    session_id: str,
    summary: str,
    end_message_id: int,
    covered_turns: int,
    checkpoint_id: str | None = None,
) -> dict:
    """新增一条检查点；end_message_id 只允许单调增大。"""
    previous = latest(session_id)
    if previous is not None and end_message_id <= previous["end_message_id"]:
        raise ValueError("检查点范围没有前进")

    row = CompactionCheckpoint(
        checkpoint_id=checkpoint_id or _new_id(),
        session_id=session_id,
        user_id=user_id,
        end_message_id=end_message_id,
        summary=summary,
        covered_turns=covered_turns,
        created_at=time.time(),
    )
    with get_session() as db:
        db.add(row)
        db.commit()
        db.refresh(row)
        return _as_dict(row)


def delete_for_session(session_id: str) -> None:
    """删除会话时同步清理检查点。"""
    with get_session() as db:
        db.query(CompactionCheckpoint).filter(
            CompactionCheckpoint.session_id == session_id
        ).delete()
        db.commit()


def delete_from(session_id: str, from_record_id: int) -> int:
    """丢弃覆盖了从 from_record_id 起内容的检查点（原地替换时用）。

    锚点 ≥ from_record_id 的检查点，其摘要包含了即将被删除的轮次；
    更早的检查点不覆盖被删内容，可以安全保留。返回删除条数。
    """
    with get_session() as db:
        deleted = (
            db.query(CompactionCheckpoint)
            .filter(
                CompactionCheckpoint.session_id == session_id,
                CompactionCheckpoint.end_message_id >= from_record_id,
            )
            .delete(synchronize_session=False)
        )
        db.commit()
        return deleted
