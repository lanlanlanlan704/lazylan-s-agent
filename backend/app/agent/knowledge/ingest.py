# 文件入库：校验、判重、落盘、解析、清洗、切块、嵌入，写入 LanceDB 与 knowledge_files。

import hashlib
import json
import logging
import shutil
import time
from pathlib import Path

from app.agent import config
from app.agent.knowledge import (
    chunker,
    cleaner,
    embeddings,
    files_store,
    parsers,
    store,
    versions,
)


logger = logging.getLogger(__name__)
BACKEND_ROOT = Path(__file__).resolve().parents[3]


class IngestError(Exception):
    """入库失败，调用方负责转成可读提示。"""


class IngestTargetMissing(IngestError):
    """被替换 / 被操作的 doc_id 不存在（接口层映射为 1004）。"""


VALID_ROLES = {"admin", "teacher", "student", "visitor"}


def normalized_text_hash(blocks: list[dict]) -> str:
    """最小归一化文本的 sha256：只去空白与标点，与清洗规则解耦。

    在清洗前计算，保证升级清洗规则后判重结果不变。
    """
    import re

    from app.agent.knowledge.blocks import block_text

    pieces = [re.sub(r"[\s\W_]+", "", block_text(block)) for block in blocks]
    joined = "".join(piece for piece in pieces if piece)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()



def _same_scope(left: dict, right: dict) -> bool:
    """权限范围是否一致。

    本次没传学院（`department_ids` 为空）视为「沿用原范围」，学院不参与比较；
    角色显式传入时按传入值比较。
    """
    if sorted(left.get("roles") or []) != sorted(right.get("roles") or []):
        return False
    new_departments = sorted(right.get("department_ids") or [])
    if not new_departments:
        return True
    old_departments = set(left.get("department_ids") or [])
    if left.get("department_id"):
        old_departments.add(left["department_id"])
    return sorted(old_departments) == new_departments


def _same_grades(left: dict, right: dict) -> bool:
    return sorted(left.get("applicable_grades") or []) == sorted(right.get("applicable_grades") or [])


def _department_scope(record: dict) -> set[str]:
    scope = set(record.get("department_ids") or [])
    if record.get("department_id"):
        scope.add(record["department_id"])
    return scope


def _covers(new_scope: set[str], old_scope: set[str]) -> bool:
    """新版学院范围是否覆盖旧版。

    双方都为空（全校通用 → 全校通用）算覆盖；新版全校通用也算覆盖；
    旧版全校通用、新版只限某学院时不算覆盖，避免误伤全校旧版。
    """
    if new_scope == old_scope:
        return True
    if not new_scope:
        return True  # 新版全校通用，覆盖任何学院范围
    if not old_scope:
        return False  # 旧版全校通用，新版收窄到个别学院
    return old_scope.issubset(new_scope)


def _apply_supersede(
    group_id: str, new_record: dict, effective_from: str
) -> list[dict]:
    """替代同组同适用范围的前代 published 版本，返回被收尾的记录。"""
    closed: list[dict] = []
    new_grades = new_record.get("applicable_grades") or []
    new_scope = _department_scope(new_record)

    for record in files_store.list_group(group_id):
        if record["doc_id"] == new_record["doc_id"]:
            continue
        if record.get("lifecycle_status") != versions.STATUS_PUBLISHED:
            continue
        if not _same_grades(record, new_record):
            continue
        if not _covers(new_scope, _department_scope(record)):
            continue

        cut = versions.previous_day(effective_from)
        # 新版未填生效日、或收窄后窗口为空：前代直接转归档
        if not cut or (record.get("effective_from") and cut < record["effective_from"]):
            files_store.set_lifecycle(record["doc_id"], versions.STATUS_ARCHIVED)
            closed.append({"doc_id": record["doc_id"], "lifecycle_status": versions.STATUS_ARCHIVED})
            continue
        files_store.close_window(record["doc_id"], cut)
        closed.append({"doc_id": record["doc_id"], "effective_to": cut})
    return closed


