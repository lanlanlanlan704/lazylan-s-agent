# 生成文档：POST /files/generate（SSE，路由登记见 documents/router.py）

from fastapi import Depends

from app.agent.documents import service
from app.agent.documents.routes.deps import current_user, sse_response
from app.agent.documents.routes.schemas import DocRequest


async def generate_file(req: DocRequest, user: dict = Depends(current_user)):
    """按一句需求新建文档，以 SSE 推送工具调用过程与产出文件。

    "生成功能未开启"这类错误由 sse_response 在建立流之前抛出，
    最终由全局异常处理器翻成正常的 JSON 错误。
    """
    question = req.question.strip()
    if not question:
        raise service.DocumentError(1001, "参数错误")

    stream = service.generate(
        user,
        question,
        session_id=req.session_id,
        output_type=req.output_type,
        use_template=req.use_template,
    )
    return await sse_response(stream, "生成失败，请稍后重试")
