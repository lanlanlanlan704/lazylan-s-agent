# 知识库文档族列表（契约 5.31）：管理员查看每组版本时间线。

from fastapi import Depends

from app.agent.knowledge import files_store
from app.agent.knowledge.routes.common import current_admin, ok


def list_groups(admin: dict = Depends(current_admin)):
    """返回全部 doc_group_id 及其版本列表，按组内 version_no 排序。"""
    return ok({"items": files_store.list_groups()})
