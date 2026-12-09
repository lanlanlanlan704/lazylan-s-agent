# 知识库备份与恢复：LanceDB、原文目录、knowledge_files 记录。

import json
import shutil
import time
from pathlib import Path

from app.agent import config
from app.agent.knowledge import files_store


class BackupError(Exception):
    """备份或恢复失败。"""


def backup(target: str | Path) -> dict:
    """把当前索引、原文和文件记录复制到 target 下的时间戳目录。"""
    root = Path(target)
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = root / stamp
    dest.mkdir(parents=True, exist_ok=True)

    copied = []
    for name, source in (
        ("lancedb", config.lancedb_dir()),
        ("files", config.knowledge_files_dir()),
    ):
        if source.is_dir():
            shutil.copytree(source, dest / name, dirs_exist_ok=True)
            copied.append(name)

    records = files_store.list_files()
    (dest / "knowledge_files.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (dest / "manifest.json").write_text(
        json.dumps(
            {
                "created_at": time.time(),
                "files": len(records),
                "copied": copied,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return {"ok": True, "path": str(dest), "files": len(records), "copied": copied}


def restore(source: str | Path, *, force: bool = False) -> dict:
    """从备份目录恢复；需要 --force，恢复前会清空当前 knowledge_files。"""
    root = Path(source)
    manifest = root / "manifest.json"
    records_path = root / "knowledge_files.json"
    if not manifest.is_file() or not records_path.is_file():
        raise BackupError(f"不是有效的知识库备份目录：{root}")
    if not force:
        raise BackupError("恢复会覆盖当前索引与文件记录，请加 --force")

    for name in ("lancedb", "files"):
        src = root / name
        if src.is_dir():
            dest = config.lancedb_dir() if name == "lancedb" else config.knowledge_files_dir()
            shutil.copytree(src, dest, dirs_exist_ok=True)

    records = json.loads(records_path.read_text(encoding="utf-8"))
    files_store.delete_all()
    for record in records:
        files_store.create(
            doc_id=record["doc_id"],
            title=record.get("title", record.get("filename", "")),
            filename=record.get("filename", ""),
            source_type=record.get("source_type", ""),
            stored_path=record.get("stored_path", ""),
            content_hash=record.get("content_hash", ""),
            roles=record.get("roles") or [],
            size=int(record.get("size") or 0),
            department_id=record.get("department_id", ""),
            status=record.get("status") or files_store.STATUS_PENDING,
            doc_group_id=record.get("doc_group_id", ""),
            version_no=int(record.get("version_no") or 1),
            version_label=record.get("version_label", ""),
            applicable_grades=record.get("applicable_grades") or [],
            effective_from=record.get("effective_from", ""),
            effective_to=record.get("effective_to", ""),
            lifecycle_status=record.get("lifecycle_status") or "published",
            supersedes_doc_id=record.get("supersedes_doc_id", ""),
            normalized_hash=record.get("normalized_hash", ""),
            department_ids=record.get("department_ids") or [],
        )
        if record.get("status") == files_store.STATUS_INDEXED:
            files_store.mark_indexed(
                record["doc_id"],
                chunk_count=int(record.get("chunk_count") or 0),
                sections=record.get("sections") or [],
                parser_version=int(record.get("parser_version") or 0),
                ingest_summary=record.get("ingest_summary") or {},
            )
        elif record.get("status") == files_store.STATUS_FAILED:
            files_store.mark_failed(record["doc_id"], record.get("last_error", ""))
    return {"ok": True, "path": str(root), "files": len(records)}
