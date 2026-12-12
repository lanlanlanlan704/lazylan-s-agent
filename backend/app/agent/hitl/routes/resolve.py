# 处理一条待审批写操作：POST /hitl/{action_id}/resolve（路由登记见 hitl/router.py）

from pydantic import BaseModel, Field
from fastapi import Depends

from app.agent.chat.routes.deps import current_user, ok
from app.agent.hitl import service


class ResolveRequest(BaseModel):
    """审批决定：approve 执行目标写操作，reject 只拒绝不执行。"""

    decision: str = Field(..., description="approve 或 reject")
    note: str = ""


async def resolve_action(
    action_id: str,
    req: ResolveRequest,
    user: dict = Depends(current_user),
):
    """确认执行或拒绝一条审批卡片。

    只有发起人本人或管理员能处理；重复点击返回 1001，不会执行两次。
    """
    data = service.resolve(action_id, req.decision, user, req.note or "")
    return ok(service.card_of(data))
