# 流式对话：POST /chat/stream（路由登记见 chat/router.py）

import logging

from fastapi import Depends
from fastapi.responses import StreamingResponse

from app.agent import config, llm
from app.agent import search as web_search
from app.agent.admission import service as admission_service
from app.agent.admission.tools import ADMISSION_TOOL_NAMES
from app.agent.chat import checkpoints, service, store
from app.agent.chat import usage as usage_service
from app.agent.chat.routes.deps import SSE_HEADERS, current_user
from app.agent.chat.routes.schemas import ChatRequest
from app.agent.chat.routes.streaming import stream_turn
from app.agent.chat.tools import HISTORY_TOOL_NAMES  # noqa: F401  导入即注册检索工具
from app.agent.documents import registry
from app.agent.knowledge import KNOWLEDGE_TOOL_NAMES  # noqa: F401  导入即注册知识库工具
from app.agent.mcp.tools import ensure_weather_tools
from app.agent.mcp.weather import is_weather_question
from app.agent.memory.tools import MEMORY_TOOL_NAMES  # noqa: F401  导入即注册主动记忆工具
from app.agent.schedule import service as schedule_service
from app.agent.schedule.tools import SCHEDULE_TOOL_NAMES  # noqa: F401  导入即注册排课工具
from app.agent.search import SEARCH_TOOL_NAMES  # noqa: F401  导入即注册联网搜索工具
from app.agent.ui import UI_TOOL_NAMES  # noqa: F401  导入即注册界面工具
from app.agent.ui import mount_tool_names as mount_ui_tools
from app.agent.ui import parse_context as parse_ui_context
from app.agent.ui import set_context as set_ui_context
from app.agent.ui.prompt import with_widget_tools
from app.agent.ui.widget_tools import RENDER_WIDGET_TOOL  # noqa: F401  导入即注册 render_widget
from app.agent.vision import service as vision_service

logger = logging.getLogger(__name__)


