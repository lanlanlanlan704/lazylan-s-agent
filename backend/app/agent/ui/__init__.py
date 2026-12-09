# 界面动作：让 Agent 带用户去界面上的位置，或在页面里做操作。
#
# 设计见 docs/办公Agent组/界面动作开发文档.md。
# 分工：catalog 是"给模型看的一半"（标题、位置文字、可见角色），
# 前端的 destinations.js 是"怎么到达的一半"（路由、打开器、聚焦元素），两边靠 id 对齐。
# 工具只产出 ui_action 描述，由前端通用执行器去执行；后端不碰 DOM。

from app.agent.ui import catalog, context, prompt, tools  # noqa: F401  导入即注册界面工具

# chat_stream / streaming 直接用的入口
from app.agent.ui.context import UiContext, parse_context, set_context
from app.agent.ui.prompt import with_ui_tools
from app.agent.ui.tools import PAGE_ACTIONS, UI_TOOL_NAMES, mount_tool_names

__all__ = [
    "UiContext",
    "parse_context",
    "set_context",
    "with_ui_tools",
    "UI_TOOL_NAMES",
    "PAGE_ACTIONS",
    "mount_tool_names",
    "catalog",
    "context",
    "prompt",
    "tools",
]
