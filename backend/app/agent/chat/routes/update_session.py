# 会话改名 / 置顶：PATCH /sessions/{session_id}（路由登记见 chat/router.py）

from fastapi import Depends

from app.agent.chat import service, store
from app.agent.chat.routes.deps import ok, owned_session
from app.agent.chat.routes.schemas import SessionUpdateRequest


def update_session(
    req: SessionUpdateRequest,
    session_id: str = Depends(owned_session),
):
    """修改会话标题和/或置顶状态。"""
    if req.title is None and req.pinned is None:
        raise service.ChatError(1001, "参数错误")

    title = None
    if req.title is not None:
        title = req.title.strip()
        if not title:
            raise service.ChatError(1001, "参数错误")

    return ok(store.update_session(session_id, title=title, pinned=req.pinned))
