# 会话列表：GET /sessions（路由登记见 chat/router.py）

from fastapi import Depends, Query

from app.agent.chat import store
from app.agent.chat.routes.deps import current_user, ok


def list_sessions(
    user: dict = Depends(current_user),
    limit: int = Query(20, ge=1, le=100),
):
    """当前用户的会话列表，按最后活跃时间倒序。"""
    items, has_more = store.list_sessions(user["user_id"], limit)
    return ok({"items": items, "has_more": has_more})
