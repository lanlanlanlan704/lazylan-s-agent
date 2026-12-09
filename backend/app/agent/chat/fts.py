# 历史检索索引：SQLite FTS5 + jieba 预分词。
# 存的是切好词、空格拼接的文本，所以是独立 FTS5 表，不是 external content 模式。
# 每条聊天记录一行 doc_type='message'；每个会话一行 doc_type='session'（标题 + 当前热摘要）。

import logging

from sqlalchemy import text

from app.database import get_engine

logger = logging.getLogger(__name__)

TABLE = "agent_chat_fts"

# FTS5 建表语句与 SQLAlchemy 无关，直接用 sqlite3 通过引擎执行
_CREATE_SQL = f"""
CREATE VIRTUAL TABLE IF NOT EXISTS {TABLE} USING fts5(
    user_id UNINDEXED,
    doc_type UNINDEXED,
    session_id UNINDEXED,
    message_id UNINDEXED,
    title,
    user_message,
    output,
    summary,
    tokenize = 'unicode61'
)
"""

_available: bool | None = None
_available_url: str | None = None


def _segment(raw: str) -> str:
    """jieba 搜索引擎模式切词，空格拼接；空串直接返回空串。"""
    text_value = (raw or "").strip()
    if not text_value:
        return ""
    import jieba

    return " ".join(jieba.cut_for_search(text_value))


def query_terms(keywords: list[str]) -> list[str]:
    """关键词逐个切词，返回去重后的词元列表（用于拼 MATCH）。"""
    terms: list[str] = []
    seen: set[str] = set()
    for word in keywords:
        for token in _segment(word).split():
            if token and token not in seen:
                seen.add(token)
                terms.append(token)
    return terms


def available() -> bool:
    """表是否已建好且 FTS5 可用；首次调用时检测并建表。

    检测结果按数据库 URL 缓存：测试切换数据库后会自动重新检测。
    """
    global _available, _available_url
    from app.database import database_url

    url = database_url()
    if _available is not None and _available_url == url:
        return _available
    try:
        with get_engine().begin() as conn:
            conn.execute(text(_CREATE_SQL))
        _available = True
    except Exception:
        logger.exception("FTS5 不可用，历史检索降级为 LIKE 模式")
        _available = False
    _available_url = url
    return _available


def reset_for_tests() -> None:
    """测试切换数据库后重置检测缓存。"""
    global _available, _available_url
    _available = None
    _available_url = None


def ensure_table() -> None:
    """init_db 之后调用；失败只记日志，不影响聊天链路。"""
    available()


def index_message(
    user_id: str,
    session_id: str,
    message_id: int,
    user_message: str,
    output: str | None,
    *,
    replace: bool = False,
) -> None:
    """写入一条消息行；replace=True 时先删同 ID 旧行（回答补写后重索引用）。"""
    if not available():
        return
    try:
        with get_engine().begin() as conn:
            if replace:
                conn.execute(
                    text(f"DELETE FROM {TABLE} WHERE message_id = :mid"),
                    {"mid": message_id},
                )
            conn.execute(
                text(
                    f"INSERT INTO {TABLE} "
                    "(user_id, doc_type, session_id, message_id, title, user_message, output, summary) "
                    "VALUES (:uid, 'message', :sid, :mid, '', :um, :out, '')"
                ),
                {
                    "uid": user_id,
                    "sid": session_id,
                    "mid": message_id,
                    "um": _segment(user_message),
                    "out": _segment(output or ""),
                },
            )
    except Exception:
        logger.exception("FTS 写入消息失败 session=%s", session_id)


def index_session(
    user_id: str,
    session_id: str,
    title: str,
    summary: str = "",
) -> None:
    """新建/改标题/写新热摘要时刷新该会话那一行，不重刷历史 message 行。"""
    if not available():
        return
    try:
        with get_engine().begin() as conn:
            conn.execute(
                text(
                    f"DELETE FROM {TABLE} WHERE doc_type = 'session' AND session_id = :sid"
                ),
                {"sid": session_id},
            )
            conn.execute(
                text(
                    f"INSERT INTO {TABLE} "
                    "(user_id, doc_type, session_id, message_id, title, user_message, output, summary) "
                    "VALUES (:uid, 'session', :sid, 0, :title, '', '', :summary)"
                ),
                {
                    "uid": user_id,
                    "sid": session_id,
                    "title": _segment(title),
                    "summary": _segment(summary),
                },
            )
    except Exception:
        logger.exception("FTS 写入会话失败 session=%s", session_id)


