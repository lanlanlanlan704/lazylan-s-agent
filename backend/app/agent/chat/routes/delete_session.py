# 删除会话：DELETE /sessions/{session_id}（路由登记见 chat/router.py）

from fastapi import Depends

from app.agent.chat import service
from app.agent.chat.routes.deps import current_user, ok, owned_session


def delete_session(
    session_id: str = Depends(owned_session),
    user: dict = Depends(current_user),
):
    """删除会话及其全部消息。"""
    service.delete_session(user["user_id"], session_id)
    return ok()
