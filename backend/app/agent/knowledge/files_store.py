# 知识库文件表：一条记录对应一篇导入的文件，原文落磁盘、向量落 LanceDB。
# 表在首次使用时按模型定义创建，避免改动公共的 init_db()。

import json
import threading
import time
import uuid
from pathlib import Path

from sqlalchemy import Float, Integer, Text, inspect
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, database_url, get_engine, get_session

STATUS_PENDING = "pending"
STATUS_INDEXED = "indexed"
STATUS_FAILED = "failed"

_schema_checked: set[str] = set()
# ensure_schema 是「检查—建表—记录」三步，多线程首次并发时非原子；用锁串行化
_schema_lock = threading.Lock()


class KnowledgeFile(Base):
    """一篇导入知识库的文件及其索引状态。"""

    __tablename__ = "knowledge_files"

    doc_id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    stored_path: Mapped[str] = mapped_column(Text, nullable=False)  # 相对 backend/
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)  # 普通索引，同内容可多版本
    roles: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON 数组
    department_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sections: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON 数组
    status: Mapped[str] = mapped_column(Text, nullable=False, default=STATUS_PENDING)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parser_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_retry_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    ingest_summary: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    doc_group_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    version_label: Mapped[str] = mapped_column(Text, nullable=False, default="")
    applicable_grades: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    effective_from: Mapped[str] = mapped_column(Text, nullable=False, default="")
    effective_to: Mapped[str] = mapped_column(Text, nullable=False, default="")
    lifecycle_status: Mapped[str] = mapped_column(Text, nullable=False, default="published")
    supersedes_doc_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    normalized_hash: Mapped[str] = mapped_column(Text, nullable=False, default="")
    department_ids: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)


VERSION_COLUMNS = {
    "ingest_summary": "TEXT NOT NULL DEFAULT '{}'",
    "doc_group_id": "TEXT NOT NULL DEFAULT ''",
    "version_no": "INTEGER NOT NULL DEFAULT 1",
    "version_label": "TEXT NOT NULL DEFAULT ''",
    "applicable_grades": "TEXT NOT NULL DEFAULT '[]'",
    "effective_from": "TEXT NOT NULL DEFAULT ''",
    "effective_to": "TEXT NOT NULL DEFAULT ''",
    "lifecycle_status": "TEXT NOT NULL DEFAULT 'published'",
    "supersedes_doc_id": "TEXT NOT NULL DEFAULT ''",
    "normalized_hash": "TEXT NOT NULL DEFAULT ''",
    "department_ids": "TEXT NOT NULL DEFAULT '[]'",
}


def _ensure_retry_columns() -> None:
    """给旧库补重试、质量报告与版本相关列；SQLite / MySQL 都支持 ADD COLUMN。"""
    columns = {column["name"] for column in inspect(get_engine()).get_columns("knowledge_files")}
    statements = []
    if "last_error" not in columns:
        statements.append("ADD COLUMN last_error TEXT NOT NULL DEFAULT ''")
    if "retry_count" not in columns:
        statements.append("ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0")
    if "last_retry_at" not in columns:
        statements.append("ADD COLUMN last_retry_at FLOAT")
    for name, definition in VERSION_COLUMNS.items():
        if name not in columns:
            statements.append(f"ADD COLUMN {name} {definition}")
    if not statements:
        return
    with get_engine().begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(f"ALTER TABLE knowledge_files {statement}")


def _is_sqlite() -> bool:
    return database_url().startswith("sqlite")


def _legacy_unique_hash() -> bool:
    """旧表的 content_hash 是否还带 UNIQUE 约束。"""
    if not _is_sqlite():
        return False
    try:
        with get_engine().connect() as connection:
            row = connection.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='knowledge_files'"
            ).first()
    except Exception:
        return False
    sql = (row[0] if row and row[0] else "").lower()
    return "unique" in sql and "content_hash" in sql


