# 流式回答的事件生成器：从路由里抽出来，便于单独测试取消逻辑。
# 负责：登记活跃轮次 → start → thinking / token / 工具事件 → 正常结束过滤依据并落库 → 注销。

import logging

from app.agent import config
from app.agent.chat import active_turns, service
from app.agent.chat import usage as usage_service
from app.agent.chat.citations import CitationTagStripper, resolve_turn_sources
from app.agent.chat.grounding import verify_grounding
from app.agent.chat.routes.deps import sse
from app.agent.documents import loop as tool_loop, registry

logger = logging.getLogger(__name__)


def _record_tool_event(tools_state: list[dict], kind: str, data: dict) -> None:
    """跟踪本轮工具调用状态，用于持久化到历史消息的思考过程面板。"""
    if kind == "tool_call":
        tools_state.append(
            {
                "id": data.get("id", ""),
                "name": data.get("name", ""),
                "ok": None,
                "summary": "正在执行…",
            }
        )
        return
    if kind == "tool_result":
        call_id = data.get("id", "")
        target = next(
            (item for item in reversed(tools_state) if call_id and item.get("id") == call_id),
            None,
        )
        if target is None:
            tools_state.append(
                {
                    "id": call_id,
                    "name": data.get("name", ""),
                    "ok": data.get("ok"),
                    "summary": data.get("summary") or ("完成" if data.get("ok") else ""),
                }
            )
        else:
            target["ok"] = data.get("ok")
            target["summary"] = data.get("summary") or ("完成" if data.get("ok") else "失败")


