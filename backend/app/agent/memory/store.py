# 用户记忆的存储能力。
# 会话记忆与滚动摘要已下线（见开发文档第 1 节）。

import time

from sqlalchemy.exc import IntegrityError

from app.agent.memory.models import AgentUserMemory
from app.database import get_session


def _user_memory_as_dict(row: AgentUserMemory) -> dict:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "content": row.content,
        "created_at": row.created_at,
    }


def save_user_memory(user_id: str, content: str, max_items: int) -> dict:
    """保存用户级长期记忆；完全重复时返回已有行，并清理超出上限的旧记录。"""
    with get_session() as db:
        existing = (
            db.query(AgentUserMemory)
            .filter(
                AgentUserMemory.user_id == user_id,
                AgentUserMemory.content == content,
            )
            .first()
        )
        if existing is not None:
            return _user_memory_as_dict(existing)

        row = AgentUserMemory(
            user_id=user_id,
            content=content,
            created_at=time.time(),
        )
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            # 并发请求可能同时通过上面的查重；唯一索引兜底后读取胜出的记录。
            db.rollback()
            existing = (
                db.query(AgentUserMemory)
                .filter(
                    AgentUserMemory.user_id == user_id,
                    AgentUserMemory.content == content,
                )
                .first()
            )
            if existing is None:
                raise
            return _user_memory_as_dict(existing)

        db.refresh(row)
        result = _user_memory_as_dict(row)

        stale_ids = [
            item.id
            for item in (
                db.query(AgentUserMemory)
                .filter(AgentUserMemory.user_id == user_id)
                .order_by(AgentUserMemory.created_at.desc(), AgentUserMemory.id.desc())
                .offset(max_items)
                .all()
            )
        ]
        if stale_ids:
            (
                db.query(AgentUserMemory)
                .filter(AgentUserMemory.id.in_(stale_ids))
                .delete(synchronize_session=False)
            )
            db.commit()
        return result


def list_user_memories(user_id: str, limit: int) -> list[dict]:
    """按新到旧读取当前用户的跨会话长期记忆。"""
    with get_session() as db:
        rows = (
            db.query(AgentUserMemory)
            .filter(AgentUserMemory.user_id == user_id)
            .order_by(AgentUserMemory.created_at.desc(), AgentUserMemory.id.desc())
            .limit(limit)
            .all()
        )
        return [_user_memory_as_dict(row) for row in rows]


def delete_user_memory(user_id: str, memory_id: int) -> bool:
    """删除一条属于当前用户的跨会话长期记忆。"""
    with get_session() as db:
        deleted = (
            db.query(AgentUserMemory)
            .filter(
                AgentUserMemory.id == memory_id,
                AgentUserMemory.user_id == user_id,
            )
            .delete()
        )
        db.commit()
        return bool(deleted)
