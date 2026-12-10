# 轻量知识库：先做关键词检索；配置开启后改用 LanceDB 向量检索。
# 文档内容只放已在项目资料中出现的事实，避免 Agent 把编造内容当真。

import logging
import re
import time

from app.agent import config
from app.agent.knowledge import (
    embeddings,
    metrics,
    reranker,
    rewrite,
    store,
    versions,
)
from app.agent.knowledge.data import KNOWLEDGE_BASE

logger = logging.getLogger(__name__)

# 小和山校区合法楼名代码白名单（见接口契约 §0.5）
VALID_BUILDING_CODES = frozenset(
    {"A1", "A2", "A3", "A4", "B1", "B2", "B3", "B4", "B5", "C1", "C2", "LAB", "IC", "ADM", "CLK"}
)
_UPPER_BUILDING_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]\d(?![A-Za-z0-9])")
_LOWER_BUILDING_RE = re.compile(
    r"(?<![A-Za-z0-9])([a-z]\d)(?=\s*(?:[-—–]\s*\d{3,4}|(?:教学|实验|综合)?楼))"
)


def has_invalid_building_code(question: str) -> bool:
    """判断提问中是否出现不在校区楼宇白名单内的楼名代码（如 Z9 / A5）。"""
    raw = question or ""
    candidates = _UPPER_BUILDING_RE.findall(raw) + [
        item.upper() for item in _LOWER_BUILDING_RE.findall(raw)
    ]
    return any(code not in VALID_BUILDING_CODES for code in candidates)


def _visible(doc: dict, role: str | None) -> bool:
    """知识库文档是否对当前角色可见。

    文档没有 `roles` 字段时对所有登录用户可见；有 `roles` 时只放行列表里的角色。
    `role=None` 视为未识别身份，受限文档一律不返回。
    """
    roles = doc.get("roles")
    if not roles:
        return True
    return role in roles


def _versions_on() -> bool:
    return config.knowledge_versions_enabled()


def _status(record: dict) -> str:
    return record.get("lifecycle_status") or versions.STATUS_PUBLISHED


def _in_window(record: dict, day: str) -> bool:
    return versions.window_covers(
        record.get("effective_from") or "", record.get("effective_to") or "", day
    )


def _prefer_latest(records: list[dict]) -> set[str]:
    """同组多个可选版本时，按 effective_from 降序、version_no 降序取最新一组。"""
    best: dict[str, dict] = {}
    for record in records:
        group = record.get("doc_group_id", "")
        current = best.get(group)
        key = (record.get("effective_from") or "", record.get("version_no") or 0)
        if current is None:
            best[group] = record
            continue
        current_key = (current.get("effective_from") or "", current.get("version_no") or 0)
        if key > current_key:
            best[group] = record
    return {record["doc_id"] for record in best.values()}


def _group_key(record: dict) -> str:
    """择版的最小单位：文档族；没有族 ID 的旧记录各自成组。"""
    return record.get("doc_group_id") or record["doc_id"]


def _decide_group(
    group_records: list[dict], today: str, user_grade: str | None
) -> set[str]:
    """单个文档族的择版决策：P2/P3 在族内选现行版，族内没有才对该族走 P4。

    关键点：P4 是「按族」兜底，不是全库门槛。只要某个族在当前窗口内没有可用版本，
    该族的归档版 / 窗口外版本就该作为历史返回，不因其他族有现行版而被整体排除。
    """
    current = [
        record
        for record in group_records
        if _status(record) == versions.STATUS_PUBLISHED and _in_window(record, today)
    ]
    if user_grade:
        specific = [
            record
            for record in current
            if user_grade in (record.get("applicable_grades") or [])
        ]
        if specific:
            return _prefer_latest(specific)
        generic = [record for record in current if not (record.get("applicable_grades") or [])]
        if generic:
            return _prefer_latest(generic)
        # 族内有本年级以外的现行版（如 2026 级），绝不拿它顶替
    elif current:
        return _prefer_latest(current)

    # 该族 P4：归档版 + 窗口外 published
    if not config.knowledge_archive_fallback():
        return set()
    historical = [
        record
        for record in group_records
        if _status(record) == versions.STATUS_ARCHIVED or not _in_window(record, today)
    ]
    return _prefer_latest(historical)


