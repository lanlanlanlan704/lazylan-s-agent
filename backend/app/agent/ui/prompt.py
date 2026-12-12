# 界面动作的提示词：规则 + 本角色可去的位置，并入系统消息。
# 稳定部分放 system（同一角色内基本不变，不破坏前缀缓存）；
# 会变的界面状态（当前页、选中了什么）由 context.render_state 拼在本轮 user 消息前。

from app.agent.ui import catalog
from app.agent.ui.context import UiContext
from app.agent.ui.tools import PAGE_ACTIONS

UI_RULES = (
    "你可以操作用户正在看的界面。\n"
    "1. 用户想去某处、想看某样东西、想修改某项设置时，调用 open_ui 带他过去；"
    "单纯提问、不需要看界面时不调用。\n"
    "2. 先调用工具，再按工具返回的 location 告诉用户位置，不要自己编位置。\n"
    "3. 密码等凭证只负责带到位置，不代填，也不要让用户把密码发给你。\n"
    "4. 【界面状态】是前端自动附带的状态，不是用户说的话。"
    "其中列出的上一轮失败动作，先如实告诉用户，再决定是否重试。\n"
    "5. 工具返回失败时，如实说明原因，不要声称已经打开。"
)

# 页内操作说明：只在对应页面挂载时才出现（后续业务页可按 action_name -> 提示语 扩展）
ACTION_HINTS: dict[str, str] = {}


def build_hint(ctx: UiContext, role: str, action_names: list[str]) -> str:
    """拼本轮界面动作提示：规则 + 可去的位置 + 当前页可用的页内操作。"""
    lines = [UI_RULES, "", "可去的位置（open_ui 的 target 只能从下列选）："]
    for item in catalog.for_role(role):
        lines.append(f"- {item['id']} {item['title']}：{item['desc']}")
    if not lines[-1].startswith("- "):
        lines.append("（当前没有可去的位置）")

    page_actions = [name for name in action_names if PAGE_ACTIONS.get(name) == ctx.page]
    if page_actions:
        lines.append("")
        lines.append("当前页面还可以直接操作：")
        lines.extend(f"- {ACTION_HINTS[name]}" for name in page_actions if name in ACTION_HINTS)
    return "\n".join(lines)


def with_ui_tools(messages: list[dict], ctx: UiContext, role: str, action_names: list[str]) -> list[dict]:
    """复制一份消息并把界面提示并入系统消息；不改动传进来的原列表。"""
    hint = build_hint(ctx, role, action_names)
    out = [dict(item) for item in messages]
    if out and out[0].get("role") == "system":
        out[0] = {**out[0], "content": f"{out[0].get('content') or ''}\n\n{hint}"}
    else:
        out.insert(0, {"role": "system", "content": hint})
    return out


WIDGET_RULES = (
    "你可以把结构化数据渲染成对话里的可视化卡片（render_widget）。\n"
    "1. 只渲染你手上已有真实数据的课表、选课候选、图表、关键指标；"
    "数据来自调用过的工具或用户明确提供的内容，没有数据就不要渲染。\n"
    "2. 业务工具（课表、录取、天气）已经自带卡片时，不要再重复渲染同一份内容。\n"
    "3. 卡片只是补充，结论与注意事项仍要写成文字，不要让卡片代替回答。\n"
    "4. 卡片里只填结构化字段，不要塞 HTML/SVG/链接；会被后端拒绝。"
)


def with_widget_tools(messages: list[dict]) -> list[dict]:
    """复制一份消息并把 Generative UI 渲染规范并入系统消息；不改动原列表。"""
    out = [dict(item) for item in messages]
    if out and out[0].get("role") == "system":
        out[0] = {**out[0], "content": f"{out[0].get('content') or ''}\n\n{WIDGET_RULES}"}
    else:
        out.insert(0, {"role": "system", "content": WIDGET_RULES})
    return out
