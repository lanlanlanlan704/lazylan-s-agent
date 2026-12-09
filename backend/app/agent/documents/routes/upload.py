# 上传文档：POST /files（路由登记见 documents/router.py）

from fastapi import Depends, File, Form, UploadFile

from app.agent.documents import service
from app.agent.documents.routes.deps import current_user, ok


async def upload_file(
    file: UploadFile = File(...),
    session_id: str | None = Form(None),
    user: dict = Depends(current_user),
):
    """上传一个文档，返回文件信息。"""
    # 一次性读进内存；格式白名单、大小上限、能否解析都在 service.upload 里校验
    content = await file.read()
    return ok(service.upload(user, file.filename or "", content, session_id=session_id))
