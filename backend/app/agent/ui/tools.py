# 界面工具：open_ui（带用户去清单里的位置）及可扩展的页内操作登记入口。
#
# 工具只产出 ui_action 描述：真正动界面的是前端通用执行器。
# 能提前拦掉的失败（角色不对、位置不存在等）都在这里直接返回失败，
# 让模型当轮就如实说明，而不是"嘴上说打开了、实际没打开"。

from app.agent.documents.registry import ToolError, current_role, tool
from app.agent.ui import catalog
from app.agent.ui.context import current_context

OPEN_UI = "open_ui"

# 页内操作 → 所属页面。挂载时按当前页面和前端登记过的动作取交集。
PAGE_ACTIONS: dict[str, str] = {}

UI_TOOL_NAMES = [OPEN_UI, *PAGE_ACTIONS]


def mount_tool_names(page: str, reported_actions: list[str]) -> list[str]:
    """本轮要挂的界面工具：open_ui + 当前页登记过的页内操作。

    reported_actions 是前端报告的"页面上真的注册了哪些处理函数"，
    只有后端定义 ∩ 前端登记才挂——页面没有的实现不了，挂了只会失败。
    """
    names = [OPEN_UI]
    for name, owner in PAGE_ACTIONS.items():
        if owner == page and name in reported_actions:
            names.append(name)
    return names


def _require_context():
    ctx = current_context()
    if ctx is None:
        raise ToolError("用户当前没有打开可操作的界面")
    return ctx


@tool
def open_ui(target: str) -> dict:
    """带用户去界面上的某个位置并高亮，比如去改密码、看课表、看记忆。

    用户想去某处、想看某样东西、想修改某项设置时调用；单纯提问、不需要看界面时不要调用。
    target 只能从系统提示“可去的位置”里列出的 id 中选，不要自己编。
    返回的 location 是该位置的准确描述，告诉用户位置时照它说。
    涉及密码等凭证时只负责带路，不代填、不要向用户索要密码。
    """
    _require_context()
    role = current_role()
    item = catalog.get(target, role)
    if item is None:
        raise ToolError(f"未知位置：{target}（或当前账号无权访问）")

    title = item["title"]
    return {
        "target": item["id"],
        "title": title,
        "location": item["location"],
        "summary": f"已请求打开「{title}」",
        "ui_action": {
            "type": "navigate",
            "target": item["id"],
            "title": title,
            "location": item["location"],
        },
    }
