# HITL 审批能力层：挂起、查询、批准/拒绝与代目标工具执行。
# 不依赖 FastAPI；抛 HitleError 由路由层统一翻译成响应壳。

import logging
from contextvars import ContextVar

from app.agent import config, security
from app.agent.hitl import store
from app.agent.hitl.models import (
    STATUS_APPROVED,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_REJECTED,
)

logger = logging.getLogger(__name__)

# 挂起结果：工具层拦截后放进返回值，由工具循环翻译成 SSE confirm_required
PENDING_MARK = "pending"

# 需要人工审批的写工具 → 风险等级；不在表里的工具一律不挂起
RISK_LEVELS = {
    "schedule_enroll": "low",
    "schedule_enroll_many": "medium",
    "schedule_drop": "low",
    "schedule_auto_plan": "high",
    "schedule_add_entry": "medium",
    "schedule_import_students": "medium",
    "schedule_import_choices": "medium",
}

# 审批卡片上"将对什么做什么"的一句话摘要模板
_SUMMARY_TEMPLATES = {
    "schedule_enroll": "选课：{course_id}",
    "schedule_enroll_many": "批量选课：{course_ids}",
    "schedule_drop": "退课：{course_id}",
    "schedule_auto_plan": "自动排课{scope}",
    "schedule_add_entry": "新增排课：{course_id} 周{weekday} 第{start_period}-{end_period}节 {room}",
    "schedule_import_students": "导入学生档案",
    "schedule_import_choices": "导入选课意愿",
}

# 发起时的身份：审批通过后要按原用户恢复执行
_pending_identity: ContextVar[dict | None] = ContextVar("hitl_pending_identity", default=None)

# 本轮真实用户（来自 HTTP 流的 turn["user"]）。工具链里的 registry 身份可能被
# 模型工具或测试改写成 `uid-<username>` 别名，挂起入库时以这里为准，
# 保证待审批记录归属登录用户本人。
_turn_identity: ContextVar[dict | None] = ContextVar("hitl_turn_identity", default=None)
# 本轮真实会话与记录 ID：工具里可能改过 registry 的会话上下文，审批卡片必须
# 挂回真正这条对话记录，刷新历史消息才能恢复。
_turn_session: ContextVar[str | None] = ContextVar("hitl_turn_session", default=None)
_turn_record: ContextVar[int | None] = ContextVar("hitl_turn_record", default=None)

# 本轮新挂起的审批卡片：工具层登记，流式层逐次 drain 后发 confirm_required。
_suspended_events: ContextVar[list | None] = ContextVar("hitl_suspended_events", default=None)


class HitlError(Exception):
    """审批流业务异常，code 与契约错误码一致。"""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def is_enabled() -> bool:
    """HITL 总开关；关闭时写工具直接执行，行为与接入前一致。"""
    return config.hitl_enabled()


def is_guarded(tool_name: str) -> bool:
    """该工具是否在审批拦截范围内。"""
    return tool_name in RISK_LEVELS


def bind_pending_identity(record: dict | None) -> None:
    """执行审批前写入发起人身份；工具内部读取它以恢复 user_id / role 等上下文。"""
    _pending_identity.set(dict(record) if record else None)


def clear_pending_identity() -> None:
    _pending_identity.set(None)


def pending_identity() -> dict | None:
    """当前正在代谁执行审批（None 表示普通工具调用）。"""
    return _pending_identity.get()


def begin_turn(user: dict | None, session_id: str = "", record_id: int | None = None) -> None:
    """开始一轮对话：登记真实登录用户、会话与记录 ID，并清空挂起卡片队列。

    什么时候该用我：流式路由在调用工具循环之前调用（配合 `end_turn` 清理）。
    有了真实用户，工具链里 `registry` 身份被改写成 `uid-xxx` 时，
    审批卡片仍能落回登录用户名下、挂回正确的对话记录。
    """
    _turn_identity.set(dict(user) if user else None)
    _turn_session.set(session_id or None)
    _turn_record.set(record_id)
    _suspended_events.set([])


def end_turn() -> None:
    """结束一轮对话：还原本轮身份、会话与卡片队列，避免串到后续请求。"""
    _turn_identity.set(None)
    _turn_session.set(None)
    _turn_record.set(None)
    _suspended_events.set([])


def turn_identity() -> dict | None:
    """本轮真实登录用户；不在 HTTP 流中时为 None。"""
    return _turn_identity.get()