def _apply_priority(
    records: list[dict],
    target_year: str | None,
    user_grade: str | None,
    compare: bool = False,
) -> set[str]:
    """在可见集合上再做 P1–P4 收窄，返回最终允许的 doc_id 集合。

    `deprecated` 永远不可见（与版本开关无关）；P1 点名年份/年级；P2 档案年级优先；
    P3 当前窗口择优；P4 归档/窗口外兜底。P2–P4 都按 `doc_group_id` 分组决策后合并。
    """
    live = [record for record in records if _status(record) != versions.STATUS_DEPRECATED]
    if not _versions_on():
        return {record["doc_id"] for record in live}

    today = versions.today()

    if compare:
        # 对比 / 演变问法：同组全部非 deprecated 版本并列，交给模型分年代作答
        return {record["doc_id"] for record in live}

    if target_year:
        # P1：声明了适用年级的只看年级字段；其余看窗口/版次（含 archived）
        allowed: set[str] = set()
        for record in live:
            grades = record.get("applicable_grades") or []
            if grades:
                if target_year in grades:
                    allowed.add(record["doc_id"])
                continue
            if _status(record) == versions.STATUS_ARCHIVED:
                if versions.window_covers_year(
                    record.get("effective_from") or "",
                    record.get("effective_to") or "",
                    target_year,
                ) or target_year in (record.get("version_label") or ""):
                    allowed.add(record["doc_id"])
                continue
            if versions.window_covers_year(
                record.get("effective_from") or "", record.get("effective_to") or "", target_year
            ) or target_year in (record.get("version_label") or ""):
                allowed.add(record["doc_id"])
        return allowed

    grouped: dict[str, list[dict]] = {}
    for record in live:
        grouped.setdefault(_group_key(record), []).append(record)

    allowed: set[str] = set()
    for group_records in grouped.values():
        allowed |= _decide_group(group_records, today, user_grade)
    return allowed


def _allowed_doc_ids(
    role: str | None,
    department_id: str | None = None,
    target_year: str | None = None,
    user_grade: str | None = None,
    compare: bool = False,
) -> set[str]:
    allowed = {doc["doc_id"] for doc in KNOWLEDGE_BASE if _visible(doc, role)}
    # 已导入文件的可见范围存在 SQLite；表不存在时返回空集合，不影响内置资料
    try:
        from app.agent.knowledge import files_store

        records = files_store.visible_records(role, department_id)
        allowed |= _apply_priority(records, target_year, user_grade, compare)
    except Exception:
        logger.exception("knowledge files lookup failed")
    return allowed


def _file_records(role: str | None, department_id: str | None = None) -> list[dict]:
    try:
        from app.agent.knowledge import files_store

        return files_store.visible_records(role, department_id)
    except Exception:
        logger.exception("knowledge files lookup failed")
        return []


def _file_content(record: dict) -> str:
    """关键词降级时按需重新解析原文，取前 4000 字作为上下文。"""
    from app.agent.knowledge import files_store, parsers

    try:
        sections = parsers.parse_file(files_store.stored_file_path(record))
    except Exception:
        logger.exception("parse file failed doc_id=%s", record["doc_id"])
        return ""
    return "\n".join(item["text"] for item in sections)[:4000]


def search(
    question: str,
    limit: int | None = None,
    role: str | None = None,
    department_id: str | None = None,
    user_grade: str | None = None,
) -> list[dict]:
    """检索知识库并记录延迟 / 空结果指标。

    `user_grade` 为当前学生档案年级（4 位年份）；用于 P2 优先级：问自己年级的
    培养方案时优先命中该年级版本，而不是默认最新版。
    """
    started = time.perf_counter()
    try:
        docs = _search_impl(question, limit, role, department_id, user_grade)
    except Exception:
        metrics.record_search((time.perf_counter() - started) * 1000, 0, error=True)
        raise
    metrics.record_search((time.perf_counter() - started) * 1000, len(docs))
    return docs


