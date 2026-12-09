# 当前用户的跨会话长期记忆：GET /memories

from fastapi import Depends, Query

from app.agent import memory
from app.agent.chat.routes.deps import current_user, ok


def user_memories(
    user: dict = Depends(current_user),
    limit: int = Query(20, ge=1, le=100),
):
    """查看当前登录用户的跨会话长期记忆，按新到旧返回。"""
    return ok({"items": memory.list_user_memories(user["user_id"], limit)})
