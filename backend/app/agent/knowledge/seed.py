# 把内置知识库与已导入文件写入 LanceDB：切块 → 嵌入 → 重建索引。

import logging
import time

from app.agent import config
from app.agent.knowledge import chunker, data, embeddings, files_store, store

logger = logging.getLogger(__name__)


def build_rows(docs: list[dict] | None = None) -> list[dict]:
    """切块并计算向量，返回可直接写表的行（内置资料无版本、全校公开）。"""
    docs = docs or data.KNOWLEDGE_BASE
    chunks = chunker.chunk_documents(docs)
    if not chunks:
        return []

    by_doc = {doc["doc_id"]: doc for doc in docs}
    for chunk in chunks:
        doc = by_doc.get(chunk["doc_id"], {})
        chunk["search_text"] = f"[{chunk['title']}]\n{chunk['content']}"
        chunk["parent_id"] = f"{chunk['doc_id']}#p0"
        chunk["parent_index"] = 0
        chunk["parent_content"] = doc.get("content", chunk["content"])
        chunk["chunk_type"] = "text"
        chunk["roles"] = list(doc.get("roles") or [])
        chunk["keywords"] = list(chunk.get("keywords") or [])

    vectors = embeddings.embed([chunk["search_text"] for chunk in chunks])
    now = time.time()
    return [
        {**chunk, "updated_at": now, "vector": vector}
        for chunk, vector in zip(chunks, vectors)
    ]


def _file_rows(progress=None, only_outdated: bool = False, updates=None) -> list[dict]:
    """重新解析已索引的文件；解析失败的记录标记 failed 并跳过。

    `only_outdated=True` 时只重跑 parser_version 落后的文件（其余文件保留原块）。
    """
    # 延迟导入，避免 ingest ↔ seed 循环依赖
    from app.agent.knowledge import ingest

    rows: list[dict] = []
    records = files_store.list_files(status=files_store.STATUS_INDEXED)
    total = len(records)
    failed = 0
    for index, record in enumerate(records, start=1):
        if (
            only_outdated
            and store.schema_version() == store.SCHEMA_VERSION
            and record.get("parser_version", 0) >= ingest.parsers.PARSER_VERSION
        ):
            kept = ingest.kept_rows_for_record(record)
            rows.extend(kept)
            if progress:
                progress(index, total, failed, record.get("filename", record["doc_id"]))
            continue
        try:
            file_rows, summary = ingest.build_rows_and_summary_for_record(record)
            rows.extend(file_rows)
            if updates is not None:
                updates.append({
                    "doc_id": record["doc_id"],
                    "chunk_count": len(file_rows),
                    "sections": sorted({row["section"] for row in file_rows if row["section"]}),
                    "parser_version": ingest.parsers.PARSER_VERSION,
                    "ingest_summary": summary,
                })
        except Exception as exc:
            failed += 1
            logger.exception("rebuild file failed doc_id=%s", record["doc_id"])
            files_store.mark_failed(record["doc_id"], str(exc))
        if progress:
            progress(index, total, failed, record.get("filename", record["doc_id"]))
    return rows


def rebuild(docs: list[dict] | None = None, progress=None, only_outdated: bool = False) -> dict:
    """全量重建索引；模型不可用时抛 EmbeddingUnavailable。

    不传 docs 时重建内置资料 + 所有已索引文件；传 docs 时只重建给定资料（测试用）。
    `only_outdated=True` 时解析器版本未变的文件沿用已有向量块，不重新编码。
    `progress(processed, total, failed, current)` 用于后台任务展示进度。
    """
    if not embeddings.is_available():
        raise embeddings.EmbeddingUnavailable("嵌入模型不可用")

    updates: list[dict] = []
    if docs is not None:
        rows = build_rows(docs)
    else:
        rows = build_rows() + _file_rows(progress, only_outdated=only_outdated, updates=updates)

    dim = len(rows[0]["vector"]) if rows else config.embedding_dim()
    store.rebuild(rows, dim)
    # 向量表写入成功后才更新解析版本；失败时保留原版本，方便再次重建。
    for update in updates:
        files_store.mark_indexed(**update)
    fts = False
    if rows:
        try:
            store.create_fts_index()
            fts = True
        except Exception:
            logger.exception("build FTS index failed")
    return {"chunks": len(rows), "dim": dim, "table": config.knowledge_table(), "fts": fts}


def status() -> dict:
    """当前索引状态；没有索引也正常返回。"""
    meta = store.read_meta()
    return {
        "backend": config.knowledge_backend(),
        "table": config.knowledge_table(),
        "exists": store.exists(),
        "chunks": store.count(),
        "dim": meta.get("dim"),
        "model": meta.get("model"),
        "fts": bool(meta.get("fts")),
        "updated_at": meta.get("updated_at"),
        "embedding_available": embeddings.is_available(),
        "model_dir": str(config.embedding_model_dir()),
        "files": files_store.count(),
        "files_indexed": files_store.count(status=files_store.STATUS_INDEXED),
    }
