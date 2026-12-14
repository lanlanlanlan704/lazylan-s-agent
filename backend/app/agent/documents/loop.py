# Agent 循环：模型决定调哪些工具，后端执行后把结果回灌，直到模型不再调用。
# 只依赖 httpx 与 agent 配置，不碰 FastAPI。

from contextvars import ContextVar
import logging
from typing import AsyncIterator

import httpx

from app.agent import config
from app.agent.config import get_llm_settings, tool_call_mode
from app.agent.documents import registry
from app.agent.documents.stream import iter_stream_events, parse_completion_full

logger = logging.getLogger(__name__)

# 不产生修改的工具；其余工具一旦成功执行，就认为本轮产出了新版本
READ_ONLY_TOOLS = {"list_documents", "read_document", "pdf_read_text"}

# 本轮对话的采样温度覆盖（事实问答使用更保守的 LLM_FACT_TEMPERATURE），由流式路由设置并清理
_turn_temperature: ContextVar[float | None] = ContextVar("loop_turn_temperature", default=None)


def set_turn_temperature(value: float | None) -> None:
    """设置本轮工具循环的采样温度覆盖；传 None 恢复默认配置。"""
    _turn_temperature.set(value)


def _effective_temperature(temperature: float | None = None) -> float:
    if temperature is not None:
        return temperature
    ctx = _turn_temperature.get()
    return config.llm_temperature() if ctx is None else ctx


def _payload(
    messages: list[dict],
    tools: list[dict],
    stream: bool,
    temperature: float | None = None,
) -> dict:
    settings = get_llm_settings()
    payload = {
        "model": settings["model"],
        "messages": messages,
        "temperature": _effective_temperature(temperature),
        "stream": stream,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    # 流式时请求厂商回传真实用量（尾包 choices=[] 只带 usage）；
    # 个别兼容接口不认这个字段，可用 LLM_STREAM_INCLUDE_USAGE=0 降级
    if stream and config.llm_stream_include_usage():
        payload["stream_options"] = {"include_usage": True}
    return payload


def _endpoint() -> tuple[str, dict, float]:
    settings = get_llm_settings()
    if not settings["base_url"] or not settings["api_key"]:
        raise RuntimeError("模型未配置")
    url = settings["base_url"].rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings['api_key']}",
        "Content-Type": "application/json",
    }
    return url, headers, settings["timeout"]


async def _stream_round(
    messages: list[dict],
    tools: list[dict],
    temperature: float | None = None,
) -> AsyncIterator[dict]:
    """一轮流式调用：边产出 token 事件，最后产出一个 __end 事件。"""
    url, headers, timeout = _endpoint()
    async with httpx.AsyncClient(timeout=timeout) as client:
        async with client.stream(
            "POST", url, headers=headers, json=_payload(messages, tools, True, temperature)
        ) as resp:
            resp.raise_for_status()
            async for event in iter_stream_events(resp.aiter_lines()):
                if event["type"] == "thinking":
                    yield {"event": "thinking", "data": {"text": event["text"]}}
                elif event["type"] == "text":
                    yield {"event": "token", "data": {"text": event["text"]}}
                else:
                    yield {
                        "event": "__end",
                        "data": {
                            "text": event["text"],
                            "thinking": event.get("thinking", ""),
                            "tool_calls": event["tool_calls"],
                            "usage": event.get("usage"),
                        },
                    }


async def _blocking_round(
    messages: list[dict],
    tools: list[dict],
    temperature: float | None = None,
) -> AsyncIterator[dict]:
    """一轮非流式调用，形状与 _stream_round 一致（降级路径）。"""
    url, headers, timeout = _endpoint()
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            url, headers=headers, json=_payload(messages, tools, False, temperature)
        )
        resp.raise_for_status()
        body = resp.json()

    text, thinking, calls, usage = parse_completion_full(body)
    if thinking:
        yield {"event": "thinking", "data": {"text": thinking}}
    if text:
        yield {"event": "token", "data": {"text": text}}
    yield {
        "event": "__end",
        "data": {"text": text, "thinking": thinking, "tool_calls": calls, "usage": usage},
    }


async def _round(
    messages: list[dict],
    tools: list[dict],
    temperature: float | None = None,
) -> AsyncIterator[dict]:
    mode = tool_call_mode() # 默认流式
    kwargs = {"temperature": temperature} if temperature is not None else {}
    if mode == "nonstream":
        async for event in _blocking_round(messages, tools, **kwargs):
            yield event
        return

    try:
        async for event in _stream_round(messages, tools, **kwargs):
            yield event
    except Exception:
        if mode != "auto":
            raise
        logger.warning("流式工具调用失败，降级为非流式", exc_info=True)
        async for event in _blocking_round(messages, tools, **kwargs):
            yield event