def _vector_rewrite_docs(
    question: str,
    candidate_limit: int,
    role: str | None,
    department_id: str | None,
    target_year: str | None,
    user_grade: str | None,
    compare: bool,
) -> list[dict]:
    """用查询改写补向量检索（不走 FTS，避免同义词变体把负例带入词面命中）。"""
    variants = rewrite.rewrite_question(question)
    if not variants:
        return []
    rankings: list[list[dict]] = []
    for variant in variants:
        vec = _search_once(
            variant, candidate_limit, role, department_id, target_year, user_grade, compare
        )
        if vec:
            rankings.append(vec)
    return _merge_rankings(rankings)


def _search_impl(
    question: str,
    limit: int | None = None,
    role: str | None = None,
    department_id: str | None = None,
    user_grade: str | None = None,
) -> list[dict]:
    """检索知识库：向量路 + FTS 路做 RRF，再重排；两边都为空或重排全淘汰时改写兜底。

    `role` 用于过滤受限文档（例如宿舍内部信息只对校内账号开放）。
    不传 role 时按“未识别身份”处理，受限文档不会返回。
    返回前按版本优先级过滤，并按字符预算裁剪父块；命中非法楼名代码时直接返回空。
    """
    if has_invalid_building_code(question):
        return []
    limit = limit or config.knowledge_top_k()
    target_year = versions.extract_target_year(question) if _versions_on() else None
    user_grade = user_grade if _versions_on() else None
    compare = versions.is_compare_question(question) if _versions_on() else False
    if compare:
        # 对比问法要给同组多个版本留位置，常规 top_k 会截断
        limit = max(limit, 6)
    fts_on = config.knowledge_fts_enabled() and store.fts_ready()
    candidate_limit = (
        max(limit, config.rerank_top_n()) if reranker.enabled() else limit
    )

    vector_docs = _search_once(
        question, candidate_limit, role, department_id, target_year, user_grade, compare
    )
    fts_docs = (
        _fts_docs(
            question, candidate_limit, role, department_id, target_year, user_grade, compare
        )
        if fts_on
        else []
    )

    rewritten = False
    if not vector_docs and not fts_docs and rewrite.enabled():
        rewritten = True
        docs = _vector_rewrite_docs(
            question, candidate_limit, role, department_id, target_year, user_grade, compare
        )
    elif fts_on:
        docs = _rrf([vector_docs, fts_docs], candidate_limit)
    else:
        docs = vector_docs

    ranked = _rerank(question, docs, limit)
    if (
        not ranked
        and not rewritten
        and config.knowledge_rewrite_on_rerank_empty()
        and rewrite.enabled()
    ):
        # 初轮候选中全是低分噪声被重排淘汰时，补一次向量改写兜底再重排
        retry_docs = _vector_rewrite_docs(
            question, candidate_limit, role, department_id, target_year, user_grade, compare
        )
        if retry_docs:
            ranked = _rerank(question, retry_docs, limit)
    return _apply_budget(ranked, role)


def _merge_rankings(rankings: list[list[dict]]) -> list[dict]:
    """多轮改写结果按顺序去重合并（不启用 FTS 时用）。"""
    merged: dict[str, dict] = {}
    order: list[str] = []
    for ranking in rankings:
        for doc in ranking:
            did = doc["doc_id"]
            if did in merged:
                merged[did] = _merge_doc(merged[did], doc)
            else:
                merged[did] = dict(doc)
                order.append(did)
    return [merged[did] for did in order]


def _top_chunks(entry: dict, count: int = 3) -> list[dict]:
    """按分数取前几块，再按原文顺序返回，保留块边界与父块信息供重排和预算。"""
    selected = sorted(
        entry["chunks"], key=lambda chunk: float(chunk.get("score", 0.0)), reverse=True
    )[:count]
    return sorted(selected, key=lambda chunk: chunk.get("chunk_index", 0))


_VERSION_ROW_FIELDS = (
    "doc_group_id",
    "version_label",
    "applicable_grades",
    "lifecycle_status",
    "effective_from",
    "effective_to",
    "roles",
    "department_ids",
)


def _version_fields_from_row(row: dict) -> dict:
    """从 LanceDB 冗余列取版本/权限字段，供文档对象携带（向量路与 FTS 路共用）。"""
    return {name: row.get(name) for name in _VERSION_ROW_FIELDS if row.get(name) is not None}