def _owner_identity() -> dict:
    """挂起记录的归属人：优先真实登录用户，其次工具链里的身份。"""
    from app.agent.documents import registry

    turn_user = _turn_identity.get()
    if turn_user and turn_user.get("user_id"):
        return {
            "user_id": turn_user.get("user_id", ""),
            "role": turn_user.get("role") or registry.current_role(),
            "username": turn_user.get("username") or registry.current_username(),
        }

    user_id = registry.current_user()
    username = registry.current_username() or str(user_id or "").removeprefix("uid-")
    return {"user_id": user_id, "role": registry.current_role(), "username": username}


def _identity_args() -> dict:
    """把发起人身份投影成可 JSON 序列化的 dict，执行前再还原。"""
    record = _pending_identity.get() or {}
    return {
        "user_id": record.get("user_id", ""),
        "role": record.get("user_role", ""),
        "username": record.get("username", ""),
    }


def summarize(tool_name: str, args: dict) -> str:
    """生成审批卡片摘要：说清"谁对什么做了什么"，参数缺失时退化成工具名。"""
    template = _SUMMARY_TEMPLATES.get(tool_name, tool_name)
    kwargs = {
        "course_id": args.get("course_id", ""),
        "course_ids": "、".join(args.get("course_ids") or []) or "全部未排满课程",
        "weekday": args.get("weekday", ""),
        "start_period": args.get("start_period", ""),
        "end_period": args.get("end_period", ""),
        "room": args.get("room", ""),
        "scope": "" if args.get("course_ids") else "（全部未排满课程）",
    }
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError):
        return tool_name


def should_suspend(tool_name: str) -> bool:
    """当前调用是否应挂起：开启 HITL、处于对话 Tool 链路且工具在拦截范围内。

    直接调用工具函数的单元测试、脚本与后台任务不在链路中，保持原行为。
    """
    return (
        is_enabled()
        and is_guarded(tool_name)
        and security.tool_chain_active()
        and pending_identity() is None  # 审批通过后代执行的那一次不再挂起
    )


def request_action(
    *,
    session_id: str,
    record_id: int | None,
    user: dict,
    tool_name: str,
    args: dict,
) -> dict:
    """落库一条 pending 审批记录并返回卡片数据（工具层在"已通过前置校验"后调用）。

    什么时候该用我：写操作已完成权限与参数校验、但需要用户/管理员二次确认时。
    返回的 action_id 用于后续 resolve；返回的 summary / risk_level 直接给前端卡片展示。
    """
    record = store.create(
        session_id=session_id,
        record_id=record_id,
        user=user,
        tool_name=tool_name,
        args=args,
        summary=summarize(tool_name, args),
        risk_level=RISK_LEVELS.get(tool_name, "medium"),
    )
    logger.info(
        "hitl pending action=%s tool=%s user=%s session=%s",
        record["action_id"],
        tool_name,
        user.get("user_id", ""),
        session_id,
    )
    return record


def suspend_result(record: dict) -> dict:
    """挂起时回给模型的工具结果：明确告知仍需人工确认，不得声称操作已完成。"""
    return {
        "ok": True,
        "pending": True,
        "action_id": record["action_id"],
        "tool_name": record["tool_name"],
        "args": record["args"],
        "status": record["status"],
        "risk_level": record["risk_level"],
        "summary": f"该操作需要人工确认：{record['summary']}",
        "card_summary": record["summary"],
        "notice": (
            "操作尚未执行，已生成审批卡片等待用户确认。"
            "请如实告诉用户「需要确认后才能执行」，不要声称已经完成。"
        ),
    }


def maybe_suspend(tool_name: str, args: dict) -> dict | None:
    """工具层在完成权限与参数前置校验之后调用：需要人工审批时落库并返回挂起结果。

    什么时候该用我：写工具（选课、退课、排课、导入）确认调用者有权、参数合法之后，
    直接调用我；返回非 None 就把该结果原样返回给模型，不要再执行写操作。
    返回 None 表示当前不在审批范围（开关关闭 / 非对话链路 / 审批代执行）。

    拦下之后卡片会自动登记进本轮事件队列，流式层据此补发 confirm_required，
    前端拿到 action_id 才能把卡片挂回具体调用。
    """
    if not should_suspend(tool_name):
        return None

    from app.agent.documents import registry

    record = request_action(
        session_id=_turn_session.get() or registry.current_session() or "",
        record_id=_turn_record.get() or registry.current_record_id(),
        user=_owner_identity(),
        tool_name=tool_name,
        args=args,
    )
    card = suspend_result(record)
    mark_suspended(card)
    return card


