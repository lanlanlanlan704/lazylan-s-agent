# 聊天会话与消息的存储：创建会话、写入每轮对话、读取历史。

import json
import secrets
import time

from sqlalchemy import func

from app.agent.chat.models import AgentChatRecord, AgentSession
from app.agent.vision import attachments as vision_attachments
from app.database import database_url, get_engine, get_session

TITLE_MAX_LENGTH = 20
RENAME_MAX_LENGTH = 50

#给新对话生成一个session_id
def _new_session_id() -> str:
    return f"S-{time.strftime('%Y%m%d')}-{secrets.token_hex(4).upper()}"


def create_session(user_id: str, title: str) -> str:
    """创建一个新会话，标题取第一条问题（截断）。"""
    now = time.time()
    session_id = _new_session_id()
    with get_session() as db:
        db.add(
            AgentSession(
                session_id=session_id,
                user_id=user_id,
                title=(title or "新对话")[:TITLE_MAX_LENGTH],
                created_at=now,
                updated_at=now,
            )
        )
        db.commit()
    return session_id


def get_session_owner(session_id: str) -> str | None:
    """返回会话归属用户；不存在返回 None。"""
    with get_session() as db:
        row = db.get(AgentSession, session_id)
        return row.user_id if row is not None else None

#这段代码只是先把用户输入入库，模型的输出后续再补，返回记录的id以方便后续补录
def save_record(user: dict, session_id: str, user_message: str, prompt: str) -> int:
    """先写入一轮对话（output 留空），并刷新会话的最后活跃时间。"""
    now = time.time()
    with get_session() as db:
        record = AgentChatRecord(
            session_id=session_id,
            user_id=user["user_id"],
            username=user["username"],
            user_message=user_message,
            input=prompt,
            output=None,
            created_at=now,
        )
        db.add(record)

        session = db.get(AgentSession, session_id)
        if session is not None:
            session.updated_at = now

        db.commit()
        db.refresh(record)
        return record.id

#接上面的函数，补录模型的回答与本轮思考过程/工具/依据/事实核查结果
def set_output(
    record_id: int,
    output: str,
    *,
    thinking: str | None = None,
    tools: list[dict] | None = None,
    sources: list[dict] | None = None,
    grounding: dict | None = None,
    trace: dict | None = None,
    widgets: list[dict] | None = None,
) -> None:
    """模型返回后补写回答及过程元数据（含本轮链路 trace 与 Generative UI 卡片）。"""
    with get_session() as db:
        record = db.get(AgentChatRecord, record_id)
        if record is not None:
            record.output = output
            record.thinking = thinking or None
            record.tools_json = json.dumps(tools, ensure_ascii=False) if tools else None
            record.sources_json = json.dumps(sources, ensure_ascii=False) if sources else None
            record.grounding_json = json.dumps(grounding, ensure_ascii=False) if grounding else None
            record.trace_json = json.dumps(trace, ensure_ascii=False) if trace else None
            record.widgets_json = json.dumps(widgets, ensure_ascii=False) if widgets else None
            db.commit()


def ensure_record_columns() -> None:
    """为老库补齐 thinking / tools_json / sources_json / grounding_json / trace_json / widgets_json 列（幂等，保留已有数据）。"""
    url = database_url()
    if not url.startswith("sqlite"):
        return
    with get_engine().connect() as conn:
        rows = conn.exec_driver_sql("PRAGMA table_info(agent_chat_records)").fetchall()
        columns = {row[1] for row in rows}
        if not columns:
            return
        for col in (
            "thinking",
            "tools_json",
            "sources_json",
            "grounding_json",
            "trace_json",
            "widgets_json",
        ):
            if col not in columns:
                conn.exec_driver_sql(
                    f"ALTER TABLE agent_chat_records ADD COLUMN {col} TEXT"
                )
        conn.commit()


