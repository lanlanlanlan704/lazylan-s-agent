# 重试知识库文件：用已落盘的原文重新入库，不重新上传、不全量重建。

from fastapi import Depends

from app.agent.knowledge import audit_store, ingest
from app.agent.knowledge.errors import KnowledgeError
from app.agent.knowledge.routes.common import current_admin, ok


async def retry_file(doc_id: str, admin: dict = Depends(current_admin)):
    """重试一篇失败文件；已经入库的文件直接返回 skipped。"""
    try:
        result = ingest.retry_doc(doc_id)
    except ingest.IngestError as exc:
        raise KnowledgeError(1001, str(exc)) from exc
    audit_store.record("retry", user_id=admin.get("user_id", ""), doc_id=doc_id)
    return ok(result)


async def retry_failed_files(admin: dict = Depends(current_admin)):
    """批量重试所有失败文件，单个失败不影响其余文件。"""
    return ok({"items": ingest.retry_failed()})
