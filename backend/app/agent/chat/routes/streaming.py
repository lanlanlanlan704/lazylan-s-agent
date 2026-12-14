# 流式回答的事件生成器：从路由里抽出来，便于单独测试取消逻辑。
# 负责：登记活跃轮次 → start → thinking / token / 工具事件 → 正常结束过滤依据并落库 → 注销。

import logging

from app.agent import config
from app.agent.chat import active_turns, context_budget, service
from app.agent.chat import usage as usage_service
from app.agent.chat.citations import CitationTagStripper, resolve_turn_sources
from app.agent.chat.grounding import verify_grounding
from app.agent.chat.routes.deps import sse
from app.agent.chat.trace import TurnTracer
from app.agent.documents import loop as tool_loop, registry
from app.agent.hitl import service as hitl_service, store as hitl_store
from app.agent.ui.prompt import with_widget_tools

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


def _clean_widget(raw: dict) -> dict | None:
    """校验一张待推送的卡片；不合规返回 None（记日志，不影响本轮回答）。

    `tool_call_id` 原样保留在返回结构里，只用于 SSE 推送（前端把卡片挂到对应
    工具卡片上）；`stream_turn` 落库时会剥掉它，历史消息里只存卡片本身。
    """
    from app.agent.ui import models as widget_models

    try:
        widget = widget_models.validate_widget(raw)
    except widget_models.WidgetError:
        logger.warning("dropped invalid ui_widget", exc_info=True)
        return None
    except Exception:
        logger.exception("ui_widget validation failed")
        return None
    tool_call_id = raw.get("tool_call_id")
    if isinstance(tool_call_id, str) and tool_call_id:
        widget["tool_call_id"] = tool_call_id
    return widget


