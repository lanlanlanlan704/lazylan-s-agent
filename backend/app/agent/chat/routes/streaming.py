# 流式回答的事件生成器：从路由里抽出来，便于单独测试取消逻辑。
# 负责：登记活跃轮次 → start → token / 工具事件 → 正常结束落库 → 注销。

import logging

from app.agent.chat import active_turns, service
from app.agent.chat import usage as usage_service
from app.agent.chat.routes.deps import sse
from app.agent.documents import loop as tool_loop, registry

logger = logging.getLogger(__name__)


async def stream_turn(
    turn: dict,
    user: dict,
    *,
    tool_names: list[str] | None = None,
    use_schedule_tools: bool = False,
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
    cancelled = False

    try:
        # 前端拿到 turn_id 后才能调停止接口
        yield sse("start", {"id": record_id, "session_id": turn["session_id"]})

        if tool_names:
            specs = registry.openai_tools(tool_names)
            messages = turn["messages"]
            if use_schedule_tools:
                messages = service.with_schedule_tools(messages)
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
                if kind == "token":
                    pieces.append(event["data"]["text"])
                    yield sse(kind, event["data"])
                elif kind in ("tool_call", "tool_result", "ui_action", "error"):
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
            service.save_answer(turn, "".join(pieces))
            yield sse(
                "done",
                {
                    "id": turn["record_id"],
                    "session_id": turn["session_id"],
                    "sources": turn["sources"],
                    "attachments": turn["attachments"],
                },
            )
    except Exception:
        logger.exception("agent stream failed session=%s", turn["session_id"])
        yield sse("error", {"message": "AI 服务暂时不可用"})
    finally:
        active_turns.unregister(record_id)
        # 本轮结束，回答已落库；用量随之变化，清掉缓存让下次请求重算
        usage_service.invalidate(turn["session_id"])
