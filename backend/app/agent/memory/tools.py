# 记忆工具：模型只提交内容，用户身份由服务端上下文提供。
# 只保留用户级长期记忆；会话记忆已随滚动摘要方案下线。

from app.agent import memory
from app.agent.config import memory_user_enabled
from app.agent.documents.registry import ToolError, current_user, tool

MEMORY_TOOL_NAMES = ["remember"]


@tool
def remember(content: str) -> dict:
    """保存以后会话确实可能需要的用户事实或偏好。

    只有用户自己明确提供、未来会话仍可能用到的信息才可保存。不要保存一次性问题、
    临时安排、模型猜测、知识库已有的公共事实，也不要保存身份证、密码、手机号等
    敏感信息。content 只写简洁事实句，不要带“记住”命令文字。
    """
    user_id = current_user()
    if not user_id:
        raise ToolError("缺少当前用户上下文")
    if not memory_user_enabled():
        raise ToolError("用户长期记忆功能未开启")
    try:
        row = memory.remember_for_user(user_id, content)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    return {"memory": row, "message": "已保存为用户长期记忆"}
