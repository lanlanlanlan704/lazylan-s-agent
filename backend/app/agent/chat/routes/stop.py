# 停止本轮回答（契约 5.23）：只置取消标志，真正退出由流式生成器的检查点完成。

from fastapi import Depends

from app.agent.chat import active_turns
from app.agent.chat.routes.deps import current_user, ok
from app.agent.chat.routes.schemas import StopRequest


async def stop_chat(req: StopRequest, user: dict = Depends(current_user)):
    """停止自己的轮次；不存在或不属于自己时返回 stopped=False（幂等）。"""
    stopped = active_turns.cancel(req.turn_id, user["user_id"])
    return ok({"stopped": stopped})
