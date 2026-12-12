# HITL 审批记录的存储层：建表/补列、落库、原子状态转换与按会话回读。
# 不依赖 FastAPI；能力层（service.py）负责权限与执行语义。

import json
import secrets
import time

from sqlalchemy import update

from app.agent.hitl.models import (
    STATUS_APPROVED,
    STATUS_EXPIRED,
    STATUS_PENDING,
    AgentPendingAction,
)
from app.database import database_url, get_engine, get_session

# 待处理审批的默认有效期（秒）：超过后视为过期，不能再被批准执行
DEFAULT_TTL_SECONDS = 30 * 60

_schema_checked: set[str] = set()


def ensure_schema() -> None:
    """为老库补列（幂等，保留已有数据）；表本身由 Base.metadata.create_all 建。"""
    url = database_url()
    if url in _schema_checked:
        return
    _schema_checked.add(url)
    if not url.startswith("sqlite"):
        return

    with get_engine().connect() as conn:
        rows = conn.exec_driver_sql("PRAGMA table_info(agent_pending_actions)").fetchall()
        columns = {row[1] for row in rows}
        if not columns:
            return
        for name, ddl in (
            ("username", "TEXT NOT NULL DEFAULT ''"),
            ("resolved_by", "TEXT NOT NULL DEFAULT ''"),
            ("note", "TEXT NOT NULL DEFAULT ''"),
        ):
            if name not in columns:
                conn.exec_driver_sql(
                    f"ALTER TABLE agent_pending_actions ADD COLUMN {name} {ddl}"
                )
        conn.commit()


def owner_aliases(user_id: str | None, username: str | None = None) -> list[str]:
    """同一个人可能留下的几种标识，归属判断统一按这套别名算。

    - `user_id`：登录鉴权返回的库主键，如 `u-003`；
    - `username`：学号 / 工号，如 `222608854005`；
    - `uid-<username>`：对话 Tool 链路里 `registry.set_current_user` 用的形式。

    三者指向同一个本人；`create()` 写入哪个，`list_pending()` / 归属鉴权都要认。
    """
    aliases = [item for item in (user_id, username) if item]
    if username:
        aliases.append(f"uid-{username}")
    return list(dict.fromkeys(aliases))


def new_action_id() -> str:
    """审批记录 ID：A-日期-随机串，便于在日志与前端里人眼识别。"""
    return f"A-{time.strftime('%Y%m%d')}-{secrets.token_hex(4).upper()}"


def _parse_json(raw: str | None):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def _row_dict(row: AgentPendingAction) -> dict:
    return {
        "action_id": row.id,
        "session_id": row.session_id,
        "record_id": row.record_id,
        "user_id": row.user_id,
        "user_role": row.user_role,
        "username": row.username,
        "tool_name": row.tool_name,
        "args": _parse_json(row.args_json) or {},
        "summary": row.summary,
        "risk_level": row.risk_level,
        "status": row.status,
        "result_json": _parse_json(row.result_json),
        "note": row.note,
        "resolved_by": row.resolved_by,
        "created_at": row.created_at,
        "resolved_at": row.resolved_at,
    }


