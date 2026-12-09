# 修改知识库文件元信息：标题 / 可见角色 / 学院 / 版本字段（契约 5.26）。
# 版本字段只更新 SQLite 与 LanceDB 冗余列，不重新解析、不重算向量。

from pydantic import BaseModel

from fastapi import Depends

from app.agent.knowledge import audit_store, ingest, versions
from app.agent.knowledge.errors import KnowledgeError
from app.agent.knowledge.routes.common import current_admin, ok


class UpdateFileBody(BaseModel):
    title: str | None = None
    roles: list[str] | None = None
    department: str | None = None
    version_label: str | None = None
    applicable_grades: list[str] | str | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    lifecycle_status: str | None = None


async def update_file(doc_id: str, body: UpdateFileBody, admin: dict = Depends(current_admin)):
    """只改元信息，不重新解析；学院留空表示全校公开。"""
    try:
        result = ingest.update_doc_meta(
            doc_id,
            title=body.title,
            roles=body.roles,
            department=body.department,
            version_label=body.version_label,
            applicable_grades=body.applicable_grades,
            effective_from=body.effective_from,
            effective_to=body.effective_to,
            lifecycle_status=body.lifecycle_status,
        )
    except ingest.IngestTargetMissing as exc:
        raise KnowledgeError(1004, str(exc)) from exc
    except ingest.IngestError as exc:
        raise KnowledgeError(1001, str(exc)) from exc
    audit_store.record("update", user_id=admin.get("user_id", ""), doc_id=doc_id, detail="修改可见范围")
    return ok(result)
