# 批量上传知识库文件（契约 5.28）：一次提交多个文件，逐个入库。

import tempfile
from pathlib import Path

from fastapi import Depends, File, Form, UploadFile

from app.agent import config
from app.agent.knowledge import audit_store, ingest, parsers
from app.agent.knowledge.errors import KnowledgeError
from app.agent.knowledge.routes.common import current_admin, ok

MAX_BATCH = 20


def _roles(raw: str) -> list[str]:
    return [item.strip() for item in (raw or "").split(",") if item.strip()]


async def batch_upload(
    files: list[UploadFile] = File(...),
    roles: str = Form(""),
    department: str = Form(""),
    allow_truncate: str = Form(""),
    grades: str = Form(""),
    effective_from: str = Form(""),
    effective_to: str = Form(""),
    admin: dict = Depends(current_admin),
):
    """批量上传；单个文件失败不影响其余文件，全文索引在全部写入后统一重建一次。"""
    if not files:
        raise KnowledgeError(1001, "请至少选择一个文件")
    if len(files) > MAX_BATCH:
        raise KnowledgeError(1001, f"一次最多上传 {MAX_BATCH} 个文件")

    truncate = (allow_truncate or "").strip().lower() in {"1", "true", "yes", "on"}
    limit = config.knowledge_max_file_mb() * 1024 * 1024
    results: list[dict] = []
    changed = False
    with tempfile.TemporaryDirectory() as tmp:
        for index, upload in enumerate(files):
            filename = Path(upload.filename or "").name
            ext = Path(filename).suffix.lower()
            if not filename or ext not in parsers.SUPPORTED_EXTENSIONS:
                results.append(
                    {"ok": False, "file": filename, "error": f"不支持的文件类型：{ext or '无扩展名'}"}
                )
                continue

            path = Path(tmp) / f"{index}{ext}"
            size = 0
            try:
                with path.open("wb") as handle:
                    while True:
                        block = await upload.read(1024 * 1024)
                        if not block:
                            break
                        size += len(block)
                        if size > limit:
                            raise ValueError(f"文件超过 {config.knowledge_max_file_mb()} MB")
                        handle.write(block)
                result = ingest.ingest_path(
                    path,
                    roles=_roles(roles),
                    department=department.strip() or None,
                    filename=filename,
                    allow_truncate=truncate,
                    refresh_fts=False,
                    grades=grades.strip() or None,
                    effective_from=effective_from.strip() or None,
                    effective_to=effective_to.strip() or None,
                )
                changed = changed or not result.get("skipped")
                results.append({"ok": True, "file": filename, **result})
                audit_store.record(
                    "upload",
                    user_id=admin.get("user_id", ""),
                    doc_id=result.get("doc_id", ""),
                    detail=f"批量上传 {filename}",
                )
            except Exception as exc:
                results.append({"ok": False, "file": filename, "error": str(exc)})

    if changed:
        ingest.refresh_fts_index()
    return ok({"items": results})