async def run_turn(
    messages: list[dict],
    tools: list[dict] | None = None,
    cancel=None,
    before_round=None,
    temperature: float | None = None,
) -> AsyncIterator[dict]:
    """跑完一轮对话，产出 token / tool_call / tool_result / done / error 事件。

    messages 会被就地更新（追加 assistant 与 tool 消息），调用方传入副本。
    循环只在模型不再请求工具时结束——不设步数上限。

    cancel 是可选的取消判断函数（返回 True 表示用户已停止）；
    每轮模型调用前、每个工具执行前都会检查。工具是同步函数，执行中无法打断。

    before_round 是每轮模型调用前的可选回调：收到当前 messages，返回处理后的
    messages（如裁剪超长工具输出、压缩上下文）。它抛异常时按模型调用失败处理。

    结束时额外产出一个 usage 事件：多轮调用的真实 token 用量累加，
    llm_rounds 为实际调用模型的次数；厂商没返回用量时 source=estimated，
    由上层（chat/trace.py）用本地估算补齐。
    """
    # 如果没有传来工具列表就默认使用全部tool
    used_tools = tools if tools is not None else registry.openai_tools()
    # 本轮卡片收集队列（Generative UI）：每次进循环都清空，避免串到上一轮
    from app.agent.ui import service as widget_service

    widget_service.begin_turn()
    step = 0
    usage_totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    usage_source = "estimated"
    # 第一轮真实 prompt 大小：这一轮"带着完整历史"发送，最接近本轮请求的真实规模，
    # 上下文用量与 token 校准都用它做锚点（累加值会把后续轮次的工具输出也算进去）
    first_prompt_tokens = 0

    while True:
        if cancel and cancel():
            return
        step += 1
        if before_round is not None:
            try:
                messages[:] = before_round(messages)
            except Exception:
                logger.exception("before_round failed step=%s", step)
        text = ""  # 用来记录这一轮大模型说的话
        calls: list[dict] = []  # calls用来记录这一轮大模型准备调用的全部tool清单
        try:
            round_kwargs = {"temperature": temperature} if temperature is not None else {}
            async for event in _round(messages, used_tools, **round_kwargs):
                if event["event"] == "__end":
                    text = event["data"]["text"]   # 大模型在这一轮思考中，最终说出来的“话”。如果大模型决定调用工具，它通常会先说一句话，再调用工具
                    calls = event["data"]["tool_calls"]  # 这是大模型这一轮决定要调用的工具清单
                    round_usage = event["data"].get("usage")
                    if round_usage:
                        for key in usage_totals:
                            usage_totals[key] += int(round_usage.get(key) or 0)
                        usage_source = "api"
                        if not first_prompt_tokens:
                            first_prompt_tokens = int(round_usage.get("prompt_tokens") or 0)
                else:
                    yield event
        except Exception:
            logger.exception("model call failed step=%s", step)
            yield {"event": "error", "data": {"message": "AI 服务暂时不可用"}}
            return

        # done 的情况（不需要调用工具才能被称之为done）
        if not calls:
            yield {
                "event": "usage",
                "data": {
                    **usage_totals,
                    "llm_rounds": step,
                    "source": usage_source,
                    "first_prompt_tokens": first_prompt_tokens,
                },
            }
            yield {"event": "done", "data": {"text": text, "steps": step}}
            return

        # 对于需要工具调用的，把工具再写进message
        messages.append({"role": "assistant", "content": text or None, "tool_calls": calls})
        # 通知前端要用的几个tool
        for call in calls:
            if cancel and cancel():
                return
            name = call["function"]["name"]
            yield {
                "event": "tool_call",
                "data": {"id": call["id"], "name": name, "arguments": call["function"]["arguments"]},
            }

            result = registry.execute(name, call["function"]["arguments"])

            # 界面动作：工具只产出描述（name / title / location），真正动界面在前端。
            # 先推 ui_action 让前端立刻执行（用户等回复时界面已经在动），再推 tool_result。
            # 回灌给模型的内容里剥掉 ui_action：title/location 模型已经有了，不重复占 token。
            action = result.pop("ui_action", None) if isinstance(result, dict) else None
            if isinstance(action, dict):
                yield {
                    "event": "ui_action",
                    "data": {"id": call["id"], **action},
                }

            # Generative UI：工具产出的结构化卡片同样从结果里剥出来，
            # 校验通过后推 ui_widget 事件（前端用纯 Vue+SVG 渲染），并登记为本轮卡片。
            # 不合规的卡片不推、不落库，也不影响工具本身的返回文本。
            widget = result.pop("widget", None) if isinstance(result, dict) else None
            if isinstance(widget, dict):
                from app.agent.ui import models as widget_models

                try:
                    clean_widget = widget_models.validate_widget(widget)
                except widget_models.WidgetError:
                    logger.warning("dropped invalid widget from tool=%s", name, exc_info=True)
                else:
                    # 同一轮重复产出相同内容（如重复查一次课表）只推第一张，避免刷屏
                    if widget_service.collect(clean_widget):
                        yield {
                            "event": "ui_widget",
                            "data": {**clean_widget, "tool_call_id": call["id"]},
                        }

            # 工具失败也照样回灌，让模型看到错误自己调整
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": registry_dumps(result),
                }
            )

            # 工具执行完毕，向前端发送“完工回执”（包含唯一ID匹配、成功状态和一句话总结）。
            # 前端据此关闭加载动画，并向用户展示执行结果（如“已建表”或“文件不存在”）。
            # pending：写工具被人工审批挂起、尚未执行，前端据此区分"已完成"与"待确认"，
            # 不能因为 ok=True 就以为数据已经变了。
            yield {
                "event": "tool_result",   # tool_result的情况
                "data": {
                    "id": call["id"],
                    "name": name,
                    "ok": result.get("ok", False),
                    "pending": bool(result.get("pending")),
                    "summary": result.get("summary") or result.get("error") or "",
                },
            }

            # HITL：写工具已完成前置校验但尚未执行，推审批卡片让用户确认。
            # 卡片事件放在 tool_result 之后，前端思考面板与审批卡片各自更新。
            # 队列取出后即为已发送，流式层 drain 时不会再重复补发。
            from app.agent.hitl import service as hitl

            card = hitl.take_suspended_card(result)
            if card is not None:
                card["tool_call_id"] = call["id"]
                yield {"event": "confirm_required", "data": card}


def registry_dumps(result: dict) -> str:
    """工具结果回灌给模型时的序列化（中文不转义，省 token）。"""
    import json

    return json.dumps(result, ensure_ascii=False)
