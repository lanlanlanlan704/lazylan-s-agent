# 会话历史消息：GET /sessions/{session_id}/messages（路由登记见 chat/router.py）

from fastapi import Depends, Query

from app.agent.chat import store
from app.agent.chat.routes.deps import ok, owned_session


def session_messages(
    session_id: str = Depends(owned_session),
    limit: int = Query(20, ge=1, le=100),
    before_id: int | None = Query(None, ge=1),
):
    """某个会话的历史消息，按时间升序；before_id 用于上滑加载更早的记录。"""
    items, has_more = store.recent_records(session_id, limit, before_id)
    return ok({"items": items, "has_more": has_more})
