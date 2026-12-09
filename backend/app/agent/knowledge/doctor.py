# 一致性巡检：核对 SQLite 记录、磁盘原文与 LanceDB 块三端是否一致。
# 只读为主，清理孤儿块需要显式确认。

import logging
from pathlib import Path

from app.agent.knowledge import files_store, store

logger = logging.getLogger(__name__)


def _chunk_doc_ids() -> dict[str, int]:
    """LanceDB 中每个 doc_id 的块数；索引不存在时返回空。"""
    if not store.exists():
        return {}
    try:
        rows = store.open_table().to_arrow().column("doc_id").to_pylist()
    except Exception:
        logger.exception("list chunk doc ids failed")
        return {}
    counts: dict[str, int] = {}
    for doc_id in rows:
        counts[doc_id] = counts.get(doc_id, 0) + 1
    return counts


def diagnose() -> dict:
    """巡检三端一致性，返回问题清单与建议动作，不做任何修改。"""
    records = files_store.list_files()
    chunk_counts = _chunk_doc_ids()
    record_ids = {record["doc_id"] for record in records}

    missing_files = []
    chunk_mismatch = []
    outdated = []
    for record in records:
        if record["status"] == files_store.STATUS_INDEXED:
            path = Path(files_store.stored_file_path(record))
            if not path.is_file():
                missing_files.append({"doc_id": record["doc_id"], "path": str(path)})
            actual = chunk_counts.get(record["doc_id"], 0)
            if actual != record["chunk_count"]:
                chunk_mismatch.append(
                    {
                        "doc_id": record["doc_id"],
                        "recorded": record["chunk_count"],
                        "actual": actual,
                    }
                )
        try:
            from app.agent.knowledge import parsers

            if record["parser_version"] < parsers.PARSER_VERSION:
                outdated.append(
                    {
                        "doc_id": record["doc_id"],
                        "parser_version": record["parser_version"],
                        "current": parsers.PARSER_VERSION,
                    }
                )
        except Exception:
            pass

    orphans = sorted(set(chunk_counts) - record_ids)

    # 版本链：supersedes_doc_id 指向不存在或不同组的记录
    by_id = {record["doc_id"]: record for record in records}
    broken_chain = []
    for record in records:
        target = record.get("supersedes_doc_id") or ""
        if not target:
            continue
        previous = by_id.get(target)
        if previous is None:
            broken_chain.append({"doc_id": record["doc_id"], "supersedes": target, "reason": "目标不存在"})
        elif previous.get("doc_group_id") != record.get("doc_group_id"):
            broken_chain.append({"doc_id": record["doc_id"], "supersedes": target, "reason": "不同文档族"})

    # 同组重复版本号（唯一索引缺失时会出现的兜底检查）
    def _duplicate_versions() -> list[dict]:
        seen: dict[tuple[str, int], list[str]] = {}
        for record in records:
            key = (record.get("doc_group_id", ""), record.get("version_no", 1))
            seen.setdefault(key, []).append(record["doc_id"])
        return [
            {"doc_group_id": group, "version_no": version_no, "doc_ids": ids}
            for (group, version_no), ids in seen.items()
            if len(ids) > 1
        ]

    duplicates = _duplicate_versions()

    # published 但窗口已过期且同组无后继
    from app.agent.knowledge import versions

    today = versions.today()
    stale_published = []
    for record in records:
        if record.get("lifecycle_status") != versions.STATUS_PUBLISHED:
            continue
        if not record.get("effective_to") or record["effective_to"] >= today:
            continue
        has_successor = any(
            other.get("doc_group_id") == record.get("doc_group_id")
            and other["doc_id"] != record["doc_id"]
            and (other.get("version_no") or 0) > (record.get("version_no") or 0)
            for other in records
        )
        if not has_successor:
            stale_published.append({"doc_id": record["doc_id"], "effective_to": record["effective_to"]})
    illegal_windows = [
        record["doc_id"]
        for record in records
        if record.get("effective_from")
        and record.get("effective_to")
        and record["effective_to"] < record["effective_from"]
    ]

    problems = (
        len(missing_files)
        + len(chunk_mismatch)
        + len(orphans)
        + len(illegal_windows)
        + len(broken_chain)
        + len(duplicates)
    )
    return {
        "ok": problems == 0,
        "files": len(records),
        "chunks": sum(chunk_counts.values()),
        "missing_files": missing_files,
        "chunk_mismatch": chunk_mismatch,
        "orphan_chunks": orphans,
        "illegal_windows": illegal_windows,
        "broken_version_chain": broken_chain,
        "duplicate_versions": duplicates,
        "stale_published": stale_published,
        "outdated_parser": outdated,
        "suggestions": _suggestions(missing_files, chunk_mismatch, orphans, outdated),
    }


def _suggestions(missing, mismatch, orphans, outdated) -> list[str]:
    tips = []
    if missing:
        tips.append("有记录找不到原文：重新上传或删除这些记录")
    if mismatch:
        tips.append("块数与索引不一致：对这些文件执行 retry 或全量 rebuild")
    if orphans:
        tips.append("索引中有记录已不存在的块：可执行 doctor --fix 清理")
    if outdated:
        tips.append("部分文件解析器版本落后：可执行 rebuild --only-outdated")
    return tips


def fix_orphans() -> dict:
    """清理 LanceDB 中 SQLite 已无记录的孤儿块。"""
    records = {record["doc_id"] for record in files_store.list_files()}
    removed = 0
    for doc_id in _chunk_doc_ids():
        if doc_id in records:
            continue
        removed += store.delete_doc(doc_id)
    if removed:
        try:
            store.create_fts_index()
        except Exception:
            logger.exception("rebuild FTS after orphan cleanup failed")
    return {"ok": True, "removed": removed}