def ensure_indexes() -> None:
    """版本与判重索引：新旧库都建一遍（幂等）。"""
    if not _is_sqlite():
        return
    statements = [
        "CREATE INDEX IF NOT EXISTS ix_knowledge_files_content_hash "
        "ON knowledge_files(content_hash)",
        "CREATE INDEX IF NOT EXISTS ix_knowledge_files_normalized_hash "
        "ON knowledge_files(normalized_hash)",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_files_group_version "
        "ON knowledge_files(doc_group_id, version_no)",
        "CREATE INDEX IF NOT EXISTS ix_knowledge_files_lifecycle "
        "ON knowledge_files(lifecycle_status)",
    ]
    with get_engine().begin() as connection:
        for statement in statements:
            try:
                connection.exec_driver_sql(statement)
            except Exception:
                # 已有重复 (doc_group_id, version_no) 时唯一索引会失败，先跳过等 doctor 处理
                pass


def _migrate_drop_unique_hash() -> None:
    """重建 knowledge_files，去掉 content_hash 的 UNIQUE，补版本列与索引。

    SQLite 不能原地删除列级 UNIQUE，只能建新表复制。复制完立刻把
    doc_group_id 为空的历史记录回填成「各自独立成组」，保持迁移前行为。
    """
    from sqlalchemy import MetaData, Table

    engine = get_engine()
    with engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE knowledge_files RENAME TO knowledge_files_legacy")
        KnowledgeFile.__table__.create(bind=connection)
        columns = ", ".join(KnowledgeFile.__table__.columns.keys())
        connection.exec_driver_sql(
            f"INSERT INTO knowledge_files ({columns}) SELECT {columns} FROM knowledge_files_legacy"
        )
        connection.exec_driver_sql(
            "UPDATE knowledge_files SET doc_group_id = 'grp-' || doc_id WHERE doc_group_id = ''"
        )
        connection.exec_driver_sql("DROP TABLE knowledge_files_legacy")
    ensure_indexes()


def ensure_schema() -> None:
    """建表（已存在则跳过），并迁移学院列、重试列、版本列与 content_hash 索引。

    首次并发调用时用模块级锁串行化，避免「检查—建表—记录」三步之间的竞态
    （表现是 `table knowledge_files already exists`）。
    """
    url = database_url()
    if url in _schema_checked:
        return
    with _schema_lock:
        if url in _schema_checked:
            return
        from app.auth import departments

        departments.migrate_legacy()
        Base.metadata.create_all(bind=get_engine(), tables=[KnowledgeFile.__table__])
        _ensure_retry_columns()
        if _legacy_unique_hash():
            _migrate_drop_unique_hash()
            _ensure_retry_columns()
        ensure_indexes()
        _schema_checked.add(url)


def table_exists() -> bool:
    """只读判断表是否存在，不触发建表（检索路径用）。"""
    try:
        return inspect(get_engine()).has_table("knowledge_files")
    except Exception:
        return False


def new_doc_id() -> str:
    """生成 file-xxxxxxxx 形式的文档 ID。"""
    return f"file-{uuid.uuid4().hex[:8]}"