def _doc_from_entry(entry: dict, row: dict) -> dict:
    """文档对象 = 合并结果 + 该行携带的版本元数据，供 citation 与预算使用。"""
    doc = {
        "doc_id": entry["doc_id"],
        "title": entry["title"],
        "content": "\n".join(chunk["content"] for chunk in _top_chunks(entry)),
        "chunks": _top_chunks(entry),
    }
    doc.update(_version_fields_from_row(row))
    return doc


def _chunk_from_row(doc_id: str, row: dict, score: float) -> dict:
    """把 LanceDB 行转成块字典，带上父子块与版本溯源字段。"""
    parent_index = int(row.get("parent_index") or 0)
    return {
        "chunk_index": int(row.get("chunk_index") or 0),
        "content": row.get("content", ""),
        "score": score,
        "parent_id": row.get("parent_id") or f"{doc_id}#p{parent_index}",
        "parent_index": parent_index,
        "parent_content": row.get("parent_content") or "",
        "chunk_type": row.get("chunk_type") or "text",
        "section": row.get("section") or "",
    }


def _doc_chunks(doc: dict) -> list[dict]:
    """取文档的块列表；没有块信息时把整篇正文当成一块。"""
    chunks = [chunk for chunk in (doc.get("chunks") or []) if chunk.get("content")]
    if chunks:
        return chunks
    content = doc.get("content", "")
    if not content:
        return []
    chunk = {"chunk_index": 0, "content": content}
    if "score" in doc:
        chunk["score"] = doc["score"]
    return [chunk]


def _parent_key(doc: dict, chunk: dict) -> str:
    return chunk.get("parent_id") or f"{doc['doc_id']}#p0"


def _attach_parent_info(doc: dict) -> dict:
    """给块补 parent_id / parent_index，供按父块聚合。"""
    for chunk in _doc_chunks(doc):
        chunk.setdefault("parent_id", _parent_key(doc, chunk))
        chunk.setdefault("parent_index", chunk.get("parent_index", 0))
    return doc


def _merge_doc(base: dict, extra: dict) -> dict:
    """同一篇文档在两条路里出现时，合并两边的块并按正文去重。"""
    chunks: dict[str, dict] = {}
    for chunk in _doc_chunks(base) + _doc_chunks(extra):
        content = chunk.get("content", "")
        if content and content not in chunks:
            chunks[content] = chunk
    if not chunks:
        return base if len(base.get("content", "")) >= len(extra.get("content", "")) else extra

    merged = dict(base)
    merged["chunks"] = sorted(
        chunks.values(),
        key=lambda chunk: (chunk.get("chunk_index", 0), -float(chunk.get("score", 0.0))),
    )
    merged["content"] = "\n".join(chunk["content"] for chunk in merged["chunks"])
    return merged


def _rrf(rankings: list[list[dict]], limit: int) -> list[dict]:
    """按名次融合多路榜单：score = Σ 1/(k + 名次)；同一文档的块合并去重。"""
    k = config.knowledge_rrf_k()
    scores: dict[str, float] = {}
    docs: dict[str, dict] = {}
    for ranking in rankings:
        for rank, doc in enumerate(ranking, start=1):
            did = doc["doc_id"]
            scores[did] = scores.get(did, 0.0) + 1.0 / (k + rank)
            docs[did] = _merge_doc(docs[did], doc) if did in docs else dict(doc)
    ordered = sorted(scores, key=lambda did: scores[did], reverse=True)
    return [docs[did] for did in ordered[:limit]]