def _parse_json_list(raw: str | None) -> list[dict]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _parse_json_dict(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None

#拼接最近几轮的对话，实现短期记忆功能
def recent_history(session_id: str, limit: int) -> list[dict]:
    """取会话最近若干个完整问答，拼成模型上下文消息。"""
    with get_session() as db:
        rows = (
            db.query(AgentChatRecord)
            .filter(
                AgentChatRecord.session_id == session_id,
                AgentChatRecord.output.is_not(None),
                AgentChatRecord.output != "",
            )
            .order_by(AgentChatRecord.id.desc())
            .limit(limit)
            .all()
        )

    messages: list[dict] = []
    for row in reversed(rows):
        messages.append({"role": "user", "content": row.user_message})
        messages.append({"role": "assistant", "content": row.output})
    return messages


def _completed_records_after(session_id: str, after_id: int) -> list[AgentChatRecord]:
    with get_session() as db:
        return (
            db.query(AgentChatRecord)
            .filter(
                AgentChatRecord.session_id == session_id,
                AgentChatRecord.id > after_id,
                AgentChatRecord.output.is_not(None),
                AgentChatRecord.output != "",
            )
            .order_by(AgentChatRecord.id)
            .all()
        )


def completed_records_after(session_id: str, after_id: int) -> list[dict]:
    """检查点之后已完成回答的记录，按时间正序。"""
    rows = _completed_records_after(session_id, after_id)
    return [
        {
            "id": row.id,
            "user_message": row.user_message,
            "output": row.output,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def session_title(session_id: str) -> str | None:
    """会话标题；不存在返回 None。"""
    with get_session() as db:
        row = db.get(AgentSession, session_id)
        return row.title if row is not None else None


def count_user_sessions(user_id: str) -> int:
    """当前用户名下的会话总数（含当前会话）。"""
    with get_session() as db:
        return db.query(AgentSession).filter(AgentSession.user_id == user_id).count()


def record_by_id(session_id: str, message_id: int) -> dict | None:
    """按会话和记录 ID 取一条原始记录。"""
    with get_session() as db:
        row = (
            db.query(AgentChatRecord)
            .filter(
                AgentChatRecord.id == message_id,
                AgentChatRecord.session_id == session_id,
            )
            .first()
        )
        if row is None:
            return None
        return {
            "id": row.id,
            "session_id": row.session_id,
            "user_id": row.user_id,
            "user_message": row.user_message,
            "output": row.output,
            "created_at": row.created_at,
        }


def session_records_tail(session_id: str, limit: int = 3) -> list[dict]:
    """会话最近若干条记录（用于 read_session_summary）。"""
    with get_session() as db:
        rows = (
            db.query(AgentChatRecord)
            .filter(AgentChatRecord.session_id == session_id)
            .order_by(AgentChatRecord.id.desc())
            .limit(limit)
            .all()
        )
    return [
        {"id": row.id, "user_message": row.user_message, "output": row.output}
        for row in reversed(rows)
    ]


def session_records_head(session_id: str, limit: int = 3) -> list[dict]:
    """会话最早若干条记录（无检查点时用于判断主题）。"""
    with get_session() as db:
        rows = (
            db.query(AgentChatRecord)
            .filter(AgentChatRecord.session_id == session_id)
            .order_by(AgentChatRecord.id)
            .limit(limit)
            .all()
        )
    return [
        {"id": row.id, "user_message": row.user_message, "output": row.output}
        for row in rows
    ]


def latest_record(session_id: str) -> dict | None:
    """会话最新一条记录（含 output 为空的进行中轮次），用于统计真实用量。"""
    with get_session() as db:
        row = (
            db.query(AgentChatRecord)
            .filter(AgentChatRecord.session_id == session_id)
            .order_by(AgentChatRecord.id.desc())
            .first()
        )
        if row is None:
            return None
        return {
            "id": row.id,
            "user_message": row.user_message,
            "input": row.input,
            "output": row.output,
            "trace": _parse_json_dict(row.trace_json),
        }


def trace_rows(
    *,
    user_id: str | None = None,
    session_id: str | None = None,
    limit: int = 100,
) -> list[dict]:
    """按时间倒序取最近若干条带 trace 的已完成记录，用于链路汇总。"""
    with get_session() as db:
        query = db.query(AgentChatRecord).filter(
            AgentChatRecord.trace_json.is_not(None),
            AgentChatRecord.output.is_not(None),
            AgentChatRecord.output != "",
        )
        if user_id:
            query = query.filter(AgentChatRecord.user_id == user_id)
        if session_id:
            query = query.filter(AgentChatRecord.session_id == session_id)
        rows = query.order_by(AgentChatRecord.id.desc()).limit(max(1, limit)).all()
    return [
        {
            "id": row.id,
            "session_id": row.session_id,
            "user_id": row.user_id,
            "created_at": row.created_at,
            "trace": _parse_json_dict(row.trace_json) or {},
        }
        for row in rows
    ]


def record_count(session_id: str) -> int:
    """会话的记录条数。"""
    with get_session() as db:
        return (
            db.query(AgentChatRecord)
            .filter(AgentChatRecord.session_id == session_id)
            .count()
        )


def list_user_sessions(user_id: str, limit: int, days_ago: int | None = None) -> list[dict]:
    """当前用户的会话目录；可按最近活跃天数过滤。"""
    with get_session() as db:
        query = db.query(AgentSession).filter(AgentSession.user_id == user_id)
        if days_ago is not None:
            cutoff = time.time() - max(0, days_ago) * 86400
            query = query.filter(AgentSession.updated_at >= cutoff)
        rows = query.order_by(AgentSession.updated_at.desc()).limit(limit).all()
        counts = {}
        if rows:
            counts = dict(
                db.query(AgentChatRecord.session_id, func.count(AgentChatRecord.id))
                .filter(AgentChatRecord.session_id.in_([row.session_id for row in rows]))
                .group_by(AgentChatRecord.session_id)
                .all()
            )
    return [
        {
            "session_id": row.session_id,
            "title": row.title,
            "updated_at": row.updated_at,
            "turn_count": counts.get(row.session_id, 0),
        }
        for row in rows
    ]


def first_user_message(session_id: str) -> str:
    """会话第一条用户提问。"""
    with get_session() as db:
        row = (
            db.query(AgentChatRecord)
            .filter(AgentChatRecord.session_id == session_id)
            .order_by(AgentChatRecord.id)
            .first()
        )
        return row.user_message if row is not None else ""


def records_to_summarize(
    session_id: str,
    summarized_until_id: int,
    keep_recent: int,
    batch_turns: int,
) -> list[dict]:
    """读取可摘要的最早一批问答，绝不占用最近原文窗口。"""
    rows = _completed_records_after(session_id, summarized_until_id)
    eligible_count = max(0, len(rows) - keep_recent)
    if eligible_count < batch_turns:
        return []

    return [
        {"id": row.id, "user_message": row.user_message, "output": row.output}
        for row in rows[:batch_turns]
    ]


def pending_history(
    session_id: str,
    summarized_until_id: int,
    keep_recent: int,
) -> list[dict]:
    """读取摘要游标与最近窗口之间、尚未凑满一批的过渡问答。"""
    rows = _completed_records_after(session_id, summarized_until_id)
    pending_rows = rows[:-keep_recent] if len(rows) > keep_recent else []

    messages: list[dict] = []
    for row in pending_rows:
        messages.append({"role": "user", "content": row.user_message})
        messages.append({"role": "assistant", "content": row.output})
    return messages


#前端显示的历史信息
def recent_records(session_id: str, limit: int, before_id: int | None = None) -> tuple[list[dict], bool]:
    """按时间升序返回会话最近若干条记录；before_id 用于加载更早的记录。"""
    with get_session() as db:
        query = db.query(AgentChatRecord).filter(AgentChatRecord.session_id == session_id)
        if before_id is not None:
            query = query.filter(AgentChatRecord.id < before_id)

        rows = query.order_by(AgentChatRecord.id.desc()).limit(limit + 1).all()
    #前面多取一条，如果这里长度>limit，很显然还有更多信息能取
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = [
        {
            "id": row.id,
            "user_message": row.user_message,
            "output": row.output,
            "thinking": row.thinking or "",
            "tools": _parse_json_list(row.tools_json),
            "sources": _parse_json_list(row.sources_json),
            "grounding": _parse_json_dict(row.grounding_json),
            "trace": _parse_json_dict(row.trace_json),
            "widgets": _parse_json_list(row.widgets_json),
            "created_at": row.created_at,
        }
        for row in reversed(rows)
    ]

    attachment_map = vision_attachments.attachments_for_records([item["id"] for item in items])
    for item in items:
        item["attachments"] = attachment_map.get(item["id"], [])
    return items, has_more


def delete_records_from(session_id: str, from_record_id: int) -> list[int]:
    """删除会话中 id ≥ from_record_id 的整段记录，返回被删的 ID 列表。

    原地替换用（重新发送 / 重新编辑后发送）：新记录的 id 一定大于保留部分，
    "末轮"语义自然成立。
    """
    with get_session() as db:
        rows = (
            db.query(AgentChatRecord.id)
            .filter(
                AgentChatRecord.session_id == session_id,
                AgentChatRecord.id >= from_record_id,
            )
            .all()
        )
        removed = [row.id for row in rows]
        if removed:
            db.query(AgentChatRecord).filter(
                AgentChatRecord.session_id == session_id,
                AgentChatRecord.id >= from_record_id,
            ).delete(synchronize_session=False)
            db.commit()
        return removed


def update_session(
    session_id: str,
    title: str | None = None,
    pinned: bool | None = None,
) -> dict | None:
    """更新会话标题和/或置顶状态。"""
    with get_session() as db:
        session = db.get(AgentSession, session_id)
        if session is None:
            return None

        if title is not None:
            session.title = title[:RENAME_MAX_LENGTH]
        if pinned is not None:
            session.pinned = bool(pinned)

        db.commit()
        db.refresh(session)  #refresh就是把数据库里此刻这条行的最新数据，抓回来覆盖内存里这个对象
        return {
            "session_id": session.session_id,
            "title": session.title,
            "pinned": bool(session.pinned),
        }


def delete_session(session_id: str) -> None:
    """删除会话及其全部消息与图片附件关联。"""
    with get_session() as db:
        #先删【这个会话下所有的聊天记录（AgentChatRecord）】，再删【会话本身这条主记录（AgentSession）】
        db.query(AgentChatRecord).filter(AgentChatRecord.session_id == session_id).delete()
        session = db.get(AgentSession, session_id)
        if session is not None:
            db.delete(session)
        db.commit()

    vision_attachments.delete_for_session(session_id)


def list_sessions(user_id: str, limit: int) -> tuple[list[dict], bool]:
    """当前用户的会话列表：置顶优先，其次按最后活跃时间倒序。"""
    with get_session() as db:
        rows = (
            db.query(AgentSession)
            .filter(AgentSession.user_id == user_id)
            .order_by(AgentSession.pinned.desc(), AgentSession.updated_at.desc())
            .limit(limit + 1)
            .all()
        )

        has_more = len(rows) > limit
        rows = rows[:limit]

        session_ids = [row.session_id for row in rows]
        counts = {}
        if session_ids:
            #查询每个会话下面共有多少对话，并存到字典中
            counts = dict(
                db.query(AgentChatRecord.session_id, func.count(AgentChatRecord.id))
                .filter(AgentChatRecord.session_id.in_(session_ids))
                .group_by(AgentChatRecord.session_id)
                .all()
            )

    items = [
        {
            "session_id": row.session_id,
            "title": row.title,
            "pinned": bool(row.pinned),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            "message_count": counts.get(row.session_id, 0),
        }
        for row in rows
    ]
    return items, has_more
