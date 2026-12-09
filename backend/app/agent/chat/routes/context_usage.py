# 会话上下文用量：GET /sessions/{session_id}/context-usage
# 只读接口，返回估算值与生效阈值，不包含任何聊天正文。

from fastapi import Depends

from app.agent.chat import usage
from app.agent.chat.routes.deps import current_user, ok, owned_session


async def context_usage(
    session_id: str = Depends(owned_session),
    user: dict = Depends(current_user),
):
    """当前会话的上下文占用：已用 / 阈值 / 分类明细。"""
    return ok(usage.usage(session_id, user))
