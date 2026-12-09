# 修改文档：POST /files/{file_id}/edit（SSE，路由登记见 documents/router.py）

from fastapi import Depends

from app.agent.documents import service
from app.agent.documents.routes.deps import current_user, sse_response
from app.agent.documents.routes.schemas import DocRequest


async def edit_file(file_id: str, req: DocRequest, user: dict = Depends(current_user)):
    """按用户指令修改文档，以 SSE 推送工具调用过程与最终结果。

    改的是副本：service.edit 先复制一份工作文件，原文件不动，
    产出新版本后用 parent_file_id 串成版本链。
    """
    question = req.question.strip()
    if not question:
        raise service.DocumentError(1001, "参数错误")

    stream = service.edit(user, file_id, question, session_id=req.session_id)
    return await sse_response(stream, "修改失败，请稍后重试")