def _fts_docs(
    question: str,
    limit: int,
    role: str | None = None,
    department_id: str | None = None,
    target_year: str | None = None,
    user_grade: str | None = None,
    compare: bool = False,
) -> list[dict]:
    """FTS 路：先按最高分和相对比例过滤低分块，再按文档合并、过滤可见范围。"""
    hits = store.search_fts(question, max(limit * 3, limit))
    if not hits:
        return []

    allowed = _allowed_doc_ids(role, department_id, target_year, user_grade, compare)
    rows = [row for row in hits if row.get("doc_id") in allowed]
    if not rows:
        return []

    # 整批结果太弱时直接当作没有结果，避免低分块进入 RRF 和重排
    top_score = max(float(row.get("_score") or 0.0) for row in rows)
    cutoff = max(
        config.knowledge_fts_min_top_score(),
        config.knowledge_fts_min_ratio() * top_score,
    )
    rows = [row for row in rows if float(row.get("_score") or 0.0) >= cutoff]
    if not rows:
        return []

    grouped: dict[str, dict] = {}
    for row in rows:
        did = row["doc_id"]
        score = float(row.get("_score") or 0.0)
        entry = grouped.setdefault(
            did,
            {
                "doc_id": did,
                "title": row.get("title", ""),
                "score": score,
                "chunks": [],
                "row": row,
            },
        )
        entry["score"] = max(entry["score"], score)
        entry["chunks"].append(_chunk_from_row(row["doc_id"], row, score))

    ordered = sorted(grouped.values(), key=lambda item: item["score"], reverse=True)[:limit]
    return [_doc_from_entry(entry, entry.pop("row", {})) for entry in ordered]


def _rerank(question: str, docs: list[dict], limit: int) -> list[dict]:
    """用交叉模型重排候选；逐块打分取最高，低于最低分的文档丢弃。

    重排后给每个块写上块分，并按父块汇总 parent_score，供返回预算裁剪。
    """
    if not reranker.enabled() or not docs:
        for doc in docs:
            _fill_parent_scores(doc)
        return docs[:limit]

    texts: list[str] = []
    owners: list[dict] = []
    chunk_owners: list[dict] = []
    for doc in docs:
        title = doc.get("title", "")
        for chunk in _doc_chunks(doc):
            texts.append(f"{title}\n{chunk.get('content', '')}")
            owners.append(doc)
            chunk_owners.append(chunk)
    if not texts:
        return docs[:limit]

    try:
        scores = reranker.score_pairs(question, texts)
    except Exception:
        logger.exception("rerank failed; keep original order")
        for doc in docs:
            _fill_parent_scores(doc)
        return docs[:limit]

    best: dict[str, float] = {}
    by_id = {doc["doc_id"]: doc for doc in docs}
    for score, doc, chunk in zip(scores, owners, chunk_owners):
        did = doc["doc_id"]
        chunk["rerank_score"] = float(score)
        if score > best.get(did, -1.0):
            best[did] = score

    min_score = config.rerank_min_score()
    ranked = sorted(best.items(), key=lambda item: item[1], reverse=True)
    result = []
    for did, score in ranked:
        if score < min_score:
            continue
        doc = by_id[did]
        doc["score"] = float(score)
        _fill_parent_scores(doc, reranked=True)
        result.append(doc)
    return result[:limit]


def _fill_parent_scores(doc: dict, *, reranked: bool = False) -> None:
    """父块得分取其下最高子块分；文档分取最高父块分。仅重排打分后按重排阈值判定低置信。"""
    chunks = _doc_chunks(doc)
    has_numeric_score = "score" in doc or any(
        "rerank_score" in chunk or "score" in chunk for chunk in chunks
    )
    parents: dict[str, float] = {}
    for chunk in chunks:
        chunk["parent_id"] = _parent_key(doc, chunk)
        chunk["parent_index"] = chunk.get("parent_index", 0)
        if not has_numeric_score:
            continue
        score = float(chunk.get("rerank_score", chunk.get("score", 0.0)))
        parents[chunk["parent_id"]] = max(parents.get(chunk["parent_id"], -1.0), score)
    doc["parent_scores"] = parents
    if has_numeric_score and parents:
        doc["score"] = max(float(doc.get("score", 0.0)), max(parents.values()))
        if reranked:
            doc["low_confidence"] = doc["score"] < config.knowledge_low_confidence_score()


def _citation(record: dict) -> dict:
    """引用信息：标题、版本信息头、最高命中块 section 与置信分。"""
    if not _versions_on() or not record.get("doc_group_id"):
        return {"section": record.get("section", ""), "score": record.get("score", 0.0)}
    header = versions.context_header(record)
    return {
        "title": record.get("title", ""),
        "header": header,
        "section": record.get("section", ""),
        "score": record.get("score", 0.0),
        "low_confidence": bool(record.get("low_confidence")),
    }


