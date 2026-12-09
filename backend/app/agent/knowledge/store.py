# LanceDB 存储层：建表、写入、向量检索、全文检索、元数据。
# 表里一行是一个切块；向量维度由配置决定。

import json
import logging
import os
import shutil
import time
from pathlib import Path

import pyarrow as pa

from app.agent import config

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 3
META_FILE = "meta.json"


def meta_path() -> Path:
    return config.lancedb_dir() / META_FILE


def read_meta() -> dict:
    path = meta_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_meta(**fields) -> None:
    data = read_meta()
    data.update(fields)
    data["schema_version"] = SCHEMA_VERSION
    data["updated_at"] = time.time()
    config.lancedb_dir().mkdir(parents=True, exist_ok=True)
    meta_path().write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _db():
    import lancedb

    root = config.lancedb_dir()
    root.mkdir(parents=True, exist_ok=True)
    return lancedb.connect(str(root))


def _schema(dim: int) -> pa.Schema:
    return pa.schema(
        [
            pa.field("id", pa.string()),
            pa.field("doc_id", pa.string()),
            pa.field("title", pa.string()),
            pa.field("content", pa.string()),
            pa.field("chunk_index", pa.int32()),
            pa.field("source", pa.string()),
            pa.field("section", pa.string()),
            # schema v3：索引文本（不可变版本头 + 正文）、父子块与版本元数据
            pa.field("search_text", pa.string()),
            pa.field("parent_id", pa.string()),
            pa.field("parent_index", pa.int32()),
            pa.field("parent_content", pa.string()),
            pa.field("chunk_type", pa.string()),
            pa.field("version_label", pa.string()),
            pa.field("doc_group_id", pa.string()),
            pa.field("applicable_grades", pa.list_(pa.string())),
            pa.field("lifecycle_status", pa.string()),
            pa.field("effective_from", pa.string()),
            pa.field("effective_to", pa.string()),
            pa.field("roles", pa.list_(pa.string())),
            pa.field("department_ids", pa.list_(pa.string())),
            pa.field("keywords", pa.list_(pa.string())),
            pa.field("updated_at", pa.float64()),
            pa.field("vector", pa.list_(pa.float32(), dim)),
        ]
    )


def exists() -> bool:
    try:
        _db().open_table(config.knowledge_table())
        return True
    except Exception:
        return False


def open_table():
    return _db().open_table(config.knowledge_table())


def rebuild(rows: list[dict], dim: int) -> None:
    """删表重建并写入全部块。"""
    db = _db()
    name = config.knowledge_table()
    try:
        db.drop_table(name)
    except Exception:
        pass
    table = db.create_table(name, schema=_schema(dim), data=[])
    if rows:
        table.add(_normalize_rows(rows))
    write_meta(dim=dim, count=len(rows), model="bge-small-zh-v1.5", fts=False)


def _normalize_rows(rows: list[dict]) -> list[dict]:
    """按 schema 补齐缺失字段，避免旧调用方漏传新列时写入失败。"""
    defaults = {
        "search_text": "",
        "parent_id": "",
        "parent_index": 0,
        "parent_content": "",
        "chunk_type": "text",
        "version_label": "",
        "doc_group_id": "",
        "applicable_grades": [],
        "lifecycle_status": "published",
        "effective_from": "",
        "effective_to": "",
        "roles": [],
        "department_ids": [],
        "keywords": [],
    }
    result = []
    for row in rows:
        item = dict(row)
        for key, value in defaults.items():
            if key not in item:
                item[key] = value
        if not item.get("search_text"):
            item["search_text"] = item.get("content", "")
        result.append(item)
    return result


def upsert(rows: list[dict]) -> None:
    """按 id 幂等写入；表不存在时按向量维度新建。"""
    if not rows:
        return

    dim = len(rows[0]["vector"])
    if not exists():
        _db().create_table(config.knowledge_table(), schema=_schema(dim), data=[])
    table = open_table()
    prepared = _normalize_rows(rows)
    table.merge_insert("id").when_matched_update_all().when_not_matched_insert_all().execute(
        prepared
    )
    write_meta(dim=dim, count=table.count_rows(), model="bge-small-zh-v1.5", fts=False)


def search(
    vector: list[float],
    limit: int,
    where: str | None = None,
    columns: list[str] | None = None,
) -> list[dict]:
    """按余弦距离检索，返回带 _distance 的块；`where` 为前置过滤条件。"""
    if not exists():
        return []
    query = open_table().search(vector).metric("cosine")
    if where:
        query = query.where(where, prefilter=True)
    if columns:
        query = query.select(columns)
    return query.limit(limit).to_list()


