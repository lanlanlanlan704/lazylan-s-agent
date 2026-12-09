# 知识库文件列表（契约 5.21）：管理员查看已导入的文件、索引状态与版本信息。

from fastapi import Depends

from app.agent.knowledge import files_store, ingest
from app.agent.knowledge.routes.common import current_admin, ok
from app.auth import departments


def list_files(admin: dict = Depends(current_admin)):
    """返回全部文件记录；隐藏磁盘路径与内容哈希，前端用不到。"""
    items = ingest.list_docs()
    for item in items:
        item.pop("stored_path", None)
        item.pop("content_hash", None)
        item["department_name"] = departments.name_for(item.get("department_id"))
        item["version"] = files_store.version_info(item)
    return ok({"items": items, "total": len(items)})
