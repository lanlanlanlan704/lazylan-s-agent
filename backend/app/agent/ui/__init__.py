# 界面动作：让 Agent 带用户去界面上的位置，或在页面里做操作。
#
# 设计见 docs/办公Agent组/界面动作开发文档.md。
# 分工：catalog 是"给模型看的一半"（标题、位置文字、可见角色），
# 前端的 destinations.js 是"怎么到达的一半"（路由、打开器、聚焦元素），两边靠 id 对齐。
# 工具只产出 ui_action 描述，由前端通用执行器去执行；后端不碰 DOM。
#
# Generative UI（Batch 3A）：models 是 Widget 白名单与校验，service 是四类卡片的
# 构建与"本轮卡片收集"，widget_tools 是 render_widget 工具。
# 卡片只承载结构化数据，前端用纯 Vue+SVG 组件渲染，不透传 HTML/SVG。

from app.agent.ui import catalog, context, prompt, tools, widget_tools  # noqa: F401  导入即注册工具

# chat_stream / streaming 直接用的入口
from app.agent.ui.context import UiContext, parse_context, set_context
from app.agent.ui.models import MAX_WIDGETS_PER_TURN, WIDGET_TYPES, WidgetError
from app.agent.ui.prompt import with_ui_tools, with_widget_tools
from app.agent.ui.service import (
    begin_turn as begin_widget_turn,
    collect as collect_widget,
    reset_turn_widgets,
    turn_widgets,
)
from app.agent.ui.tools import PAGE_ACTIONS, UI_TOOL_NAMES, mount_tool_names

__all__ = [
    "UiContext",
    "parse_context",
    "set_context",
    "with_ui_tools",
    "with_widget_tools",
    "UI_TOOL_NAMES",
    "PAGE_ACTIONS",
    "mount_tool_names",
    "WIDGET_TYPES",
    "MAX_WIDGETS_PER_TURN",
    "WidgetError",
    "begin_widget_turn",
    "collect_widget",
    "reset_turn_widgets",
    "turn_widgets",
    "catalog",
    "context",
    "prompt",
    "tools",
    "widget_tools",
]
