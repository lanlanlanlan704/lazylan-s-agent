# 上传知识库文件（契约 5.20）：管理员专用，multipart 上传后立即入库。

import tempfile
from pathlib import Path

from fastapi import Depends, File, Form, UploadFile

from app.agent import config
from app.agent.knowledge import audit_store, ingest, parsers
from app.agent.knowledge.errors import KnowledgeError
from app.agent.knowledge.routes.common import current_admin, ok


def _parse_roles(raw: str) -> list[str]:
    return [item.strip() for item in (raw or "").split(",") if item.strip()]


async def upload_file(
    file: UploadFile = File(...),
    title: str = Form(""),
    roles: str = Form(""),
    department: str = Form(""),
    allow_truncate: str = Form(""),
    group_id: str = Form(""),
    version_label: str = Form(""),
    grades: str = Form(""),
    effective_from: str = Form(""),
    effective_to: str = Form(""),
    replace_mode: str = Form(""),
    replace_doc_id: str = Form(""),
    admin: dict = Depends(current_admin),
):
    """上传 docx / pdf / xlsx / md / txt，校验大小后写入知识库。"""
    filename = Path(file.filename or "").name
    ext = Path(filename).suffix.lower()
    if ext not in parsers.SUPPORTED_EXTENSIONS:
        raise KnowledgeError(1001, f"不支持的文件类型：{ext or '无扩展名'}")

    truncate = (allow_truncate or "").strip().lower() in {"1", "true", "yes", "on"}
    limit = config.knowledge_max_file_mb() * 1024 * 1024
    handle = tempfile.NamedTemporaryFile(delete=False, suffix=ext)
    size = 0
    try:
        while True:
            block = await file.read(1024 * 1024)
            if not block:
                break
            size += len(block)
            if size > limit:
                raise KnowledgeError(1001, f"文件超过 {config.knowledge_max_file_mb()} MB")
            handle.write(block)
        handle.close()

        try:
            result = ingest.ingest_path(
                handle.name,
                title=title.strip() or None,
                roles=_parse_roles(roles),
                department=department.strip() or None,
                filename=filename,
                allow_truncate=truncate,
                group_id=group_id.strip() or None,
                version_label=version_label.strip() or None,
                grades=grades.strip() or None,
                effective_from=effective_from.strip() or None,
                effective_to=effective_to.strip() or None,
                replace_mode=replace_mode.strip() or "parallel",
                replace_doc_id=replace_doc_id.strip() or None,
            )
        except ingest.IngestTargetMissing as exc:
            raise KnowledgeError(1004, str(exc)) from exc
        except ingest.IngestError as exc:
            raise KnowledgeError(1001, str(exc)) from exc
        audit_store.record(
            "upload",
            user_id=admin.get("user_id", ""),
            doc_id=result.get("doc_id", ""),
            detail=f"上传 {filename}",
        )
        return ok(result)
    finally:
        handle.close()
        Path(handle.name).unlink(missing_ok=True)