def _estimated_tokens(
    messages: list[dict], answer: str, tools: list[dict] | None = None
) -> tuple[int, int]:
    """厂商没返回真实用量时的本地估算：(输入 token, 输出 token)，输入含工具定义。"""
    from app.agent.chat import context_budget

    try:
        prompt = context_budget.estimate_request(messages, tools)
    except Exception:
        prompt = 0
    return prompt, context_budget.estimate_text(answer)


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
    widgets: list[dict] = []
    pending_actions: list[dict] = []
    cancelled = False
    stripper = CitationTagStripper()
    tracer = TurnTracer(turn["session_id"], record_id).start()
    tracer.set_retrieval_ms(turn.get("retrieval_ms") or 0)
    # 本轮外部资料注入告警（知识库/网页/文档工具在链路中登记）
    from app.agent import security

    security.reset_turn_findings()

    # 登记本轮真实登录用户、会话与记录：工具层挂起审批时据此把卡片落回
    # 登录用户名下（u-003）并挂到这条对话记录，刷新历史才能恢复卡片。
    hitl_service.begin_turn(user, turn["session_id"], record_id)
    sent_action_ids: set[str] = set()

    def _remember_card(card: dict) -> None:
        """同一 action_id 只记一次，避免循环内与循环外重复推送。"""
        action_id = card.get("action_id")
        if action_id and action_id not in sent_action_ids:
            sent_action_ids.add(action_id)
            pending_actions.append(card)

    def _drain_cards() -> list[dict]:
        """取走本轮新挂起、尚未发送的卡片，并关联到当前对话记录。"""
        cards = hitl_service.drain_suspended_cards()
        for card in cards:
            action_id = card.get("action_id")
            if action_id:
                hitl_store.attach_to_record(action_id, record_id, turn["session_id"])
        return cards

    # 进入对话 Tool 链路：写工具据此启用 HITL 审批与注入防护的链路语义
    if tool_names:
        from app.agent.documents import registry as tool_registry

        security.set_tool_chain_active(True)
        tool_registry.set_record_id(record_id)

    try:
        # 前端拿到 turn_id 后才能调停止接口
        yield sse("start", {"id": record_id, "session_id": turn["session_id"]})

        specs: list[dict] = []
        if tool_names:
            specs = registry.openai_tools(tool_names)
            base_messages = turn["messages"]
            messages = base_messages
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
            if any(item["function"]["name"] == "render_widget" for item in specs):
                # Generative UI 渲染规范：只在本轮真的挂了 render_widget 时出现
                messages = with_widget_tools(messages)

            # 工具循环里每次发送前复核预算：剪早先的超大工具输出，
            # 压缩全量只在准备阶段做过，循环内不重复压缩（避免中途改写历史）。
            # 工具定义也进请求体，必须一起计入，否则判定永远偏松。
            def before_round(current: list[dict]) -> list[dict]:
                if not context_budget.is_over_budget(current, specs):
                    return current
                pruned = context_budget.prune_tool_outputs(current)
                return pruned

            # 登记本轮请求的原始估算：工具定义与运行时追加的工具提示不在落库快照里，
            # 单独记下来，用量面板才能把明细补齐到真实口径。
            tracer.set_prompt_estimate(
                context_budget.estimate_request(messages, specs),
                context_budget.estimate_tools(specs),
                max(
                    0,
                    context_budget.estimate_messages(messages)
                    - context_budget.estimate_messages(base_messages),
                ),
            )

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
                        tracer.mark_first_token()
                        pieces.append(clean)
                        yield sse("token", {"text": clean})
                elif kind == "tool_call":
                    tracer.tool_started(event["data"].get("id", ""), event["data"].get("name", ""))
                    _record_tool_event(tools_state, kind, event["data"])
                    yield sse(kind, event["data"])
                elif kind == "tool_result":
                    tracer.tool_finished(
                        event["data"].get("id", ""),
                        event["data"].get("name", ""),
                        bool(event["data"].get("ok")),
                    )
                    _record_tool_event(tools_state, kind, event["data"])
                    yield sse(kind, event["data"])
                elif kind == "confirm_required":
                    card = event["data"] or {}
                    action_id = card.get("action_id")
                    if action_id:
                        hitl_store.attach_to_record(
                            action_id, record_id, turn["session_id"]
                        )
                    _remember_card(card)
                    yield sse(kind, card)
                elif kind == "usage":
                    data = event.get("data") or {}
                    tracer.add_usage(
                        data,
                        source=data.get("source"),
                        rounds=int(data.get("llm_rounds") or 1),
                    )
                elif kind == "ui_widget":
                    # Generative UI：运行时再校验一次（工具可能来自 MCP 等未受控来源），
                    # 不合规的卡片静默丢弃，不打断本轮回答。
                    widget = _clean_widget(event.get("data") or {})
                    if widget is not None:
                        widgets.append(widget)
                        yield sse("ui_widget", widget)
                elif kind in ("ui_action", "error"):
                    yield sse(kind, event["data"])

                # 工具层可能在本次事件之外挂起了审批（如 tool_call 之前已完成拦截），
                # 每个事件后都 drain 一次，保证卡片紧跟工具结果推给前端。
                for card in _drain_cards():
                    _remember_card(card)
                    yield sse("confirm_required", card)

            # 循环结束再兜一次：最后一张卡片可能挂在收尾事件之后
            for card in _drain_cards():
                _remember_card(card)
                yield sse("confirm_required", card)

            # Generative UI 兜底：工具层收集到但没经 ui_widget 事件发出的卡片（如工具
            # 在事件之外被调用），这里补推一次，保证"收集到 = 前端看得到"。
            from app.agent.ui import service as widget_service

            sent_signatures = {
                widget_service.signature(item) for item in widgets
            }
            for collected in widget_service.turn_widgets():
                if widget_service.signature(collected) in sent_signatures:
                    continue
                clean = _clean_widget(collected)
                if clean is not None:
                    widgets.append(clean)
                    yield sse("ui_widget", clean)
        else:
            # 非工具路径：厂商给了真实用量就补进 trace（否则退回估算）。
            # 发送前先登记原始估算，读完再取用量，供 token 校准与用量面板配对。
            tracer.set_prompt_estimate(
                context_budget.estimate_request(turn.get("messages") or [])
            )
            async for piece in service.stream_answer(turn):
                if active_turns.is_cancelled(record_id):
                    cancelled = True
                    break
                tracer.mark_first_token()
                pieces.append(piece)
                yield sse("token", {"text": piece})
            plain_usage = turn.get("plain_usage")
            if plain_usage:
                tracer.add_usage(plain_usage, source="api")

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
            # 本轮卡片：工具循环侧收集的（含业务工具附带的）经 SSE 发出后已进 widgets；
            # 落库前剥掉前端专用的 tool_call_id，历史消息里只存卡片本身。
            turn["widgets"] = [
                {key: value for key, value in item.items() if key != "tool_call_id"}
                for item in widgets
            ]

            # 厂商没返回真实用量时退回本地估算；口径写进 usage_source，前端可区分
            if tracer.finish()["usage_source"] == "estimated":
                prompt_tokens, completion_tokens = _estimated_tokens(
                    turn.get("messages") or [], answer, specs
                )
                tracer.set_estimated_tokens(prompt_tokens, completion_tokens)
            # 本轮外部资料命中的注入告警写进 trace（无命中时字段为 false / []）
            tracer.record_injection_findings(security.take_turn_findings())
            trace = tracer.finish()
            turn["trace"] = trace

            saved = service.save_answer(turn, answer)
            yield sse(
                "done",
                {
                    "id": turn["record_id"],
                    "session_id": turn["session_id"],
                    # 落库时间（unix 秒）：前端目录据此显示 HH:mm，无需为重拉历史
                    "created_at": (saved or {}).get("created_at"),
                    "sources": resolved_sources,
                    "thinking": thinking_text,
                    "tools": tools_state,
                    "grounding": grounding_result,
                    "trace": trace,
                    "attachments": turn.get("attachments") or [],
                    # 本轮卡片（Generative UI）：与前面逐条 ui_widget 事件内容一致，
                    # 前端断线重连/兜底时可用 done.widgets 一次补齐
                    "widgets": turn.get("widgets") or [],
                    # 本轮挂起的审批卡片；刷新历史消息时由 5.3 的 pending_actions 原样返回
                    "pending_actions": pending_actions,
                },
            )
    except Exception:
        logger.exception("agent stream failed session=%s", turn["session_id"])
        yield sse("error", {"message": "AI 服务暂时不可用"})
    finally:
        tool_loop.set_turn_temperature(None)
        # 退出对话 Tool 链路：避免链路标记串到后续请求（ContextVar 在任务内共享）
        security.set_tool_chain_active(False)
        security.take_turn_findings()
        # 本轮结束：清掉真实用户/会话/卡片队列，避免串到后续请求
        hitl_service.end_turn()
        from app.agent.ui import service as widget_service

        widget_service.reset_turn_widgets()
        if tool_names:
            from app.agent.documents import registry as tool_registry

            tool_registry.set_record_id(None)
        active_turns.unregister(record_id)
        # 本轮结束，回答已落库；用量随之变化，清掉缓存让下次请求重算
        usage_service.invalidate(turn["session_id"])
