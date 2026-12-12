# 待处理审批列表：GET /hitl/pending（路由登记见 hitl/router.py）

from fastapi import Depends, Query

from app.agent.chat.routes.deps import current_user, ok
from app.agent.hitl import service


async def list_pending(
    user: dict = Depends(current_user),
    session_id: str | None = Query(None),
    include_all: bool = Query(False),
):
    """列出待审批卡片：默认只返回自己的；管理员传 include_all=true 可看全部。

    切换会话或刷新页面后，前端用该接口补拉未处理的卡片。
    """
    items = service.pending_list(user, session_id=session_id, include_all=include_all)
    return ok({"items": [service.card_of(item) for item in items]})
