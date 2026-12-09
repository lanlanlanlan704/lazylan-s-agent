# 删除当前用户的一条跨会话长期记忆：DELETE /memories/{memory_id}

from fastapi import Depends

from app.agent import memory
from app.agent.chat import service
from app.agent.chat.routes.deps import current_user, ok


def delete_user_memory(memory_id: int, user: dict = Depends(current_user)):
    """删除当前用户自己的长期记忆；别人的记录按不存在处理。"""
    if not memory.delete_user_memory(user["user_id"], memory_id):
        raise service.ChatError(1004, "记忆不存在")
    return ok()
