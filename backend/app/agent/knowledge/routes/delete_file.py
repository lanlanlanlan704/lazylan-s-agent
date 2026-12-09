# 删除知识库文件（契约 5.22）：管理员删除记录、向量块与原文。

from fastapi import Depends

from app.agent.knowledge import audit_store, ingest
from app.agent.knowledge.errors import KnowledgeError
from app.agent.knowledge.routes.common import current_admin, ok


def delete_file(doc_id: str, admin: dict = Depends(current_admin)):
    """按 doc_id 删除一篇文件。"""
    try:
        result = ingest.remove_doc(doc_id)
    except ingest.IngestError as exc:
        raise KnowledgeError(1004, str(exc)) from exc
    audit_store.record("delete", user_id=admin.get("user_id", ""), doc_id=doc_id)
    return ok(result)