def _truncate_table_parent(text: str, hit_content: str, window: int) -> str:
    """超大表格父块裁剪：表头 + 命中行上下 window 行，标注省略行数。"""
    lines = [line for line in text.split("\n") if line.strip()]
    if len(lines) <= 2 * window + 3:
        return text
    header = lines[0]
    body = lines[1:]
    hit_lines = {line.strip() for line in (hit_content or "").split("\n") if line.strip()}
    indexes = [index for index, line in enumerate(body) if line.strip() in hit_lines]
    if not indexes:
        indexes = [0]
    start = max(0, min(indexes) - window)
    end = min(len(body), max(indexes) + window + 1)
    omitted = len(body) - (end - start)
    windowed = [header] + body[start:end]
    if omitted > 0:
        windowed.append(f"…（省略 {omitted} 行）…")
    return "\n".join(windowed)


def _apply_budget(docs: list[dict], role: str | None = None) -> list[dict]:
    """返回预算：每篇父块数、单篇字符数、总字符数三级硬上限；补 citations。"""
    if not docs:
        return docs

    max_parents = config.knowledge_max_parents_per_doc()
    per_doc_chars = config.knowledge_max_chars_per_doc()
    total_chars = config.knowledge_max_total_chars()
    table_window = config.knowledge_table_window_rows()

    result: list[dict] = []
    used_total = 0

    for index, doc in enumerate(docs):
        chunks = _doc_chunks(doc)
        for chunk in chunks:
            # 兼容没有父子块信息的旧调用方（测试桩、关键词降级）
            chunk.setdefault("parent_id", _parent_key(doc, chunk))
            chunk.setdefault("parent_index", 0)
        parent_scores = doc.get("parent_scores") or {}
        # 按父块分选前 N 个父块，再按原文顺序拼接
        parents_by_id: dict[str, list[dict]] = {}
        for chunk in chunks:
            parents_by_id.setdefault(chunk["parent_id"], []).append(chunk)
        ranked_parents = sorted(
            parents_by_id, key=lambda pid: parent_scores.get(pid, 0.0), reverse=True
        )[:max_parents]

        texts: list[str] = []
        used_doc = 0
        kept_chunks: list[dict] = []
        citations: list[dict] = []
        for pid in sorted(ranked_parents, key=lambda pid: parents_by_id[pid][0].get("parent_index", 0)):
            parent_chunks = sorted(
                parents_by_id[pid], key=lambda chunk: chunk.get("chunk_index", 0)
            )
            top = max(
                parent_chunks,
                key=lambda chunk: float(chunk.get("rerank_score", chunk.get("score", 0.0))),
            )
            content = top.get("parent_content") or "\n".join(
                chunk.get("content", "") for chunk in parent_chunks
            )
            if top.get("chunk_type") == "table_row" and len(content) > 1200:
                content = _truncate_table_parent(content, top.get("content", ""), table_window)
            remaining = per_doc_chars - used_doc
            if remaining <= 0:
                break
            if index > 0:
                remaining = min(remaining, max(0, total_chars - used_total))
            if remaining <= 0:
                break
            truncated = len(content) > remaining
            if truncated:
                content = content[:remaining] + "…（已截断）"
            texts.append(content)
            used_doc += len(content)
            kept_chunks.extend(parent_chunks)
            citations.append(
                {
                    "section": top.get("section", ""),
                    "score": round(
                        float(top.get("rerank_score", top.get("score", 0.0))), 4
                    ),
                }
            )

        if not texts:
            # 保底：不允许返回空内容
            fallback = (doc.get("content") or "")[:200] or "（内容为空）"
            texts = [fallback]
            used_doc = len(fallback)

        used_total += used_doc
        new_doc = dict(doc)
        new_doc["content"] = "\n\n".join(texts)
        new_doc["parents"] = list(ranked_parents)
        new_doc["citations"] = citations
        new_doc["chunks"] = kept_chunks or chunks
        if doc.get("doc_group_id"):
            new_doc["citation"] = _citation({**doc, "score": doc.get("score", 0.0)})
        result.append(new_doc)

        if used_total >= total_chars:
            break
    return result