def _record_failed_parse(
    path: Path,
    *,
    title: str | None,
    filename: str,
    roles: list[str] | None,
    department_id: str,
    digest: str,
    error: str,
    group_id: str | None = None,
    version_label: str | None = None,
    grades: str | None = None,
    effective_from: str | None = None,
    effective_to: str | None = None,
) -> None:
    """解析阶段就失败时，也要落一条 failed 记录并保存原文，供后续 retry。"""
    existing = files_store.find_by_hashes(digest, "")
    if existing is not None:
        files_store.mark_failed(existing["doc_id"], error)
        return
    doc_id = files_store.new_doc_id()
    target = config.knowledge_files_dir() / f"{doc_id}{path.suffix.lower()}"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, target)
    try:
        stored_path = target.relative_to(BACKEND_ROOT).as_posix()
    except ValueError:
        stored_path = target.as_posix()
    version_fields = {}
    try:
        display_title = (title or Path(filename).stem).strip()
        version_fields = _version_fields(
            group_id=group_id,
            title=display_title,
            version_label=version_label,
            grades=grades,
            effective_from=effective_from,
            effective_to=effective_to,
        )
    except IngestError:
        version_fields = {}
    files_store.create(
        doc_id=doc_id,
        title=(title or Path(filename).stem).strip(),
        filename=filename,
        source_type=path.suffix.lower().lstrip("."),
        stored_path=stored_path,
        content_hash=digest,
        roles=roles or [],
        size=path.stat().st_size,
        department_id=department_id,
        **version_fields,
    )
    files_store.mark_failed(doc_id, error)


def _version_fields(
    *,
    group_id: str | None,
    title: str,
    version_label: str | None,
    grades: str | list[str] | None,
    effective_from: str | None,
    effective_to: str | None,
) -> dict:
    """解析并校验版本参数，供 create 使用。"""
    try:
        grade_list = versions.normalize_grades(grades)
        start, end = versions.parse_window(effective_from or "", effective_to or "")
    except versions.VersionError as exc:
        raise IngestError(str(exc)) from exc

    group = (group_id or "").strip() or versions.derive_group_id(title)
    return {
        "doc_group_id": group,
        "version_label": (version_label or "").strip(),
        "applicable_grades": grade_list,
        "effective_from": start,
        "effective_to": end,
        "lifecycle_status": versions.STATUS_PUBLISHED,
    }


def update_doc_meta(
    doc_id: str,
    *,
    title: str | None = None,
    roles: list[str] | None = None,
    department: str | None = None,
    version_label: str | None = None,
    applicable_grades: list[str] | str | None = None,
    effective_from: str | None = None,
    effective_to: str | None = None,
    lifecycle_status: str | None = None,
) -> dict:
    """修改文件标题 / 可见角色 / 学院 / 版本元信息，不重新解析正文。

    版本字段（版次、年级、生效窗口、状态）只更新 SQLite 与 LanceDB 的冗余列，
    不改向量与 FTS 索引，改完立即影响后续检索。
    """
    record = files_store.get(doc_id)
    if record is None:
        raise IngestTargetMissing(f"没有这篇文档：{doc_id}")
    if roles is not None:
        bad = [role for role in roles if role not in VALID_ROLES]
        if bad:
            raise IngestError(f"未知角色：{', '.join(bad)}")
    department_id = None
    if department is not None:
        department_id = _resolve_department(department)

    grade_list: list[str] | None = None
    if applicable_grades is not None:
        try:
            grade_list = versions.normalize_grades(applicable_grades)
        except versions.VersionError as exc:
            raise IngestError(str(exc)) from exc

    start = end = None
    try:
        if effective_from is not None:
            start = versions.parse_date(effective_from, end_of_period=False)
        if effective_to is not None:
            end = versions.parse_date(effective_to, end_of_period=True)
    except versions.VersionError as exc:
        raise IngestError(str(exc)) from exc
    final_from = record.get("effective_from", "") if start is None else start
    final_to = record.get("effective_to", "") if end is None else end
    if final_from and final_to and final_to < final_from:
        raise IngestError(f"生效结束日期早于开始日期：{final_from} ~ {final_to}")

    if lifecycle_status is not None and lifecycle_status not in versions.VALID_STATUS:
        raise IngestError(f"未知生命周期状态：{lifecycle_status}")

    files_store.update_meta(
        doc_id,
        title=title.strip() if title is not None else None,
        roles=roles,
        department_id=department_id,
    )
    files_store.update_version(
        doc_id,
        version_label=version_label.strip() if version_label is not None else None,
        applicable_grades=grade_list,
        effective_from=start,
        effective_to=end,
        lifecycle_status=lifecycle_status,
    )

    # 同步 LanceDB 冗余列：状态/窗口/年级变了，检索前置过滤才能立即生效
    record = files_store.get(doc_id) or {}
    store.update_metadata(
        doc_id,
        lifecycle_status=record.get("lifecycle_status", "published"),
        effective_from=record.get("effective_from", ""),
        effective_to=record.get("effective_to", ""),
        applicable_grades=record.get("applicable_grades") or [],
        version_label=record.get("version_label", ""),
        roles=record.get("roles") or [],
        department_ids=record.get("department_ids") or [],
    )
    return record