def reset_suspended_cards() -> None:
    """每轮对话开始前清空挂起卡片队列，避免上一轮的事件串到下一轮。"""
    _suspended_events.set([])


def mark_suspended(result: dict, tool_call_id: str = "") -> None:
    """把一次挂起的工具结果登记为待发送的审批卡片事件。

    什么时候该用我：工具层挂起时由 `maybe_suspend()` 自动调用；工具循环若另有
    挂起来源，也可以在执行完工具后发现 pending 时手动登记。
    """
    if not isinstance(result, dict) or not result.get("action_id"):
        return
    queue = _suspended_events.get()
    if queue is None:
        queue = []
        _suspended_events.set(queue)
    if any(item.get("action_id") == result["action_id"] for item in queue):
        return
    queue.append(
        {
            "action_id": result["action_id"],
            "tool_name": result.get("tool_name") or "",
            "args": result.get("args") or {},
            "summary": result.get("card_summary") or result.get("summary") or "",
            "risk_level": result.get("risk_level") or "medium",
            "status": result.get("status") or STATUS_PENDING,
            "tool_call_id": tool_call_id,
        }
    )


def drain_suspended_cards() -> list[dict]:
    """取出并清空本轮已登记、尚未发送的审批卡片事件。

    什么时候该用我：流式层在每次工具事件之后与循环结束时调用，
    把新挂起的卡片逐条转成 confirm_required 推给前端；取走后不会重复发送。
    """
    queue = _suspended_events.get()
    if not queue:
        return []
    _suspended_events.set([])
    return list(queue)


def take_suspended_card(result: dict | None) -> dict | None:
    """取出与本次工具结果对应的挂起卡片事件数据；没有则返回 None。

    什么时候该用我：工具循环拿到 `registry.execute()` 的返回值后，据此决定是否
    向前端推 confirm_required。卡片事件在 tool_result 之后发，前端思考面板与
    审批卡片各自更新；返回值已含 action_id / args / summary / risk_level。
    队列里没有对应项时按返回值现场拼一张，保证事件不丢。
    """
    if not isinstance(result, dict) or not result.get("action_id"):
        return None
    queue = _suspended_events.get() or []
    action_id = result["action_id"]
    for index, item in enumerate(queue):
        if item.get("action_id") == action_id:
            return queue.pop(index)
    return {
        "action_id": action_id,
        "tool_name": result.get("tool_name") or "",
        "args": result.get("args") or {},
        "summary": result.get("card_summary") or result.get("summary") or "",
        "risk_level": result.get("risk_level") or "medium",
        "status": result.get("status") or STATUS_PENDING,
        "tool_call_id": "",
    }


def get_action(action_id: str) -> dict | None:
    """按 ID 取审批记录。"""
    return store.get(action_id)


def operator_aliases(operator: dict) -> list[str]:
    """当前登录用户的本人标识集合：库主键、学号/工号、以及 `uid-<username>`。

    审批记录写入时的身份来自对话 Tool 链路（可能是 `uid-222608854005`），
    而 resolve / pending 列表拿到的是鉴权返回的 `u-003` + `username`，
    两者必须视为同一人，否则本人也会被判成越权。
    """
    return store.owner_aliases(operator.get("user_id"), operator.get("username"))


def _is_owner(record: dict, operator: dict) -> bool:
    """记录是否属于该用户：记录里的 user_id 或 username 落在本人别名集合内。"""
    aliases = set(operator_aliases(operator))
    return bool(record.get("user_id") and record["user_id"] in aliases)


def _check_operator(record: dict, operator: dict) -> None:
    """只有发起人本人或管理员能处理审批；其他人一律 1003。"""
    if operator.get("role") == "admin":
        return
    if _is_owner(record, operator):
        return
    raise HitlError(1003, "无权处理该审批：只有发起人本人或管理员可以操作")


def _restore_identity(record: dict) -> None:
    """按发起人身份恢复工具上下文（user_id / username / role）。"""
    from app.agent.documents import registry

    registry.set_current_user(record.get("user_id", ""))
    registry.set_current_username(record.get("username", ""))
    registry.set_current_role(record.get("user_role", ""))


