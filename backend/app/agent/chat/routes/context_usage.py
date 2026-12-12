# 会话上下文用量：GET /sessions/{session_id}/context-usage
# 只读接口，返回估算值与生效阈值，不包含任何聊天正文。

from fastapi import Depends

from app.agent.chat import usage
from app.agent.chat.routes.deps import current_user, ok, owned_session


async def context_usage(
    session_id: str = Depends(owned_session),
    user: dict = Depends(current_user),
):
    """当前会话的上下文占用：已用 / 阈值 / 分类明细，附最近一轮真实用量与会话累计 token。"""
    data = usage.usage(session_id, user)
    # 追加字段不改动原有 used_tokens / breakdown，前端旧逻辑不受影响
    data["last_turn_usage"] = usage.last_turn_usage(session_id)
    data["session_tokens"] = usage.session_tokens(session_id)
    return ok(data)