def delete_session(session_id: str) -> None:
    """删除会话时清掉它的全部行。"""
    if not available():
        return
    try:
        with get_engine().begin() as conn:
            conn.execute(text(f"DELETE FROM {TABLE} WHERE session_id = :sid"), {"sid": session_id})
    except Exception:
        logger.exception("FTS 删除会话失败 session=%s", session_id)


def delete_records_from(session_id: str, from_record_id: int) -> None:
    """原地替换时清掉被删记录的消息行；会话行（标题 + 热摘要）不动。"""
    if not available():
        return
    try:
        with get_engine().begin() as conn:
            conn.execute(
                text(
                    f"DELETE FROM {TABLE} "
                    "WHERE doc_type = 'message' AND session_id = :sid AND message_id >= :mid"
                ),
                {"sid": session_id, "mid": from_record_id},
            )
    except Exception:
        logger.exception("FTS 删除消息行失败 session=%s", session_id)


def rebuild(limit: int | None = None) -> int:
    """从事实表全量重建索引；返回写入的行数。"""
    if not available():
        return 0

    from app.agent.chat.models import AgentChatRecord, AgentSession

    with get_engine().begin() as conn:
        conn.execute(text(f"DELETE FROM {TABLE}"))

    from app.database import get_session

    written = 0
    with get_session() as db:
        query = db.query(AgentSession)
        if limit:
            query = query.limit(limit)
        sessions = query.all()

        for session in sessions:
            index_session(session.user_id, session.session_id, session.title)
            records = (
                db.query(AgentChatRecord)
                .filter(AgentChatRecord.session_id == session.session_id)
                .order_by(AgentChatRecord.id)
                .all()
            )
            for row in records:
                index_message(row.user_id, row.session_id, row.id, row.user_message, row.output)
            written += 1 + len(records)
    return written


def search(
    user_id: str,
    terms: list[str],
    *,
    session_id: str | None = None,
    exclude_session: str | None = None,
    limit: int = 50,
) -> list[dict]:
    """按词元 OR 召回，返回按 bm25 排好的原始行（含负数 bm25 分数）。"""
    if not terms or not available():
        return []

    match = " OR ".join(f'"{term}"' for term in terms)
    where = ["user_id = :uid"]
    params = {"uid": user_id, "match": match, "limit": limit}
    if session_id:
        where.append("session_id = :sid")
        params["sid"] = session_id
    if exclude_session:
        where.append("session_id != :xsid")
        params["xsid"] = exclude_session

    sql = (
        f"SELECT doc_type, session_id, message_id, title, user_message, output, summary, "
        f"bm25({TABLE}) AS score FROM {TABLE} "
        f"WHERE {TABLE} MATCH :match AND " + " AND ".join(where) + " "
        f"ORDER BY bm25({TABLE}) LIMIT :limit"
    )

    try:
        with get_engine().begin() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
        return [dict(row) for row in rows]
    except Exception:
        logger.exception("FTS 检索失败 user=%s", user_id)
        return []


def search_titles(user_id: str, terms: list[str], exclude_session: str, limit: int = 20) -> list[dict]:
    """只查会话行的标题/摘要（scope=other 时补会话级命中）。"""
    if not terms or not available():
        return []
    match = " OR ".join(f'"{term}"' for term in terms)
    try:
        with get_engine().begin() as conn:
            rows = conn.execute(
                text(
                    f"SELECT session_id, title, summary, bm25({TABLE}) AS score "
                    f"FROM {TABLE} WHERE {TABLE} MATCH :match "
                    f"AND user_id = :uid AND doc_type = 'session' AND session_id != :xsid "
                    f"ORDER BY bm25({TABLE}) LIMIT :limit"
                ),
                {"match": match, "uid": user_id, "xsid": exclude_session, "limit": limit},
            ).mappings().all()
        return [dict(row) for row in rows]
    except Exception:
        logger.exception("FTS 标题检索失败 user=%s", user_id)
        return []
