# 历史与跨会话检索工具：list_sessions / search_history / read_session_summary / read_history。
# 身份（user_id、当前 session_id）由服务端上下文注入，模型只能提供业务参数。

import logging
import math
import time

from app.agent.chat import checkpoints, fts, store
from app.agent.config import (
    list_sessions_default_limit,
    list_sessions_max_limit,
    retrieval_default_limit,
    retrieval_max_limit,
    retrieval_max_per_session,
    retrieval_time_halflife_days,
)
from app.agent.documents.registry import ToolError, current_session, current_user, tool

logger = logging.getLogger(__name__)

HISTORY_TOOL_NAMES = ["list_sessions", "search_history", "read_session_summary", "read_history"]

SNIPPET_CHARS = 200


def _require_user() -> str:
    user_id = current_user()
    if not user_id:
        raise ToolError("缺少当前用户上下文")
    return user_id


def _require_current_session() -> str:
    session_id = current_session()
    if not session_id:
        raise ToolError("缺少当前会话上下文")
    return session_id


def _owns_session(user_id: str, session_id: str) -> bool:
    return store.get_session_owner(session_id) == user_id


def _snippet(text_value: str, terms: list[str]) -> str:
    """命中词前后各 SNIPPET_CHARS 字的片段；找不到词时取开头。"""
    if not text_value:
        return ""
    lowered = text_value
    pos = -1
    for term in terms:
        index = lowered.find(term)
        if index >= 0:
            pos = index
            break
    if pos < 0:
        return text_value[: SNIPPET_CHARS * 2]
    start = max(0, pos - SNIPPET_CHARS)
    end = min(len(text_value), pos + SNIPPET_CHARS)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text_value) else ""
    return f"{prefix}{text_value[start:end]}{suffix}"


def _time_decay(created_at: float) -> float:
    """按半衰期衰减，新记录权重略高。"""
    days = max(0.0, (time.time() - created_at) / 86400)
    halflife = retrieval_time_halflife_days()
    return math.exp(-math.log(2) * days / halflife)


def _expand(keywords: list[str]) -> list[str]:
    """关键词清洗：去空、去重、限制数量。"""
    cleaned: list[str] = []
    for word in keywords or []:
        text = str(word).strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned[:4]


@tool
def list_sessions(limit: int = 20, days_ago: int | None = None) -> dict:
    """列出当前用户的历史会话目录，用于“只记得时间或大概主题”的模糊回忆。

    当用户说“上周那个汇报”“之前聊排课的会话”，说不出精确关键词时先调用本工具
    翻目录。只返回当前登录用户名下的会话，排除当前会话。days_ago 可限定只看最近
    多少天内活跃的会话；limit 默认 20，最多 30。
    返回每条的 session_id、标题、最后活跃时间、轮数与内容预览；
    需要整体脉络时再用 read_session_summary，需要原文时用 read_history。
    """
    user_id = _require_user()
    current = current_session()
    max_limit = list_sessions_max_limit()
    actual = max(1, min(int(limit or list_sessions_default_limit()), max_limit))
    if days_ago is not None:
        try:
            days_ago = max(0, int(days_ago))
        except (TypeError, ValueError):
            days_ago = None

    rows = store.list_user_sessions(user_id, actual + 1, days_ago)
    out: list[dict] = []
    for row in rows:
        if current and row["session_id"] == current:
            continue
        checkpoint = checkpoints.latest(row["session_id"])
        if checkpoint:
            preview = _goal_preview(checkpoint["summary"])
        else:
            preview = (store.first_user_message(row["session_id"]) or "")[:100]
        out.append(
            {
                "session_id": row["session_id"],
                "title": row["title"],
                "updated_at": row["updated_at"],
                "turn_count": row["turn_count"],
                "preview": preview,
            }
        )
        if len(out) >= actual:
            break
    return {"sessions": out}


def _goal_preview(summary: str) -> str:
    """从热摘要里取“核心目标”节前 100 字。"""
    marker = "## 核心目标"
    index = summary.find(marker)
    if index < 0:
        return summary[:100]
    body = summary[index + len(marker):]
    # 截到下一个 ## 之前
    end = body.find("\n## ")
    if end >= 0:
        body = body[:end]
    body = body.lstrip("（( \n-")
    return body.strip()[:100]