def drop_columns(columns: list[str]) -> None:
    """删除列（旧 schema 迁移用）；失败只记日志。"""
    if not exists():
        return
    try:
        open_table().drop_columns(columns)
    except Exception:
        logger.exception("drop columns failed: %s", columns)


def update_metadata(doc_id: str, **fields) -> None:
    """更新一篇文档全部块的版本元数据列，不重算向量。

    以 SQLite 为准同步 LanceDB 冗余列。LanceDB 的列级 update 在列表列上不稳定，
    改为「读出该文档全部行 → 改字段 → merge_insert 写回」，行数不变、向量原样保留。
    失败只记日志，检索侧会用 SQLite 二次校验。
    """
    if not exists() or not fields:
        return
    try:
        table = open_table()
        safe_id = doc_id.replace("'", "''")
        rows = table.search().where(f"doc_id = '{safe_id}'", prefilter=True).limit(
            100000
        ).to_list()
        if not rows:
            return
        prepared = []
        for row in rows:
            item = {
                key: value
                for key, value in row.items()
                if key not in ("_distance", "_score", "_relevance_score")
            }
            item.update({name: value for name, value in fields.items() if name in item})
            prepared.append(item)
        table.merge_insert("id").when_matched_update_all().when_not_matched_insert_all().execute(
            prepared
        )
        write_meta(fts=False)
    except Exception:
        logger.exception("update metadata failed doc_id=%s", doc_id)


def fts_ready() -> bool:
    """全量索引是否已经建立。"""
    return bool(read_meta().get("fts"))


def _lance_model_home() -> Path:
    """Lance 语言模型目录；默认放在 backend/data/models 下，可用环境变量覆盖。"""
    configured = os.getenv("LANCE_LANGUAGE_MODEL_HOME", "").strip()
    if configured:
        return Path(configured)
    return config.lancedb_dir().parent / "models" / "lance_language_models"


def ensure_jieba_model() -> None:
    """把 Python jieba 包里的 dict.txt 放进 Lance 的语言模型目录。

    Lance 的 jieba 分词器从 `LANCE_LANGUAGE_MODEL_HOME/jieba/default/dict.txt`
    读取词典；这里用 pip 安装的 jieba 自带词典，避免再单独下载模型。
    """
    try:
        import jieba
    except ImportError as exc:
        raise RuntimeError("缺少 jieba 依赖，无法建立中文全文索引") from exc

    home = _lance_model_home()
    target_dir = home / "jieba" / "default"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "dict.txt"
    source = Path(jieba.__file__).parent / "dict.txt"
    if not target.is_file() or target.stat().st_size != source.stat().st_size:
        shutil.copy(source, target)
    os.environ["LANCE_LANGUAGE_MODEL_HOME"] = str(home)


def create_fts_index() -> None:
    """重建 search_text 的全文索引；数据变更后调用。

    用 LanceDB 的 jieba 词典分词，按中文词切分，不产生单字噪声。
    schema v3 起索引列是 search_text（标题 + 版次 + path + 正文），
    旧索引（v2 建在 content 上）由 rebuild 全量重建。
    """
    from lancedb.index import FTS

    ensure_jieba_model()
    open_table().create_index(
        "search_text",
        config=FTS(
            base_tokenizer="jieba/default",
            with_position=True,
        ),
    )
    write_meta(fts=True)


def search_fts(query: str, limit: int, where: str | None = None) -> list[dict]:
    """全文检索，返回带 _score（BM25）的块；没有索引或异常时返回空。"""
    query = (query or "").strip()
    if not query or not exists() or not fts_ready():
        return []
    try:
        # 重建和查询可能发生在不同进程；服务重启后也要设置中文词典路径。
        ensure_jieba_model()
        search = open_table().search(query, query_type="fts")
        if where:
            search = search.where(where, prefilter=True)
        return search.limit(limit).to_list()
    except Exception:
        logger.exception("fts search failed")
        return []


def count() -> int:
    if not exists():
        return 0
    return open_table().count_rows()


def delete_doc(doc_id: str) -> int:
    """按文档 ID 删除全部块，返回删除的行数。"""
    if not exists():
        return 0
    table = open_table()
    before = table.count_rows()
    safe_id = doc_id.replace("'", "''")
    table.delete(f"doc_id = '{safe_id}'")
    removed = before - table.count_rows()
    if removed:
        write_meta(fts=False)
    return removed


def schema_version() -> int:
    """当前索引的 schema 版本；没有索引返回 0。"""
    return int(read_meta().get("schema_version") or 0)