def _refresh_fts() -> None:
    """数据变更后重建全文索引；失败只记日志，不影响入库/删除。"""
    try:
        store.create_fts_index()
    except Exception:
        logger.exception("rebuild FTS index failed")


def refresh_fts_index() -> None:
    """公开版 _refresh_fts：批量导入在全部文件写完后统一调用一次。"""
    _refresh_fts()


def file_hash(path: Path) -> str:
    """分块计算文件字节的 sha256，避免整文件读进内存。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _validate(path: Path) -> None:
    if not path.is_file():
        raise IngestError(f"文件不存在：{path}")
    ext = path.suffix.lower()
    if ext not in parsers.SUPPORTED_EXTENSIONS:
        raise IngestError(f"不支持的文件类型：{ext or '无扩展名'}")
    limit = config.knowledge_max_file_mb() * 1024 * 1024
    if path.stat().st_size > limit:
        raise IngestError(f"文件超过 {config.knowledge_max_file_mb()} MB")


def _rows_for_file(
    doc_id: str,
    title: str,
    path: Path,
    *,
    allow_truncate: bool = False,
    version: dict | None = None,
    roles: list[str] | None = None,
    department_ids: list[str] | None = None,
    reuse_from: dict | None = None,
) -> tuple[list[dict], dict]:
    """解析文件、清洗、切父子块并计算向量；返回 (rows, ingest_summary)。

    解析失败抛 ParseError；清洗判定为扫描件或块数超限且未确认截断时抛 IngestError。
    每行是一个子块，带 parent_id / parent_content / search_text（不可变版本头 + 正文）
    与角色、学院、版本元数据，供 LanceDB 前置过滤。
    """
    blocks = parsers.parse_blocks(path)
    cleaned, summary = cleaner.clean_blocks(blocks, source_type=path.suffix.lower().lstrip("."))

    if cleaner.is_scanned(summary):
        raise IngestError("；".join(summary.get("warnings") or ["疑似扫描件或纯水印文档"]))
    if config.knowledge_clean_strict() and any(
        "retain_ratio" in item for item in summary.get("warnings") or []
    ):
        raise IngestError(
            "清洗删除内容过多（retain_ratio 低于阈值），请用 --dry-run 核查后放行"
        )

    version = version or {}
    version_label = version.get("version_label", "")
    parents = chunker.build_parent_chunks(cleaned)
    pieces = chunker.build_child_chunks(parents, version_label=version_label)
    if not pieces:
        raise IngestError("文件没有可抽取的文本")

    limit = config.knowledge_max_chunks()
    if len(pieces) > limit:
        if not allow_truncate:
            raise IngestError(
                f"切块数 {len(pieces)} 超过上限 {limit}，确认截断后请带 allow_truncate / --allow-truncate"
            )
        pieces = pieces[:limit]
        summary["truncated"] = True
        summary["warnings"] = list(summary.get("warnings") or []) + [
            f"切块数超限，已截断为前 {limit} 块"
        ]

    parent_texts = {parent["parent_index"]: parent["text"] for parent in parents}
    search_texts = [
        f"[{title} | 版本:{version_label} | {piece['path']}]\n{piece['content']}"
        if version_label
        else f"[{title} | {piece['path']}]\n{piece['content']}"
        for piece in pieces
    ]
    vectors = _reuse_vectors(reuse_from, title, version_label, pieces, search_texts)
    now = time.time()
    rows = [
        {
            "id": f"{doc_id}#{piece['chunk_index']}",
            "doc_id": doc_id,
            "title": title,
            "content": piece["content"],
            "chunk_index": piece["chunk_index"],
            "source": "file",
            "section": piece["section"],
            "search_text": search_text,
            "parent_id": f"{doc_id}#p{piece['parent_index']}",
            "parent_index": piece["parent_index"],
            "parent_content": parent_texts.get(piece["parent_index"], piece["content"]),
            "chunk_type": piece["chunk_type"],
            "version_label": version_label,
            "doc_group_id": version.get("doc_group_id", ""),
            "applicable_grades": version.get("applicable_grades") or [],
            "lifecycle_status": version.get("lifecycle_status", "published"),
            "effective_from": version.get("effective_from", ""),
            "effective_to": version.get("effective_to", ""),
            "roles": roles or [],
            "department_ids": department_ids or [],
            "keywords": [],
            "updated_at": now,
            "vector": vector,
        }
        for piece, search_text, vector in zip(pieces, search_texts, vectors)
    ]
    summary["parent_count"] = len(parents)
    summary["child_count"] = len(pieces)
    return rows, summary


def _resolve_department(department: str | None) -> str:
    """学院名称转 department_id；留空表示全校公开。"""
    value = (department or "").strip()
    if not value:
        return ""
    from app.auth import departments

    try:
        return departments.resolve(value)
    except departments.DepartmentError as exc:
        raise IngestError(str(exc)) from exc


def _ensure_store_schema() -> None:
    """索引是旧 schema（没有 section 列）时，先按新 schema 重建内置资料。"""
    if store.exists() and store.schema_version() != store.SCHEMA_VERSION:
        from app.agent.knowledge import seed

        seed.rebuild()


def ingest_path(
    path: str | Path,
    *,
    title: str | None = None,
    roles: list[str] | None = None,
    department: str | None = None,
    filename: str | None = None,
    allow_truncate: bool = False,
    refresh_fts: bool = True,
    group_id: str | None = None,
    version_label: str | None = None,
    grades: str | list[str] | None = None,
    effective_from: str | None = None,
    effective_to: str | None = None,
    replace_mode: str = versions.REPLACE_PARALLEL,
    replace_doc_id: str | None = None,
) -> dict:
    """导入一个文件；同一内容同一版本已索引时跳过，同内容不同年级/窗口建新版本。

    什么时候该用我：命令行 `cli ingest <路径>`，或管理员上传接口，
    把制度、手册等文件加入知识库。`filename` 用于保留上传时的原始文件名；
    `refresh_fts=False` 供批量导入在全部文件写完后统一重建一次全文索引。

    版本参数：`group_id` 留空按标题自动派生文档族；`replace_mode` 取
    parallel（默认，并行新增）/ supersede（替代同适用范围旧版）/ overwrite
    （勘误替换，必须给 `replace_doc_id`）。
    """
    path = Path(path)
    _validate(path)
    display_name = Path(filename).name if filename else path.name
    department_id = _resolve_department(department)
    mode = (replace_mode or versions.REPLACE_PARALLEL).strip().lower()
    if mode not in versions.VALID_REPLACE_MODES:
        raise IngestError(f"未知替换方式：{replace_mode}")

    digest = file_hash(path)
    try:
        blocks = parsers.parse_blocks(path)
    except parsers.ParseError as exc:
        # 解析失败也要留下 failed 记录，供 retry 用已落盘原文重试
        _record_failed_parse(
            path,
            title=title,
            filename=display_name,
            roles=roles,
            department_id=department_id,
            digest=digest,
            error=str(exc),
            group_id=group_id,
            version_label=version_label,
            grades=grades,
            effective_from=effective_from,
            effective_to=effective_to,
        )
        raise IngestError(str(exc)) from exc
    norm_hash = normalized_text_hash(blocks)
    existing = files_store.find_by_hashes(digest, norm_hash)

    # 没传标题时沿用已有记录的标题，避免重复上传把文档族派生到别处
    display_title = (
        title or (existing or {}).get("title") or Path(display_name).stem
    ).strip()
    try:
        fields = _version_fields(
            group_id=group_id,
            title=display_title,
            version_label=version_label,
            grades=grades,
            effective_from=effective_from,
            effective_to=effective_to,
        )
    except IngestError:
        raise

    scope = {
        "roles": roles if roles is not None else (existing or {}).get("roles") or [],
        "department_ids": [department_id] if department_id else [],
    }
    if existing and existing["status"] == files_store.STATUS_INDEXED:
        same_version = (
            existing.get("doc_group_id") == fields["doc_group_id"]
            and _same_grades(existing, fields)
            and existing.get("effective_from", "") == fields["effective_from"]
            and existing.get("effective_to", "") == fields["effective_to"]
        )
        if same_version and _same_scope(existing, scope):
            updates = {}
            if title:
                updates["title"] = title.strip()
            if roles is not None:
                updates["roles"] = roles
            if department_id:
                # 同版本内容重复上传：把新学院并入权限并集，不重复存向量
                files_store.merge_departments(existing["doc_id"], [department_id])
                if not existing.get("department_id"):
                    # 旧记录没有主学院时补上，保证按学院过滤能命中
                    files_store.update_meta(existing["doc_id"], department_id=department_id)
            if updates or fields.get("version_label"):
                files_store.update_meta(
                    existing["doc_id"],
                    title=updates.get("title"),
                    roles=updates.get("roles"),
                )
                files_store.update_version(
                    existing["doc_id"],
                    version_label=fields["version_label"] or None,
                )
                # 判重分支也要同步 LanceDB 冗余列，否则 search_text 与过滤列不一致
                updated = files_store.get(existing["doc_id"]) or {}
                store.update_metadata(
                    existing["doc_id"],
                    version_label=updated.get("version_label", ""),
                    lifecycle_status=updated.get("lifecycle_status", "published"),
                    effective_from=updated.get("effective_from", ""),
                    effective_to=updated.get("effective_to", ""),
                    applicable_grades=updated.get("applicable_grades") or [],
                    roles=updated.get("roles") or [],
                    department_ids=updated.get("department_ids") or [],
                )
            return {
                "ok": True,
                "skipped": True,
                "doc_id": existing["doc_id"],
                "version": files_store.version_info(existing),
                "message": "内容与版本均未变化，已更新可见范围",
            }
        if same_version and department_id and (
            roles is None or sorted(existing.get("roles") or []) == sorted(roles)
        ):
            # 同版本同角色、只是新增学院：合并权限并集，不重复存向量
            files_store.merge_departments(existing["doc_id"], [department_id])
            if not existing.get("department_id"):
                files_store.update_meta(existing["doc_id"], department_id=department_id)
            return {
                "ok": True,
                "skipped": True,
                "doc_id": existing["doc_id"],
                "version": files_store.version_info(existing),
                "message": "内容相同，已合并学院可见范围",
            }

    if mode == versions.REPLACE_OVERWRITE:
        if not replace_doc_id:
            raise IngestError("勘误替换必须指定 replace_doc_id（--replace）")
        target_record = files_store.get(replace_doc_id)
        if target_record is None:
            raise IngestTargetMissing(f"没有这篇文档：{replace_doc_id}")
        if target_record.get("doc_group_id") != fields["doc_group_id"]:
            raise IngestError("勘误替换的目标必须与本次上传属于同一文档族")

    doc_id = files_store.new_doc_id()
    target = config.knowledge_files_dir() / f"{doc_id}{path.suffix.lower()}"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, target)
    try:
        stored_path = target.relative_to(BACKEND_ROOT).as_posix()
    except ValueError:
        # 目录配到了 backend/ 之外（如测试临时目录），直接存绝对路径
        stored_path = target.as_posix()

    files_store.create_with_version_no(
        doc_id=doc_id,
        title=display_title,
        filename=display_name,
        source_type=path.suffix.lower().lstrip("."),
        stored_path=stored_path,
        content_hash=digest,
        roles=roles or [],
        size=path.stat().st_size,
        department_id=department_id,
        normalized_hash=norm_hash,
        supersedes_doc_id=replace_doc_id or "",
        **fields,
    )

    try:
        reuse_from = None
        if existing and existing["status"] == files_store.STATUS_INDEXED:
            reuse_from = existing
        rows, summary = _rows_for_file(
            doc_id,
            display_title,
            path,
            allow_truncate=allow_truncate,
            version=fields,
            roles=roles or [],
            department_ids=[department_id] if department_id else [],
            reuse_from=reuse_from,
        )
        _ensure_store_schema()
        store.upsert(rows)
    except Exception as exc:
        files_store.mark_failed(doc_id, str(exc))
        raise IngestError(str(exc)) from exc
    if refresh_fts:
        _refresh_fts()

    sections = sorted({row["section"] for row in rows if row["section"]})
    files_store.mark_indexed(
        doc_id,
        chunk_count=len(rows),
        sections=sections,
        parser_version=parsers.PARSER_VERSION,
        ingest_summary=summary,
    )

    superseded: list[dict] = []
    if mode == versions.REPLACE_SUPERSEDE:
        record = files_store.get(doc_id) or {}
        superseded = _apply_supersede(fields["doc_group_id"], record, fields["effective_from"])
        if superseded and not record.get("supersedes_doc_id"):
            # 版本链：多前代时取版本号最大的一版
            previous = max(
                (item for item in superseded if item.get("doc_id")),
                key=lambda item: (files_store.get(item["doc_id"]) or {}).get("version_no", 0),
                default=None,
            )
            if previous:
                files_store.update_version_chain(doc_id, previous["doc_id"])
    elif mode == versions.REPLACE_OVERWRITE and replace_doc_id:
        files_store.set_lifecycle(replace_doc_id, versions.STATUS_DEPRECATED)
        superseded = [
            {"doc_id": replace_doc_id, "lifecycle_status": versions.STATUS_DEPRECATED}
        ]

    return {
        "ok": True,
        "skipped": False,
        "doc_id": doc_id,
        "chunks": len(rows),
        "truncated": bool(summary.get("truncated")),
        "ingest_summary": summary,
        "version": files_store.version_info(files_store.get(doc_id) or {}),
        "superseded": superseded,
    }


def _removed_reason(block: dict) -> str:
    """dry-run 抽样里标注块被删除的类别。"""
    text = (block.get("text") or "").strip()
    if not text:
        return "empty"
    summary_reasons = block.get("_reason")
    if summary_reasons:
        return summary_reasons
    toc_head = text.startswith("目") and "录" in text[:4]
    if toc_head:
        return "toc"
    if text.isdigit():
        return "page_number"
    return "noise"


def dry_run(path: str | Path, *, preview_chunks: int = 5, sample_removed: int = 10) -> dict:
    """只解析、清洗、切块，不落库不编码，供 CLI --dry-run 核查清洗效果。

    什么时候该用我：清洗规则调整或新文件首次入库前，确认页眉/目录剔除与
    保留率是否合理，再决定正式导入。
    """
    path = Path(path)
    _validate(path)
    blocks = parsers.parse_blocks(path)
    raw = {block["block_id"]: block for block in blocks}
    cleaned, summary = cleaner.clean_blocks(blocks, source_type=path.suffix.lower().lstrip("."))
    kept_ids = {block["block_id"] for block in cleaned}

    size = config.knowledge_chunk_size()
    overlap = config.knowledge_chunk_overlap()
    pieces = chunker.split_blocks(cleaned, size, overlap)

    removed = [
        {
            "page": block.get("page"),
            "section": block.get("section"),
            "reason": _removed_reason(block),
            "text": block.get("text", "")[:80],
        }
        for block_id, block in raw.items()
        if block_id not in kept_ids
    ]
    return {
        "ok": True,
        "dry_run": True,
        "file": path.name,
        "pages": summary.get("pages"),
        "blocks_raw": summary.get("blocks_raw"),
        "blocks_clean": summary.get("blocks_clean"),
        "chunks_total": len(pieces),
        "chunks_preview": [
            {"section": piece["section"], "content": piece["content"][:200]}
            for piece in pieces[:preview_chunks]
        ],
        "sample_removed": removed[:sample_removed],
        "ingest_summary": summary,
    }


def ingest_many(
    path: str | Path,
    *,
    title: str | None = None,
    roles: list[str] | None = None,
    department: str | None = None,
    allow_truncate: bool = False,
    group_id: str | None = None,
    version_label: str | None = None,
    grades: str | None = None,
    effective_from: str | None = None,
    effective_to: str | None = None,
    replace_mode: str = versions.REPLACE_PARALLEL,
    replace_doc_id: str | None = None,
) -> list[dict]:
    """导入文件或目录（递归）；单个失败不影响其余文件，全文索引只重建一次。"""
    path = Path(path)
    if path.is_file():
        return [
            ingest_path(
                path,
                title=title,
                roles=roles,
                department=department,
                allow_truncate=allow_truncate,
                group_id=group_id,
                version_label=version_label,
                grades=grades,
                effective_from=effective_from,
                effective_to=effective_to,
                replace_mode=replace_mode,
                replace_doc_id=replace_doc_id,
            )
        ]
    if not path.is_dir():
        raise IngestError(f"路径不存在：{path}")

    results = []
    changed = False
    for item in sorted(path.rglob("*")):
        if not item.is_file() or item.suffix.lower() not in parsers.SUPPORTED_EXTENSIONS:
            continue
        try:
            result = ingest_path(
                item,
                roles=roles,
                department=department,
                allow_truncate=allow_truncate,
                refresh_fts=False,
                group_id=group_id,
                version_label=version_label,
                grades=grades,
                effective_from=effective_from,
                effective_to=effective_to,
                replace_mode=replace_mode,
                replace_doc_id=replace_doc_id,
            )
            changed = changed or not result.get("skipped")
            results.append(result)
        except IngestError as exc:
            results.append({"ok": False, "file": str(item), "error": str(exc)})
    if not results:
        raise IngestError("目录里没有可导入的文件（docx / pdf / xlsx / md / txt）")
    if changed:
        _refresh_fts()
    return results


def _reuse_vectors(
    previous: dict | None,
    title: str,
    version_label: str,
    pieces: list[dict],
    search_texts: list[str],
) -> list[list[float]]:
    """同内容新版本：沿用旧块向量，跳过 ONNX 重算。

    仅当旧记录的标题与版次都和本次一致（search_text 前缀不变）且块数相同才复用，
    否则退回正常编码，避免把旧向量错配到新文本上。
    """
    if previous and previous.get("title") == title and (
        previous.get("version_label") or ""
    ) == (version_label or ""):
        try:
            safe_id = previous["doc_id"].replace("'", "''")
            rows = (
                store.open_table()
                .search()
                .where(f"doc_id = '{safe_id}'", prefilter=True)
                .limit(100000)
                .to_list()
            )
            if len(rows) == len(pieces):
                by_index = {int(row.get("chunk_index") or 0): row for row in rows}
                if all(index in by_index for index in range(len(pieces))):
                    return [by_index[index]["vector"] for index in range(len(pieces))]
        except Exception:
            logger.exception("reuse vectors failed doc_id=%s", previous.get("doc_id"))
    return embeddings.embed(search_texts)


def _version_of(record: dict) -> dict:
    """从文件记录取出 _rows_for_file 需要的版本元数据。"""
    return {
        "doc_group_id": record.get("doc_group_id", ""),
        "version_label": record.get("version_label", ""),
        "applicable_grades": record.get("applicable_grades") or [],
        "lifecycle_status": record.get("lifecycle_status", "published"),
        "effective_from": record.get("effective_from", ""),
        "effective_to": record.get("effective_to", ""),
    }


def _scopes_of(record: dict) -> tuple[list[str], list[str]]:
    department_ids = list(record.get("department_ids") or [])
    if record.get("department_id") and record["department_id"] not in department_ids:
        department_ids.append(record["department_id"])
    return list(record.get("roles") or []), department_ids


def kept_rows_for_record(record: dict) -> list[dict]:
    """rebuild --only-outdated 用：解析器版本未变时直接取已有向量块。"""
    if not store.exists():
        return build_rows_for_record(record)
    safe_id = record["doc_id"].replace("'", "''")
    try:
        table = store.open_table()
        return table.search().where(f"doc_id = '{safe_id}'", prefilter=True).limit(100000).to_list()
    except Exception:
        logger.exception("read existing rows failed doc_id=%s", record["doc_id"])
        return build_rows_for_record(record)


def build_rows_for_record(record: dict) -> list[dict]:
    """重建索引时用：按记录重新解析已落盘的文件。"""
    rows, _ = build_rows_and_summary_for_record(record)
    return rows


def build_rows_and_summary_for_record(record: dict) -> tuple[list[dict], dict]:
    """重建文件索引时返回向量块与质量报告，供索引写入成功后同步文件状态。"""
    path = files_store.stored_file_path(record)
    if not path.is_file():
        raise IngestError(f"原文缺失：{record['stored_path']}")
    roles, department_ids = _scopes_of(record)
    return _rows_for_file(
        record["doc_id"],
        record["title"],
        path,
        allow_truncate=True,
        version=_version_of(record),
        roles=roles,
        department_ids=department_ids,
    )


def retry_doc(doc_id: str) -> dict:
    """重试一篇失败文件：用已落盘的原文重新解析、切块、嵌入并写入索引。

    什么时候该用我：管理员在文件列表点「重试」，或命令行
    `cli retry <doc_id>`；只处理 failed 记录，不重新上传、不全量重建。
    """
    record = files_store.get(doc_id)
    if record is None:
        raise IngestError(f"没有这篇文档：{doc_id}")
    if record["status"] == files_store.STATUS_INDEXED:
        return {
            "ok": True,
            "skipped": True,
            "doc_id": doc_id,
            "message": "已经入库，无需重试",
        }

    files_store.mark_retry_started(doc_id)
    path = files_store.stored_file_path(record)
    if not path.is_file():
        message = f"原文缺失：{record.get('stored_path') or path}"
        files_store.mark_failed(doc_id, message)
        raise IngestError(message)

    try:
        _validate(path)
        roles, department_ids = _scopes_of(record)
        rows, summary = _rows_for_file(
            doc_id,
            record["title"],
            path,
            allow_truncate=True,
            version=_version_of(record),
            roles=roles,
            department_ids=department_ids,
        )
        _ensure_store_schema()
        # 上一次失败可能留下半批块，先清掉再写，避免重复
        store.delete_doc(doc_id)
        store.upsert(rows)
    except Exception as exc:
        message = str(exc) or exc.__class__.__name__
        files_store.mark_failed(doc_id, message)
        raise IngestError(message) from exc

    _refresh_fts()
    sections = sorted({row["section"] for row in rows if row["section"]})
    files_store.mark_indexed(
        doc_id,
        chunk_count=len(rows),
        sections=sections,
        parser_version=parsers.PARSER_VERSION,
        ingest_summary=summary,
    )
    return {
        "ok": True,
        "skipped": False,
        "doc_id": doc_id,
        "chunks": len(rows),
        "retried": True,
    }


def retry_failed() -> list[dict]:
    """批量重试所有 failed 文件；单个失败不影响其余文件。"""
    results: list[dict] = []
    for record in files_store.list_files(status=files_store.STATUS_FAILED):
        try:
            results.append(retry_doc(record["doc_id"]))
        except IngestError as exc:
            results.append(
                {
                    "ok": False,
                    "doc_id": record["doc_id"],
                    "file": record.get("filename", ""),
                    "error": str(exc),
                }
            )
    return results


def remove_doc(doc_id: str) -> dict:
    """删除一篇文件：向量块、磁盘文件与记录。"""
    record = files_store.get(doc_id)
    if record is None:
        raise IngestError(f"没有这篇文档：{doc_id}")

    removed = store.delete_doc(doc_id)
    if removed:
        _refresh_fts()
    warning = ""
    path = files_store.stored_file_path(record)
    if path.is_file():
        path.unlink()
    else:
        warning = "原文不存在，已只删除记录与向量块"
    files_store.delete(doc_id)
    return {"ok": True, "doc_id": doc_id, "chunks": removed, "warning": warning}


def list_docs(status: str | None = None) -> list[dict]:
    """列出已导入文件。"""
    return files_store.list_files(status)