async def chat_stream(req: ChatRequest, user: dict = Depends(current_user)):
    """流式对话：token / tool_call / tool_result / done / error 事件。"""
    raw_question = req.question.strip()
    image_file_ids = req.image_file_ids or []
    # 允许只发图片：没有文字时只给模型一句默认提问，界面上仍显示为空
    if not raw_question and not image_file_ids:
        raise service.ChatError(1001, "参数错误")
    question = raw_question or "请看这张图片"

    # 先判断本轮用哪些工具，再准备上下文：用到本地工具的问答不联网搜索，
    # 免得回答来自本地数据、下面却附了一串不相干的搜索结果引用。
    # 排课问题暴露排课工具；明确说"记住"且已配置模型时暴露主动记忆工具；
    # 录取分数只对游客开放（校外考生），校内账号不挂这个工具
    use_schedule_tools = config.schedule_enabled() and (
        service.is_schedule_question(question)
        # 「选数据结构」「我想上操作系统」这类说法不带关键词，靠课程名补漏
        or schedule_service.mentions_course_action(question)
    )
    use_admission_tools = (
        user.get("role") == "visitor" and admission_service.is_admission_question(question)
    )
    # 用户级记忆开启时，每个纯文本问题都向模型提供 remember，让模型自行判断是否值得保存。
    # 图片仍走独立视觉模型链路；当前通用工具循环不复用 VISION_* 配置。
    use_memory_tool = (
        not image_file_ids
        and llm.is_llm_configured()
        and config.memory_user_enabled()
    )
    # 纯文本问答在"有东西可查"时才挂检索工具：本会话被压缩过，或用户还有其它会话。
    # 新会话第一轮没档案可翻，挂上去只会把普通问答拖进工具循环、多一轮延迟。
    # 天气问题挂载 MCP 工具（外部进程，开关默认关闭；不可用时自动跳过）
    use_weather_tools = not image_file_ids and is_weather_question(question)
    # 界面动作：前端报告了当前页面才挂。open_ui 总是挂（"带我去某处"可能出现在任何问题里），
    # 页内操作只挂"后端有定义 ∩ 前端已登记 ∩ 属于当前页面"的那部分。
    # 图片问答走视觉模型、不进工具循环，所以不带界面能力。
    ui_context = None
    ui_tool_names: list[str] = []
    if not image_file_ids and llm.is_llm_configured() and config.ui_actions_enabled():
        feedback = [item.model_dump() for item in (req.ui_feedback or [])]
        ui_context = parse_ui_context(req.ui_context, feedback)
        if ui_context is not None:
            set_ui_context(ui_context)
            ui_tool_names = mount_ui_tools(ui_context.page, ui_context.actions)

    # 知识库与联网工具模式：模型已配置、非图片且非专用工具路由时，
    # 交由模型通过 search_knowledge / search_web 按需触发，不再在 prepare_turn 盲搜。
    use_knowledge_tools = (
        not image_file_ids
        and llm.is_llm_configured()
        and config.knowledge_tool_enabled()
        and not (use_schedule_tools or use_admission_tools or use_weather_tools)
    )
    use_search_tools = use_knowledge_tools and web_search.is_enabled()

    tool_names: list[str] = []
    if use_schedule_tools:
        tool_names.extend(SCHEDULE_TOOL_NAMES)
    if use_knowledge_tools:
        tool_names.extend(KNOWLEDGE_TOOL_NAMES)
    if use_search_tools:
        tool_names.extend(SEARCH_TOOL_NAMES)
    if use_memory_tool:
        tool_names.extend(MEMORY_TOOL_NAMES)
    if use_admission_tools:
        tool_names.extend(ADMISSION_TOOL_NAMES)
    if use_weather_tools:
        weather_names = ensure_weather_tools()
        if weather_names:
            tool_names.extend(weather_names)
        else:
            use_weather_tools = False
    if ui_tool_names:
        tool_names.extend(ui_tool_names)

    # Generative UI：只在本来就进工具循环的轮次里附带 render_widget。
    # 不要为了它单独把普通闲聊拖进工具循环（多一轮模型调用、回答变慢）。
    use_widget_tools = (
        bool(tool_names) and not image_file_ids and config.ui_widgets_enabled()
    )
    if use_widget_tools:
        tool_names.append(RENDER_WIDGET_TOOL)

    # 图片先校验归属并转成 data URL；未配置视觉模型时在这里就返回 4001
    images = vision_service.load_for_turn(user, image_file_ids)

    # 非工具模式 / 离线降级时仍做前置检索；专用工具轮与工具检索模式跳过前置搜索，
    # 避免排课、天气或闲聊附带无关"依据"。
    allow_pre_knowledge = (
        not use_knowledge_tools
        and not (use_schedule_tools or use_admission_tools or use_weather_tools)
        and not image_file_ids
    )

    # 会话不存在会抛 SessionNotFound，由全局处理器翻成 1004
    turn = await service.prepare_turn(
        user,
        question,
        req.session_id,
        allow_search=allow_pre_knowledge,
        allow_knowledge=allow_pre_knowledge,
        images=images,
        user_message=raw_question,
        title=raw_question or ("图片对话" if image_file_ids else "新对话"),
        # 界面状态只拼进本轮请求的 user 消息，落库的 user_message 仍是原文
        ui_context=ui_context,
        # 原地替换：删掉这一轮及之后的旧轮次，本轮作为新的末轮（重新发送 / 重新编辑后发送）
        replace_record_id=req.replace_record_id,
        # 本轮会挂的工具定义同样占 prompt，预算判定要算进去
        tools=registry.openai_tools(tool_names) if tool_names else None,
    )
    # 本轮组装完成，用量已变化：清掉该会话的用量缓存
    usage_service.invalidate(turn["session_id"])

    # 检索工具按"有没有可查的东西"决定是否挂载：本会话已压缩过，
    # 或用户还有其它会话（可以翻跨会话档案）。
    if (
        not image_file_ids
        and llm.is_llm_configured()
        and (
            checkpoints.latest(turn["session_id"]) is not None
            or store.count_user_sessions(user["user_id"]) > 1
        )
    ):
        tool_names.extend(HISTORY_TOOL_NAMES)
    use_tools = bool(tool_names)

    if use_tools:
        registry.set_current_user(user["user_id"])
        # 学生的用户名就是学号，排课/选课工具据此认人
        registry.set_current_username(user.get("username", ""))
        registry.set_current_role(user.get("role", ""))
        registry.set_session(turn["session_id"])
        registry.reset_turn_sources()

    logger.info(
        "agent stream session=%s user=%s tools=%s",
        turn["session_id"],
        user["username"],
        use_tools,
    )

    return StreamingResponse(
        stream_turn(
            turn,
            user,
            tool_names=tool_names if use_tools else None,
            use_schedule_tools=use_schedule_tools,
            use_knowledge_tools=use_knowledge_tools,
            use_search_tools=use_search_tools,
            use_memory_tool=use_memory_tool,
            use_admission_tools=use_admission_tools,
            use_weather_tools=use_weather_tools,
            ui_context=ui_context,
            ui_tool_names=ui_tool_names,
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