@tool
def search_history(
    keywords: list[str],
    scope: str = "current",
    days_ago: int | None = None,
    limit: int = 5,
) -> dict:
    """在当前会话或当前用户的历史会话中按关键词检索，返回按相关度排序的命中。

    参数是关键词列表而不是整句：按不同角度拆 1～4 个简短核心词，例如用户问
    “实验室地址”，传 ["实验室", "房间", "地址"]，多个词按“任一命中”召回，
    避免整句搜空。scope="current" 只查当前会话；scope="other" 查当前用户
    其他所有会话（不含当前会话）。days_ago 可限定时间范围。
    返回总条数受 limit 限制（默认 5，最多 10），同一会话最多 2 条。
    需要全文时用 read_history 并带上返回的 session_id；想先看整体脉络用
    read_session_summary。只检索当前登录用户自己的内容。
    """
    user_id = _require_user()
    current = current_session()
    if scope not in ("current", "other"):
        raise ToolError("scope 只能是 current 或 other")
    if scope == "current" and not current:
        raise ToolError("当前没有会话，无法检索本会话历史")

    words = _expand(keywords)
    if not words:
        raise ToolError("keywords 不能为空，请给出 1～4 个简短核心词")

    max_limit = retrieval_max_limit()
    actual = max(1, min(int(limit or retrieval_default_limit()), max_limit))

    from app.agent.chat import fts as fts_module

    terms = fts_module.query_terms(words)
    if not terms:
        return {"hits": []}

    rows = fts_module.search(
        user_id,
        terms,
        session_id=current if scope == "current" else None,
        exclude_session=current if scope == "other" else None,
        limit=max(actual * 6, 20),
    )

    # 会话级命中（标题/摘要）在 scope=other 时也算相关
    session_hits: dict[str, dict] = {}
    if scope == "other" and current:
        for row in fts_module.search_titles(user_id, terms, current):
            session_hits[row["session_id"]] = row

    cutoff = None
    if days_ago is not None:
        try:
            cutoff = time.time() - max(0, int(days_ago)) * 86400
        except (TypeError, ValueError):
            cutoff = None

    hits: list[dict] = []
    per_session: dict[str, int] = {}
    max_per_session = retrieval_max_per_session() if scope == "other" else actual
    for row in rows:
        if row["doc_type"] != "message":
            continue
        record = store.record_by_id(row["session_id"], row["message_id"])
        if record is None:
            continue
        if cutoff is not None and record["created_at"] < cutoff:
            continue
        if per_session.get(row["session_id"], 0) >= max_per_session:
            continue

        text_value = f"{record['user_message']}\n{record['output'] or ''}"
        coverage = sum(1 for word in words if word in text_value) / max(1, len(words))
        # bm25 返回负数、越负越相关：先取反再乘时间衰减
        score = (-row["score"] + 1e-9) * (1 + coverage) * _time_decay(record["created_at"])
        title = store.session_title(row["session_id"]) or ""
        hits.append(
            {
                "session_id": row["session_id"],
                "session_title": title,
                "message_id": row["message_id"],
                "turn": None,
                "snippet": _snippet(text_value, words),
                "created_at": record["created_at"],
                "score": score,
            }
        )
        per_session[row["session_id"]] = per_session.get(row["session_id"], 0) + 1

    # 标题命中但没有消息命中的会话，补充一条以该会话最新摘要开头为片段的记录
    for session_id, row in session_hits.items():
        if per_session.get(session_id):
            continue
        if len(hits) >= actual:
            break
        latest = checkpoints.latest(session_id)
        snippet = (latest["summary"][: SNIPPET_CHARS] if latest else row.get("title") or "")
        hits.append(
            {
                "session_id": session_id,
                "session_title": row.get("title") or "",
                "message_id": 0,
                "turn": None,
                "snippet": snippet,
                "created_at": 0,
                "score": 0.1,
            }
        )
        per_session[session_id] = 1

    hits.sort(key=lambda item: item["score"], reverse=True)
    return {"hits": hits[:actual]}


@tool
def read_session_summary(session_id: str) -> dict:
    """读取某个历史会话的整体脉络，在精读原文之前先判断是否相关。

    当 list_sessions 或 search_history(scope="other") 锁定了某个旧会话、
    想先了解它整体聊了什么而不想一次性拉大量原文时使用。有压缩检查点时返回
    最新热摘要正文与最近 3 轮的问题列表；没有检查点时返回前几轮的问题与回答
    预览。只允许读取当前登录用户自己的会话。
    """
    user_id = _require_user()
    if not _owns_session(user_id, session_id):
        raise ToolError("会话不存在")

    title = store.session_title(session_id) or ""
    checkpoint = checkpoints.latest(session_id)
    if checkpoint:
        rows = store.session_records_tail(session_id, 3)
        summary = checkpoint["summary"]
    else:
        rows = store.session_records_head(session_id, 3)
        summary = None

    turns = [
        {
            "message_id": row["id"],
            "turn": None,
            "user_message": row["user_message"],
            "output_preview": (row["output"] or "")[:SNIPPET_CHARS * 2],
        }
        for row in rows
    ]
    return {
        "session_id": session_id,
        "title": title,
        "summary": summary,
        "recent_turns": turns,
    }


@tool
def read_history(
    message_id: int,
    session_id: str | None = None,
    offset: int = 0,
    limit: int = 2000,
) -> dict:
    """读取当前用户某段对话中的一条原始记录，按字符范围分段。

    当热摘要锚点、search_history 的片段或 read_session_summary 的预览提示
    需要核对细节（完整报错、完整参数、原稿全文）时调用。message_id 取自这些
    工具的返回；session_id 不传默认当前会话，读其他会话时必须显式传入。
    offset/limit 为字符范围，单次不要超过 4000 字符。只能读取当前登录用户名下
    的会话，其他用户返回错误且不暴露记录存在性。
    """
    user_id = _require_user()
    target = session_id or _require_current_session()
    if not _owns_session(user_id, target):
        raise ToolError("会话不存在")

    record = store.record_by_id(target, int(message_id))
    if record is None:
        raise ToolError("记录不存在")

    text_value = f"{record['user_message']}\n{record['output'] or ''}"
    start = max(0, int(offset or 0))
    size = max(1, min(int(limit or 2000), 4000))
    chunk = text_value[start: start + size]
    return {
        "session_id": target,
        "message_id": record["id"],
        "turn": None,
        "user_message": record["user_message"],
        "output": record["output"],
        "text": chunk,
        "truncated": start + size < len(text_value),
    }