def create(
    *,
    session_id: str,
    record_id: int | None,
    user: dict,
    tool_name: str,
    args: dict,
    summary: str,
    risk_level: str,
) -> dict:
    """落库一条 pending 审批记录，返回可 JSON 序列化的完整字段。"""
    ensure_schema()
    now = time.time()
    with get_session() as db:
        row = AgentPendingAction(
            id=new_action_id(),
            session_id=session_id or "",
            record_id=record_id,
            user_id=user.get("user_id", ""),
            user_role=user.get("role", ""),
            username=user.get("username", ""),
            tool_name=tool_name,
            args_json=json.dumps(args or {}, ensure_ascii=False),
            summary=summary,
            risk_level=risk_level,
            status=STATUS_PENDING,
            note="",
            created_at=now,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return _row_dict(row)


def get(action_id: str) -> dict | None:
    """按 ID 取审批记录；不存在返回 None。"""
    ensure_schema()
    with get_session() as db:
        row = db.get(AgentPendingAction, action_id)
        return _row_dict(row) if row is not None else None


def attach_to_record(action_id: str, record_id: int, session_id: str = "") -> None:
    """把审批记录关联到当前对话轮次，刷新历史消息时据此恢复卡片。"""
    ensure_schema()
    with get_session() as db:
        values = {"record_id": record_id}
        if session_id:
            values["session_id"] = session_id
        db.execute(
            update(AgentPendingAction)
            .where(AgentPendingAction.id == action_id)
            .values(**values)
        )
        db.commit()


def list_for_records(record_ids: list[int]) -> dict[int, list[dict]]:
    """批量取某批对话记录关联的审批卡片，按 record_id 分组、组内按创建时间正序。"""
    ids = [int(item) for item in record_ids if item]
    if not ids:
        return {}
    ensure_schema()
    with get_session() as db:
        rows = (
            db.query(AgentPendingAction)
            .filter(AgentPendingAction.record_id.in_(ids))
            .order_by(AgentPendingAction.created_at)
            .all()
        )
    grouped: dict[int, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row.record_id, []).append(_row_dict(row))
    return grouped


def list_pending(
    *,
    user_id: str | None = None,
    owner_ids: list[str] | None = None,
    session_id: str | None = None,
    status: str = STATUS_PENDING,
    limit: int = 50,
) -> list[dict]:
    """按条件列审批记录：默认只看待处理，可按用户与会话过滤，新的在前。

    `owner_ids` 是一组等价的本人标识（见 `owner_aliases`），命中任意一个即算本人的记录。
    """
    ensure_schema()
    aliases = [item for item in (owner_ids or []) if item]
    if user_id:
        aliases.append(user_id)
    aliases = list(dict.fromkeys(aliases))
    with get_session() as db:
        query = db.query(AgentPendingAction)
        if aliases:
            query = query.filter(AgentPendingAction.user_id.in_(aliases))
        if session_id:
            query = query.filter(AgentPendingAction.session_id == session_id)
        if status:
            query = query.filter(AgentPendingAction.status == status)
        rows = query.order_by(AgentPendingAction.created_at.desc()).limit(max(1, limit)).all()
    return [_row_dict(row) for row in rows]


def claim(action_id: str, *, status: str, resolved_by: str, ttl_seconds: int) -> dict | None:
    """原子地把 pending 记录转成目标状态，返回转之前的那条记录。

    只有 status=pending 且未过期的行才会被更新；返回 None 表示记录不存在、
    已被处理（防重放）或已过期。整个判断与更新在一条 UPDATE 里完成，
    并发点击"确认执行"时只有一个请求能拿到记录。
    """
    ensure_schema()
    now = time.time()
    cutoff = now - max(1, int(ttl_seconds))
    with get_session() as db:
        row = db.get(AgentPendingAction, action_id)
        if row is None:
            return None
        snapshot = _row_dict(row)
        result = db.execute(
            update(AgentPendingAction)
            .where(
                AgentPendingAction.id == action_id,
                AgentPendingAction.status == STATUS_PENDING,
                AgentPendingAction.created_at >= cutoff,
            )
            .values(
                status=status,
                resolved_by=resolved_by,
                resolved_at=now,
            )
        )
        db.commit()
        if result.rowcount != 1:
            return None
        return snapshot


def mark_expired(action_id: str) -> None:
    """把超时未处理的记录标成 expired（仅当仍是 pending）。"""
    ensure_schema()
    with get_session() as db:
        db.execute(
            update(AgentPendingAction)
            .where(
                AgentPendingAction.id == action_id,
                AgentPendingAction.status == STATUS_PENDING,
            )
            .values(status=STATUS_EXPIRED, resolved_at=time.time())
        )
        db.commit()


def finish(action_id: str, *, status: str, result: dict | None = None, note: str | None = None) -> dict | None:
    """审批处理完成：写回最终状态、执行结果与备注。"""
    ensure_schema()
    with get_session() as db:
        row = db.get(AgentPendingAction, action_id)
        if row is None:
            return None
        row.status = status
        if result is not None:
            row.result_json = json.dumps(result, ensure_ascii=False)
        if note is not None:
            row.note = note
        if row.resolved_at is None:
            row.resolved_at = time.time()
        db.commit()
        db.refresh(row)
        return _row_dict(row)


def is_expired(record: dict, ttl_seconds: int) -> bool:
    """记录是否已超过有效期（仍处于 pending 时才算过期）。"""
    if record.get("status") != STATUS_PENDING:
        return False
    created = float(record.get("created_at") or 0)
    return time.time() - created > max(1, int(ttl_seconds))
