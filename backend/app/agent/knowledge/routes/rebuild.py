# 知识库重建任务（契约 5.29）：后台执行，返回任务 ID 供轮询进度。

from fastapi import Depends

from app.agent.knowledge import audit_store, rebuild_task
from app.agent.knowledge.errors import KnowledgeError
from app.agent.knowledge.routes.common import current_admin, ok


async def start_rebuild(admin: dict = Depends(current_admin)):
    task = rebuild_task.start_rebuild(admin.get("user_id", ""))
    audit_store.record("rebuild", user_id=admin.get("user_id", ""), detail="开始重建")
    return ok(task)


async def rebuild_status(task_id: str, admin: dict = Depends(current_admin)):
    task = rebuild_task.status(task_id)
    if task is None:
        raise KnowledgeError(1004, f"任务不存在：{task_id}")
    return ok(task)