async def stream_turn(
    turn: dict,
    user: dict,
    *,
    tool_names: list[str] | None = None,
    use_schedule_tools: bool = False,
    use_knowledge_tools: bool = False,
    use_search_tools: bool = False,
    use_memory_tool: bool = False,
    use_admission_tools: bool = False,
    use_weather_tools: bool = False,
    ui_context=None,
    ui_tool_names: list[str] | None = None,
):
    """一轮对话的 SSE 事件。

    用户停止或客户端断开时，生成器在下一个检查点退出：
    不保存已生成的部分回答，只注销活跃轮次。
    """
    record_id = turn["record_id"]
    active_turns.register(record_id, user["user_id"])
    pieces: list[str] = []
    thinking_pieces: list[str] = []
    tools_state: list[dict] = []
    cancelled = False
    stripper = CitationTagStripper()

    try:
        # 前端拿到 turn_id 后才能调停止接口
        yield sse("start", {"id": record_id, "session_id": turn["session_id"]})

        if tool_names:
            specs = registry.openai_tools(tool_names)
            messages = turn["messages"]
            if use_schedule_tools:
                messages = service.with_schedule_tools(messages)
            if use_knowledge_tools:
                from app.agent.knowledge import with_knowledge_tools

                messages = with_knowledge_tools(messages)
            if use_search_tools:
                from app.agent.search import with_search_tools

                messages = with_search_tools(messages)
            if use_memory_tool:
                messages = service.with_memory_tool(messages)
            if use_admission_tools:
                # 延迟导入，避免无关请求加载录取模块
                from app.agent.admission.tools import with_admission_tools

                messages = with_admission_tools(messages)
            if use_weather_tools:
                from app.agent.mcp.tools import with_weather_tools

                messages = with_weather_tools(messages)
            if ui_context is not None and ui_tool_names:
                # 界面动作提示：规则 + 本角色可去的位置 + 当前页可用的页内操作
                from app.agent.ui.prompt import with_ui_tools

                messages = with_ui_tools(
                    messages,
                    ui_context,
                    user.get("role", ""),
                    ui_tool_names,
                )

            # 工具循环里每次发送前复核预算：剪早先的超大工具输出，
            # 压缩全量只在准备阶段做过，循环内不重复压缩（避免中途改写历史）
            def before_round(current: list[dict]) -> list[dict]:
                from app.agent.chat import context_budget

                if not context_budget.is_over_budget(current):
                    return current
                pruned = context_budget.prune_tool_outputs(current)
                return pruned

            is_factual = (
                use_knowledge_tools
                or use_schedule_tools
                or use_admission_tools
                or use_weather_tools
            )
            tool_loop.set_turn_temperature(
                config.llm_fact_temperature() if is_factual else config.llm_temperature()
            )
            async for event in tool_loop.run_turn(
                messages,
                specs,
                cancel=lambda: active_turns.is_cancelled(record_id),
                before_round=before_round,
            ):
                if active_turns.is_cancelled(record_id):
                    cancelled = True
                    break
                kind = event["event"]
                if kind == "thinking":
                    text = (event.get("data") or {}).get("text") or ""
                    if text:
                        thinking_pieces.append(text)
                        yield sse("thinking", {"text": text})
                elif kind == "token":
                    raw_piece = (event.get("data") or {}).get("text") or ""
                    clean = stripper.feed(raw_piece) if use_knowledge_tools else raw_piece
                    if clean:
                        pieces.append(clean)
                        yield sse("token", {"text": clean})
                elif kind in ("tool_call", "tool_result"):
                    _record_tool_event(tools_state, kind, event["data"])
                    yield sse(kind, event["data"])
                elif kind in ("ui_action", "error"):
                    yield sse(kind, event["data"])
        else:
            async for piece in service.stream_answer(turn):
                if active_turns.is_cancelled(record_id):
                    cancelled = True
                    break
                pieces.append(piece)
                yield sse("token", {"text": piece})

        # 只有正常跑完才写库；用户停止或断开时不保存半截回答
        if not cancelled:
            if tool_names and use_knowledge_tools:
                tail = stripper.flush()
                if tail:
                    pieces.append(tail)
                    yield sse("token", {"text": tail})

            answer = "".join(pieces)
            if stripper.cited_refs is not None:
                answer = answer.rstrip()

            if use_knowledge_tools:
                resolved_sources = resolve_turn_sources(
                    registry.turn_sources(), stripper.cited_refs, answer
                )
            else:
                resolved_sources = turn.get("sources") or []

            retrieval_used = any(
                item.get("name") in {"search_knowledge", "search_web"}
                for item in tools_state
            ) or (
                not use_knowledge_tools
                and bool(turn.get("docs") or turn.get("web_results"))
            )
            evidence_texts: list[str] = list(registry.turn_evidence().values())
            for doc in turn.get("docs") or []:
                evidence_texts.append(f"{doc.get('title', '')}\n{doc.get('content', '')}")
            for item in turn.get("web_results") or []:
                evidence_texts.append(f"{item.get('title', '')}\n{item.get('summary', '')}")
            context_texts = [
                m.get("content") or ""
                for m in (turn.get("messages") or [])
                if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
            ]

            grounding_result = verify_grounding(
                answer,
                evidence_texts,
                context_texts=context_texts,
                active=retrieval_used and config.grounding_check_enabled(),
            )
            if (
                grounding_result.get("status") == "warn"
                and grounding_result.get("warning")
                and config.grounding_append_warning()
            ):
                suffix = f"\n\n{grounding_result['warning']}"
                answer = f"{answer}{suffix}"
                yield sse("token", {"text": suffix})

            thinking_text = "".join(thinking_pieces)
            turn["sources"] = resolved_sources
            turn["thinking"] = thinking_text
            turn["tools"] = tools_state
            turn["grounding"] = grounding_result

            service.save_answer(turn, answer)
            yield sse(
                "done",
                {
                    "id": turn["record_id"],
                    "session_id": turn["session_id"],
                    "sources": resolved_sources,
                    "thinking": thinking_text,
                    "tools": tools_state,
                    "grounding": grounding_result,
                    "attachments": turn.get("attachments") or [],
                },
            )
    except Exception:
        logger.exception("agent stream failed session=%s", turn["session_id"])
        yield sse("error", {"message": "AI 服务暂时不可用"})
    finally:
        tool_loop.set_turn_temperature(None)
        active_turns.unregister(record_id)
        # 本轮结束，回答已落库；用量随之变化，清掉缓存让下次请求重算
        usage_service.invalidate(turn["session_id"])
