# 文件列表：GET /files（路由登记见 documents/router.py）

from fastapi import Depends, Query

from app.agent.documents import service
from app.agent.documents.routes.deps import current_user, ok


def list_files(
    user: dict = Depends(current_user),
    limit: int = Query(20, ge=1, le=100),
):
    """当前用户的文档列表，按上传时间倒序。"""
    # limit 的范围由 Query(ge=1, le=100) 兜住，越界 FastAPI 自己返回 1001
    return ok(service.list_files(user, limit))