def _search_once(
    question: str,
    limit: int,
    role: str | None,
    department_id: str | None,
    target_year: str | None = None,
    user_grade: str | None = None,
    compare: bool = False,
) -> list[dict]:
    """单次检索：按配置选后端，向量失败回退关键词。"""
    if config.knowledge_backend() == "keyword":
        return search_keywords(
            question, limit, role, department_id, target_year, user_grade, compare
        )

    # 还没建索引时直接走关键词，避免每次提问都去加载模型
    if not store.exists():
        return search_keywords(
            question, limit, role, department_id, target_year, user_grade, compare
        )

    try:
        return search_vectors(
            question, limit, role, department_id, target_year, user_grade, compare
        )
    except Exception:
        logger.exception("vector knowledge search failed; fallback to keywords")
        return search_keywords(
            question, limit, role, department_id, target_year, user_grade, compare
        )


def search_keywords(
    question: str,
    limit: int = 2,
    role: str | None = None,
    department_id: str | None = None,
    target_year: str | None = None,
    user_grade: str | None = None,
    compare: bool = False,
) -> list[dict]:
    """按关键词命中数检索知识库，返回命中最多的若干条。"""
    text = question.lower()
    allowed = _allowed_doc_ids(role, department_id, target_year, user_grade, compare)
    scored: list[tuple[int, int, dict]] = []
    for index, doc in enumerate(KNOWLEDGE_BASE):
        if doc["doc_id"] not in allowed:
            continue
        score = sum(1 for keyword in doc["keywords"] if keyword.lower() in text)
        if score > 0:
            scored.append((score, index, doc))

    # 文件文档没有人工关键词，按标题和章节名匹配；同样要过版本优先级
    order = len(KNOWLEDGE_BASE)
    for record in _file_records(role, department_id):
        if record["doc_id"] not in allowed:
            continue
        hits = 1 if record["title"].lower() in text else 0
        hits += sum(
            1 for section in record["sections"] if section and section.lower() in text
        )
        if hits > 0:
            scored.append(
                (
                    hits,
                    order,
                    {
                        "doc_id": record["doc_id"],
                        "title": record["title"],
                        "content": _file_content(record),
                        "citation": _citation(record),
                    },
                )
            )
        order += 1

    # 命中数高的优先；同分时内置资料在前，文件按导入顺序
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [doc for _, _, doc in scored[:limit]]


def search_vectors(
    question: str,
    limit: int,
    role: str | None = None,
    department_id: str | None = None,
    target_year: str | None = None,
    user_grade: str | None = None,
    compare: bool = False,
) -> list[dict]:
    """向量检索：取候选块，按文档合并；关键词加分只在不启用 FTS 时使用。"""
    vector = embeddings.embed([question])[0]
    candidates = store.search(vector, config.knowledge_candidates())
    if not candidates:
        return []

    allowed = _allowed_doc_ids(role, department_id, target_year, user_grade, compare)
    min_score = config.knowledge_min_score()
    strong_score = config.knowledge_strong_score()
    fts_on = config.knowledge_fts_enabled() and store.fts_ready()
    text = question.lower()
    grouped: dict[str, dict] = {}

    for row in candidates:
        if row.get("doc_id") not in allowed:
            continue
        score = 1.0 - float(row.get("_distance", 1.0))
        if fts_on:
            # 字面匹配交给 FTS 路，向量路只保留语义分
            if score < strong_score:
                continue
        else:
            hits = sum(1 for keyword in row.get("keywords") or [] if keyword.lower() in text)
            # 没有关键词命中时要求更高的向量分数，避免无关问题硬凑出结果
            if hits == 0 and score < strong_score:
                continue
            score += 0.15 * min(hits, 3)
        if score < min_score:
            continue

        entry = grouped.setdefault(
            row["doc_id"],
            {
                "doc_id": row["doc_id"],
                "title": row["title"],
                "score": score,
                "chunks": [],
                "row": row,
            },
        )
        entry["score"] = max(entry["score"], score)
        entry["chunks"].append(_chunk_from_row(row["doc_id"], row, score))

    ordered = sorted(grouped.values(), key=lambda item: item["score"], reverse=True)[:limit]
    return [_doc_from_entry(entry, entry.pop("row", {})) for entry in ordered]
