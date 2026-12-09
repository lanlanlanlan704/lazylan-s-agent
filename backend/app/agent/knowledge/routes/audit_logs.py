# 知识库审计日志（契约 5.27）：管理员查看最近操作。

from fastapi import Depends, Query

from app.agent.knowledge import audit_store
from app.agent.knowledge.routes.common import current_admin, ok


async def audit_logs(
    limit: int = Query(100, ge=1, le=500),
    admin: dict = Depends(current_admin),
):
    """查看上传、删除、重试、权限修改和重建记录。"""
    return ok({"items": audit_store.list_logs(limit)})