def _to_dict(row: KnowledgeFile) -> dict:
    return {
        "doc_id": row.doc_id,
        "title": row.title,
        "filename": row.filename,
        "source_type": row.source_type,
        "stored_path": row.stored_path,
        "content_hash": row.content_hash,
        "roles": json.loads(row.roles or "[]"),
        "department_id": row.department_id or "",
        "sections": json.loads(row.sections or "[]"),
        "status": row.status,
        "chunk_count": row.chunk_count,
        "size": row.size,
        "parser_version": row.parser_version,
        "last_error": row.last_error or "",
        "retry_count": row.retry_count or 0,
        "last_retry_at": row.last_retry_at,
        "ingest_summary": json.loads(row.ingest_summary or "{}"),
        "doc_group_id": row.doc_group_id or "",
        "version_no": row.version_no or 1,
        "version_label": row.version_label or "",
        "applicable_grades": json.loads(row.applicable_grades or "[]"),
        "effective_from": row.effective_from or "",
        "effective_to": row.effective_to or "",
        "lifecycle_status": row.lifecycle_status or "published",
        "supersedes_doc_id": row.supersedes_doc_id or "",
        "normalized_hash": row.normalized_hash or "",
        "department_ids": json.loads(row.department_ids or "[]"),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def version_info(record: dict) -> dict:
    """检索与接口统一使用的版本信息对象。"""
    return {
        "doc_group_id": record.get("doc_group_id", ""),
        "version_no": record.get("version_no", 1),
        "version_label": record.get("version_label", ""),
        "applicable_grades": record.get("applicable_grades") or [],
        "effective_from": record.get("effective_from", ""),
        "effective_to": record.get("effective_to", ""),
        "lifecycle_status": record.get("lifecycle_status", "published"),
        "supersedes_doc_id": record.get("supersedes_doc_id", ""),
    }


def find_by_hash(content_hash: str, *, exclude_doc_id: str | None = None) -> dict | None:
    """按文件字节 hash 查已有记录；同一内容可能有多条（不同年级/学院）。"""
    ensure_schema()
    with get_session() as session:
        query = session.query(KnowledgeFile).filter(
            KnowledgeFile.content_hash == content_hash
        )
        if exclude_doc_id:
            query = query.filter(KnowledgeFile.doc_id != exclude_doc_id)
        row = query.order_by(KnowledgeFile.created_at).first()
        return _to_dict(row) if row else None


def find_by_hashes(
    content_hash: str, normalized_hash: str, *, exclude_doc_id: str | None = None
) -> dict | None:
    """按字节 hash 或最小归一化 hash 查已有记录。"""
    ensure_schema()
    with get_session() as session:
        query = session.query(KnowledgeFile).filter(
            (KnowledgeFile.content_hash == content_hash)
            | ((KnowledgeFile.normalized_hash == normalized_hash) & (KnowledgeFile.normalized_hash != ""))
        )
        if exclude_doc_id:
            query = query.filter(KnowledgeFile.doc_id != exclude_doc_id)
        row = query.order_by(KnowledgeFile.created_at).first()
        return _to_dict(row) if row else None


def list_group(doc_group_id: str) -> list[dict]:
    """同组全部版本，按 version_no 升序。"""
    ensure_schema()
    with get_session() as session:
        rows = (
            session.query(KnowledgeFile)
            .filter(KnowledgeFile.doc_group_id == doc_group_id)
            .order_by(KnowledgeFile.version_no)
            .all()
        )
        return [_to_dict(row) for row in rows]


def list_groups() -> list[dict]:
    """全部文档族及其版本，按组内最新记录时间排序。"""
    ensure_schema()
    with get_session() as session:
        rows = session.query(KnowledgeFile).order_by(KnowledgeFile.created_at).all()
    groups: dict[str, list[dict]] = {}
    for row in rows:
        record = _to_dict(row)
        groups.setdefault(record["doc_group_id"], []).append(record)
    result = []
    for group_id, versions in groups.items():
        versions.sort(key=lambda item: item["version_no"])
        latest = versions[-1]
        result.append(
            {
                "doc_group_id": group_id,
                "title": latest["title"],
                "versions": [
                    {
                        "doc_id": item["doc_id"],
                        "version_no": item["version_no"],
                        "version_label": item["version_label"],
                        "applicable_grades": item["applicable_grades"],
                        "effective_from": item["effective_from"],
                        "effective_to": item["effective_to"],
                        "lifecycle_status": item["lifecycle_status"],
                        "status": item["status"],
                        "chunk_count": item["chunk_count"],
                    }
                    for item in versions
                ],
            }
        )
    result.sort(key=lambda item: item["versions"][-1]["version_no"], reverse=True)
    return result


def next_version_no(doc_group_id: str) -> int:
    """组内下一个版本号（只读预估，不保证并发唯一）。"""
    ensure_schema()
    with get_session() as session:
        rows = (
            session.query(KnowledgeFile.version_no)
            .filter(KnowledgeFile.doc_group_id == doc_group_id)
            .all()
        )
        return max((row[0] or 0 for row in rows), default=0) + 1


def create_with_version_no(**fields) -> int:
    """在 BEGIN IMMEDIATE 事务内分配版本号并插入记录，返回最终 version_no。

    SQLite 下 `BEGIN IMMEDIATE` 会先拿写锁，保证同组并发上传不会撞号；
    唯一索引 `ux_knowledge_files_group_version` 作为最后一道兜底。
    """
    ensure_schema()
    group = fields.get("doc_group_id") or ""
    now = time.time()
    with get_engine().begin() as connection:
        if _is_sqlite():
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        row = connection.exec_driver_sql(
            "SELECT COALESCE(MAX(version_no), 0) FROM knowledge_files WHERE doc_group_id = ?",
            (group,),
        ).first()
        version_no = int(row[0]) + 1 if row else 1
        fields = dict(fields)
        fields["version_no"] = version_no
        fields.update(created_at=now, updated_at=now)
        _insert(connection, fields)
    return version_no


_INSERT_DEFAULTS = {
    # 必填列：create() 有默认，raw insert 也要有，避免两个入口行为不对称
    "doc_id": "",
    "title": "",
    "filename": "",
    "source_type": "",
    "stored_path": "",
    "content_hash": "",
    "size": 0,
    "department_id": "",
    "doc_group_id": "",
    "sections": [],
    "ingest_summary": {},
    "applicable_grades": [],
    "department_ids": [],
    "roles": [],
    "status": STATUS_PENDING,
    "chunk_count": 0,
    "parser_version": 0,
    "last_error": "",
    "retry_count": 0,
    "version_no": 1,
    "version_label": "",
    "effective_from": "",
    "effective_to": "",
    "lifecycle_status": "published",
    "supersedes_doc_id": "",
    "normalized_hash": "",
    "created_at": 0.0,
    "updated_at": 0.0,
}


def _insert(connection, fields: dict) -> None:
    """按字段字典插入一行；未给出的列用列默认值补齐（NOT NULL 列必须有值）。"""
    merged = {**_INSERT_DEFAULTS, **fields}
    columns = []
    values = []
    for column in KnowledgeFile.__table__.columns:
        name = column.name
        if name in merged:
            columns.append(name)
            values.append(_to_db_value(name, merged[name]))
    placeholders = ", ".join("?" for _ in columns)
    connection.exec_driver_sql(
        f"INSERT INTO knowledge_files ({', '.join(columns)}) VALUES ({placeholders})",
        tuple(values),
    )


def _to_db_value(name: str, value):
    if name in ("roles", "sections", "applicable_grades", "department_ids"):
        return json.dumps(value or [], ensure_ascii=False)
    if name == "ingest_summary":
        return json.dumps(value or {}, ensure_ascii=False)
    return value


def get(doc_id: str) -> dict | None:
    ensure_schema()
    with get_session() as session:
        row = session.get(KnowledgeFile, doc_id)
        return _to_dict(row) if row else None


def create(
    *,
    doc_id: str,
    title: str,
    filename: str,
    source_type: str,
    stored_path: str,
    content_hash: str,
    roles: list[str],
    size: int,
    department_id: str = "",
    status: str = STATUS_PENDING,
    doc_group_id: str = "",
    version_no: int = 1,
    version_label: str = "",
    applicable_grades: list[str] | None = None,
    effective_from: str = "",
    effective_to: str = "",
    lifecycle_status: str = "published",
    supersedes_doc_id: str = "",
    normalized_hash: str = "",
    department_ids: list[str] | None = None,
) -> None:
    ensure_schema()
    now = time.time()
    with get_session() as session:
        session.add(
            KnowledgeFile(
                doc_id=doc_id,
                title=title,
                filename=filename,
                source_type=source_type,
                stored_path=stored_path,
                content_hash=content_hash,
                roles=json.dumps(roles, ensure_ascii=False),
                department_id=department_id or "",
                sections="[]",
                status=status,
                chunk_count=0,
                size=size,
                parser_version=0,
                ingest_summary="{}",
                doc_group_id=doc_group_id or f"grp-{doc_id}",
                version_no=version_no or 1,
                version_label=version_label or "",
                applicable_grades=json.dumps(applicable_grades or [], ensure_ascii=False),
                effective_from=effective_from or "",
                effective_to=effective_to or "",
                lifecycle_status=lifecycle_status or "published",
                supersedes_doc_id=supersedes_doc_id or "",
                normalized_hash=normalized_hash or "",
                department_ids=json.dumps(department_ids or [], ensure_ascii=False),
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def update_version(
    doc_id: str,
    *,
    version_label: str | None = None,
    applicable_grades: list[str] | None = None,
    effective_from: str | None = None,
    effective_to: str | None = None,
    lifecycle_status: str | None = None,
) -> None:
    """只改版本元信息，不重新解析不重算向量。"""
    ensure_schema()
    with get_session() as session:
        row = session.get(KnowledgeFile, doc_id)
        if row is None:
            return
        if version_label is not None:
            row.version_label = version_label
        if applicable_grades is not None:
            row.applicable_grades = json.dumps(applicable_grades, ensure_ascii=False)
        if effective_from is not None:
            row.effective_from = effective_from
        if effective_to is not None:
            row.effective_to = effective_to
        if lifecycle_status is not None:
            row.lifecycle_status = lifecycle_status
        row.updated_at = time.time()
        session.commit()


def set_lifecycle(doc_id: str, status: str) -> None:
    update_version(doc_id, lifecycle_status=status)


def close_window(doc_id: str, effective_to: str) -> None:
    update_version(doc_id, effective_to=effective_to)


def update_version_chain(doc_id: str, supersedes_doc_id: str) -> None:
    """记录版本链：本版替代了哪个 doc_id。"""
    ensure_schema()
    with get_session() as session:
        row = session.get(KnowledgeFile, doc_id)
        if row is None:
            return
        row.supersedes_doc_id = supersedes_doc_id or ""
        row.updated_at = time.time()
        session.commit()


def merge_departments(doc_id: str, department_ids: list[str]) -> None:
    """学院权限并集合并。"""
    ensure_schema()
    with get_session() as session:
        row = session.get(KnowledgeFile, doc_id)
        if row is None:
            return
        current = set(json.loads(row.department_ids or "[]"))
        current.update(item for item in department_ids if item)
        row.department_ids = json.dumps(sorted(current), ensure_ascii=False)
        row.updated_at = time.time()
        session.commit()


def update_meta(
    doc_id: str,
    *,
    title: str | None = None,
    roles: list[str] | None = None,
    department_id: str | None = None,
) -> None:
    """内容没变时只更新标题 / 可见范围（角色、学院）。"""
    ensure_schema()
    with get_session() as session:
        row = session.get(KnowledgeFile, doc_id)
        if row is None:
            return
        if title:
            row.title = title
        if roles is not None:
            row.roles = json.dumps(roles, ensure_ascii=False)
        if department_id is not None:
            row.department_id = department_id
            # 主学院同步进权限并集，供 LanceDB 前置过滤使用
            current = set(json.loads(row.department_ids or "[]"))
            current.add(department_id)
            row.department_ids = json.dumps(sorted(current) if department_id else [], ensure_ascii=False)
        row.updated_at = time.time()
        session.commit()


def mark_indexed(
    doc_id: str,
    *,
    chunk_count: int,
    sections: list[str],
    parser_version: int,
    ingest_summary: dict | None = None,
) -> None:
    ensure_schema()
    with get_session() as session:
        row = session.get(KnowledgeFile, doc_id)
        if row is None:
            return
        row.status = STATUS_INDEXED
        row.chunk_count = chunk_count
        row.sections = json.dumps(sections, ensure_ascii=False)
        row.parser_version = parser_version
        row.last_error = ""
        if ingest_summary is not None:
            row.ingest_summary = json.dumps(ingest_summary, ensure_ascii=False)
        row.updated_at = time.time()
        session.commit()


def mark_retry_started(doc_id: str) -> None:
    """记录一次重试开始：次数 +1，清空旧错误，失败时再写回原因。"""
    ensure_schema()
    with get_session() as session:
        row = session.get(KnowledgeFile, doc_id)
        if row is None:
            return
        row.retry_count = (row.retry_count or 0) + 1
        row.last_retry_at = time.time()
        row.last_error = ""
        row.status = STATUS_PENDING
        row.updated_at = time.time()
        session.commit()


def mark_failed(doc_id: str, error: str | None = None) -> None:
    ensure_schema()
    with get_session() as session:
        row = session.get(KnowledgeFile, doc_id)
        if row is None:
            return
        row.status = STATUS_FAILED
        row.last_error = (error or "")[:2000]
        row.updated_at = time.time()
        session.commit()


def list_files(status: str | None = None) -> list[dict]:
    ensure_schema()
    with get_session() as session:
        query = session.query(KnowledgeFile)
        if status:
            query = query.filter(KnowledgeFile.status == status)
        rows = query.order_by(KnowledgeFile.created_at).all()
        return [_to_dict(row) for row in rows]


def delete(doc_id: str) -> None:
    ensure_schema()
    with get_session() as session:
        row = session.get(KnowledgeFile, doc_id)
        if row is not None:
            session.delete(row)
            session.commit()


def delete_all() -> None:
    """清空文件记录，供备份恢复使用。"""
    ensure_schema()
    with get_session() as session:
        session.query(KnowledgeFile).delete()
        session.commit()


def visible_records(role: str | None, department_id: str | None = None) -> list[dict]:
    """当前身份可见的已索引文件；表不存在时返回空列表，且不触发建表。

    可见条件：roles 放行（对管理员同样生效），且学院为空（全校）或与用户学院一致；
    管理员只豁免学院限制，不豁免 roles。`department_ids` 非空时按并集判断。
    """
    if not table_exists():
        return []
    # 已有旧表需要先补字段，否则直接 ORM 查询会报「no such column」。
    # 空库仍在上面返回，不为一次普通问答创建文件表。
    ensure_schema()
    with get_session() as session:
        rows = (
            session.query(KnowledgeFile)
            .filter(KnowledgeFile.status == STATUS_INDEXED)
            .all()
        )
        result = []
        for row in rows:
            record = _to_dict(row)
            # roles 对所有人（含管理员）生效；学院只限制非管理员
            if record["roles"] and role not in record["roles"]:
                continue
            if role != "admin":
                departments = set(record.get("department_ids") or [])
                if record.get("department_id"):
                    departments.add(record["department_id"])
                if departments and department_id not in departments:
                    continue
            result.append(record)
        return result


def visible_doc_ids(role: str | None, department_id: str | None = None) -> set[str]:
    """当前身份能检索的文件 doc_id。"""
    return {record["doc_id"] for record in visible_records(role, department_id)}


def count(status: str | None = None) -> int:
    if not table_exists():
        return 0
    with get_session() as session:
        query = session.query(KnowledgeFile)
        if status:
            query = query.filter(KnowledgeFile.status == status)
        return query.count()


def stored_file_path(record: dict) -> Path:
    """把记录里的路径还原成绝对路径；相对路径按 backend/ 解析。"""
    path = Path(record["stored_path"])
    if path.is_absolute():
        return path
    return Path(__file__).resolve().parents[3] / path
