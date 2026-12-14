# 上下文用量：无状态回源计算，供前端用量圆圈展示。
# 内存缓存只作加速；未命中、服务重启、多进程或切换历史会话时都能算出正确值。
#
# 口径尽量贴近真实：有最近一轮厂商回传的 prompt_tokens 时，以它为锚点，
# 把本地估算的三段明细按同一比例换算到真实口径；没有真实样本时退回
# 按模型校准系数换算的估算值（前端会显示"≈"）。

import json
import logging

from app.agent.chat import checkpoints, context_budget, store, token_calibration
from app.agent.config import context_compact_threshold, context_window_tokens

logger = logging.getLogger(__name__)

# 缓存：session_id -> 上次算出的用量；只用于加速，命中与否不影响正确性
_cache: dict[str, dict] = {}


def _text_size(value) -> int:
    if isinstance(value, str):
        return context_budget.estimate_text(value)
    if value is None:
        return 0
    return context_budget.estimate_text(json.dumps(value, ensure_ascii=False))


def _snapshot_parts(raw_input: str) -> tuple[int, int]:
    """从落库的请求快照里取 (热摘要, 系统与工具) 两段。

    快照是回答之前落库的，只含提问、不含本轮回答，所以原文不从这里取。
    """
    try:
        messages = json.loads(raw_input or "[]")
    except (json.JSONDecodeError, TypeError):
        return 0, 0
    if not isinstance(messages, list):
        return 0, 0

    summary = system = 0
    for item in messages:
        content = item.get("content")
        role = item.get("role")
        if role == "system":
            system += _text_size(content)
        elif role == "user" and isinstance(content, str) and content.startswith(
            context_budget.SUMMARY_MARK
        ):
            summary += _text_size(content)
    return summary, system


def _history_tokens(session_id: str, checkpoint: dict | None) -> int:
    """检查点之后进入下一轮请求的全部问答原文。

    必须包含已经写完的回答——每轮回答都会随下一轮请求重新发送，
    只算最后一条快照会漏掉最新回答（截图里"原文 6"就是这么来的）。
    """
    after_id = checkpoint["end_message_id"] if checkpoint else 0
    rows = store.completed_records_after(session_id, after_id)
    messages: list[dict] = []
    for row in rows:
        messages.append({"role": "user", "content": row["user_message"]})
        if row.get("output"):
            messages.append({"role": "assistant", "content": row["output"]})
    return context_budget.estimate_messages(messages)


def _baseline_system_tokens(user: dict | None) -> int:
    """还没有任何记录时，这一轮仍会发送的系统部分（提示词 + 身份 + 空知识库占位）。"""
    from app.agent.chat.service import SYSTEM_PROMPT, _user_identity

    total = context_budget.estimate_text(SYSTEM_PROMPT)
    identity = _user_identity(user)
    if identity:
        total += context_budget.estimate_text(identity)
    total += context_budget.estimate_text("知识库内容：\n（知识库中没有匹配内容）")
    return total


def _pending_question_tokens(session_id: str) -> int:
    """最新一轮里还没有回答的问题，也算进原文（它马上会随本轮请求发送）。"""
    record = store.latest_record(session_id)
    if record is None or record.get("output"):
        return 0
    return context_budget.estimate_text(record.get("user_message") or "")


def _anchor(session_id: str) -> tuple[float, int, bool] | None:
    """最近一轮给出的换算比：(换算比, 工具开销估算, 是否仅估算)。

    优先用同一轮 trace 里配对的"真实 prompt / 原始估算"，这样连工具定义、
    本轮提示都一并折进比例，此时是本次会话确凿的真值锚点（estimated=False）；
    最近一轮只有估算（或没有配对样本）时退回按模型的校准系数（estimated=True），
    但工具开销仍取该轮 trace 里登记的估算，避免系统段漏算工具定义。
    返回 None 表示会话还没有任何完成轮次的 trace。
    """
    rows = store.trace_rows(session_id=session_id, limit=1)
    if not rows:
        return None
    trace_data = rows[0].get("trace") or {}
    # 工具定义 + 运行时追加的工具提示都不在落库快照里，单独补齐
    tools = int(trace_data.get("tools_estimate_tokens") or 0)
    tools += int(trace_data.get("hints_estimate_tokens") or 0)
    real = int(trace_data.get("first_prompt_tokens") or trace_data.get("prompt_tokens") or 0)
    base = int(trace_data.get("prompt_estimate_tokens") or 0)
    if (
        trace_data.get("usage_source") == "api"
        and real > 0
        and base >= token_calibration.MIN_SAMPLE_TOKENS
    ):
        return real / base, tools, False
    return token_calibration.factor(trace_data.get("model")), tools, True