def _execute(record: dict) -> dict:
    """在发起人身份下执行目标工具；返回可 JSON 序列化的工具结果。"""
    from app.agent.documents import registry

    entry = registry.TOOLS.get(record["tool_name"])
    if entry is None:
        return {"ok": False, "error": f"未知工具：{record['tool_name']}"}

    _restore_identity(record)
    bind_pending_identity(record)
    try:
        result = registry.execute(record["tool_name"], record.get("args") or {})
    finally:
        # 代执行结束后立刻还原，避免后续同请求内的调用沿用旧身份
        clear_pending_identity()
    if not isinstance(result, dict):
        return {"ok": True, "data": result}
    return result


def resolve(action_id: str, decision: str, operator: dict, note: str = "") -> dict:
    """处理一条待审批记录：approve 恢复发起人身份执行目标工具，reject 只标记不执行。

    什么时候该用我：前端点击「确认执行 / 拒绝」时调用。返回最终记录（含 result_json）。
    记录不存在 1004；已处理或已过期 1001（防重放）；非本人且非管理员 1003。
    """
    if decision not in {"approve", "reject"}:
        raise HitlError(1001, "decision 只能是 approve 或 reject")

    record = store.get(action_id)
    if record is None:
        raise HitlError(1004, "审批记录不存在")
    _check_operator(record, operator)

    ttl = config.hitl_ttl_seconds()
    if store.is_expired(record, ttl):
        store.mark_expired(action_id)
        raise HitlError(1001, "审批已过期，请重新发起操作")

    target_status = STATUS_APPROVED if decision == "approve" else STATUS_REJECTED
    claimed = store.claim(
        action_id,
        status=target_status,
        resolved_by=operator.get("user_id", ""),
        ttl_seconds=ttl,
    )
    if claimed is None:
        raise HitlError(1001, "该审批已处理过，不能重复执行")

    if decision == "reject":
        return store.finish(action_id, status=STATUS_REJECTED, note=note) or claimed

    try:
        result = _execute(claimed)
    except Exception as exc:  # 工具内部通常自己兜异常，这里防能力层意外
        logger.exception("hitl execute failed action=%s", action_id)
        result = {"ok": False, "error": str(exc) or "执行失败"}

    status = STATUS_APPROVED if result.get("ok") else STATUS_FAILED
    return store.finish(action_id, status=status, result=result, note=note) or claimed


def pending_list(
    operator: dict,
    session_id: str | None = None,
    include_all: bool = False,
) -> list[dict]:
    """列出待处理审批：普通用户只看自己的，管理员可看全部（include_all=True）。

    什么时候该用我：前端刷新或切换会话后补拉未处理的审批卡片。
    """
    role = operator.get("role")
    aliases = operator_aliases(operator)

    if not (include_all and role == "admin"):
        return store.list_pending(
            owner_ids=aliases,
            session_id=session_id,
            status=STATUS_PENDING,
        )

    # 管理员：先看自己的待办，再看别人的待办，各自新的在前
    mine = store.list_pending(
        owner_ids=aliases, session_id=session_id, status=STATUS_PENDING
    )
    if session_id:
        # 单个会话内的待办通常只有发起人，管理员直接看该会话全部
        return store.list_pending(session_id=session_id, status=STATUS_PENDING)
    others = [
        item
        for item in store.list_pending(status=STATUS_PENDING, limit=200)
        if item.get("user_id") not in aliases
    ]
    return mine + others


def cards_for_records(record_ids: list[int]) -> dict[int, list[dict]]:
    """历史消息回读：把关联到这些对话记录的审批卡片一并返回。"""
    return store.list_for_records(record_ids)


def card_of(record: dict) -> dict:
    """审批记录的卡片投影（不含执行结果正文，历史回读共用）。"""
    return {
        "action_id": record.get("action_id", ""),
        "tool_name": record.get("tool_name", ""),
        "args": record.get("args") or {},
        "summary": record.get("summary", ""),
        "risk_level": record.get("risk_level", "medium"),
        "status": record.get("status", STATUS_PENDING),
        "note": record.get("note", ""),
        "result": record.get("result_json"),
        # 执行结果同时以 result_json 暴露：路由与前端都按这个键读，保持与契约一致
        "result_json": record.get("result_json"),
        "created_at": record.get("created_at"),
        "resolved_at": record.get("resolved_at"),
    }