def _scale(parts: dict[str, int], ratio: float) -> dict[str, int]:
    """三段按同一比例换算成真实口径；取整误差补在最大的一段上，保证总和一致。"""
    scaled = {key: int(round(value * ratio)) for key, value in parts.items()}
    raw_total = sum(parts.values())
    target = int(round(raw_total * ratio))
    diff = target - sum(scaled.values())
    if diff and scaled:
        biggest = max(scaled, key=scaled.get)
        scaled[biggest] = max(0, scaled[biggest] + diff)
    return scaled


def usage(session_id: str, user: dict | None = None) -> dict:
    """计算指定会话当前上下文的用量。

    统计口径：summary（热摘要）+ history（检查点之后、尚未被压缩的问答原文，
    含最新回答）+ system_and_tools（系统提示词、身份、用户记忆、知识库与工具定义）。
    三段严格相加等于 used_tokens。已被压缩的历史不再按原文计入，只通过热摘要体现。
    会话还没有消息时返回空对话的真实基线。
    有最近一轮真实 prompt 用量时按它换算（estimated=False），否则按模型校准
    系数估算（estimated=True，前端显示"≈"）。
    """
    cached = _cache.get(session_id)
    if cached is not None:
        return dict(cached)

    checkpoint = checkpoints.latest(session_id)
    record = store.latest_record(session_id)

    if record is not None:
        summary_tokens, system_tokens = _snapshot_parts(record["input"])
    else:
        summary_tokens = 0
        system_tokens = _baseline_system_tokens(user)

    history_tokens = _history_tokens(session_id, checkpoint)
    history_tokens += _pending_question_tokens(session_id)

    anchor = _anchor(session_id)
    if anchor is not None:
        ratio, tools_tokens, estimated = anchor
    else:
        ratio, tools_tokens = token_calibration.factor(), 0
        estimated = True
    # 工具定义不在落库快照里，单独加上后一起按比例换算
    system_tokens += tools_tokens

    parts = {
        "summary": summary_tokens,
        "history": history_tokens,
        "system_and_tools": system_tokens,
    }
    scaled = _scale(parts, ratio)
    used = sum(scaled.values())
    result = {
        "used_tokens": used,
        "threshold_tokens": context_compact_threshold(),
        "window_tokens": context_window_tokens(),
        "breakdown": scaled,
        "compressed_at": checkpoint["created_at"] if checkpoint else None,
        "estimated": estimated,
    }
    _cache[session_id] = result
    return dict(result)


def last_turn_usage(session_id: str) -> dict | None:
    """最近一轮的真实链路用量（来自落库 trace），没有则返回 None。

    什么时候该用我：前端想显示"上一轮首字多久、总耗时多少、花了多少 token"时调用。
    只读数据库，不做任何估算；同一轮尚未跑完（还没写 trace）时返回 None。
    """
    rows = store.trace_rows(session_id=session_id, limit=1)
    if not rows:
        return None
    trace = rows[0].get("trace") or {}
    return {
        "record_id": rows[0]["id"],
        "created_at": rows[0]["created_at"],
        "ttft_ms": trace.get("ttft_ms"),
        "duration_ms": trace.get("duration_ms") or 0,
        "llm_rounds": trace.get("llm_rounds") or 0,
        "retrieval_ms": trace.get("retrieval_ms") or 0,
        "prompt_tokens": trace.get("prompt_tokens") or 0,
        "completion_tokens": trace.get("completion_tokens") or 0,
        "total_tokens": trace.get("total_tokens") or 0,
        "first_prompt_tokens": trace.get("first_prompt_tokens") or 0,
        "usage_source": trace.get("usage_source") or "estimated",
    }


def session_tokens(session_id: str, limit: int = 500) -> dict:
    """整段会话累计的模型 token 消耗（按落库 trace 相加），并区分口径来源。

    什么时候该用我：需要在会话层面看"这次聊下来一共烧了多少 token"时调用。
    只统计已经完成并写了 trace 的轮次；未返回真实用量的轮次按本地估算计入。
    """
    rows = store.trace_rows(session_id=session_id, limit=limit)
    totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    measured = estimated = 0
    for row in rows:
        trace = row.get("trace") or {}
        for key in totals:
            totals[key] += int(trace.get(key) or 0)
        if trace.get("usage_source") == "api":
            measured += 1
        else:
            estimated += 1
    return {
        "session_id": session_id,
        "turns": len(rows),
        **totals,
        "measured_turns": measured,
        "estimated_turns": estimated,
    }


def invalidate(session_id: str) -> None:
    """会话有新消息、压缩或删除后清缓存。"""
    _cache.pop(session_id, None)


def reset_for_tests() -> None:
    _cache.clear()
