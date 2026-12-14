# 界面状态：前端每轮上报"用户现在在看哪一页、选中了什么"。
#
# 校验一律"宽松失败"：格式不对、超长、页面不认识时整体忽略并记日志，
# 本轮按"没有界面能力"处理，聊天主链路不受影响。
# 当前请求的界面状态放进 ContextVar，工具执行时读取（写法与 documents/registry 一致）。

import logging
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime

logger = logging.getLogger(__name__)

# 有界面能力（登记了目的地/页内操作）的页面；其它路由一律视为无界面
KNOWN_PAGES = ("profile",)

MAX_ACTIONS = 10
MAX_FEEDBACK = 5
MAX_TEXT = 64


@dataclass
class UiContext:
    """一轮对话里的界面状态。"""

    page: str
    actions: list[str] = field(default_factory=list)
    state: dict = field(default_factory=dict)
    feedback: list[dict] = field(default_factory=list)
    now: str = ""


def _short(value, limit: int = MAX_TEXT) -> str:
    """截断成一行的短文本；非字符串返回空串。"""
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _parse_feedback(raw) -> list[dict]:
    """上一轮界面动作的失败回传；只保留 ok=false 的条目。"""
    if not isinstance(raw, list):
        return []
    items = []
    for item in raw[:MAX_FEEDBACK]:
        if not isinstance(item, dict) or item.get("ok") is not False:
            continue
        items.append(
            {
                "target": _short(item.get("target"), 40),
                "message": _short(item.get("message"), 100),
            }
        )
    return items


def parse_context(raw, ui_feedback=None, now: str | None = None) -> UiContext | None:
    """把请求里的 ui_context / ui_feedback 解析成 UiContext；不可用时返回 None。

    ui_feedback 是独立的请求字段（上一轮界面动作的失败回传），也可以嵌在
    ui_context 里；两者取并集。now 由调用方传入（测试可固定）。
    """
    if not isinstance(raw, dict):
        return None
    page = _short(raw.get("page"), 20)
    if page not in KNOWN_PAGES:
        return None

    actions = []
    for name in (raw.get("actions") or [])[:MAX_ACTIONS]:
        name = _short(name, 40)
        if name and name not in actions:
            actions.append(name)

    state = raw.get("state") if isinstance(raw.get("state"), dict) else {}
    # 状态按字符串键值收集，超长截断；空值不保留
    clean_state = {}
    for key, value in state.items():
        if not isinstance(key, str):
            continue
        text = _short(value, 20 if key.endswith("time") else MAX_TEXT)
        if text:
            clean_state[key[:30]] = text

    feedback = _parse_feedback(raw.get("ui_feedback") or [])
    feedback.extend(_parse_feedback(ui_feedback or []))
    return UiContext(
        page=page,
        actions=actions,
        state=clean_state,
        feedback=feedback[:MAX_FEEDBACK],
        now=now or datetime.now().strftime("%Y-%m-%d %H:%M"),
    )


_current: ContextVar[UiContext | None] = ContextVar("ui_context", default=None)


def set_context(ctx: UiContext | None) -> None:
    """请求开始前设置本轮界面状态。"""
    _current.set(ctx)


def current_context() -> UiContext | None:
    """本轮界面状态；没有界面能力时为 None。"""
    return _current.get()


def render_state(ctx: UiContext) -> str:
    """拼【界面状态】块，放在本轮 user 消息前面；不进历史、不落库。"""
    lines = [
        "【界面状态】（前端自动附带，不是用户说的话）",
        f"当前时间：{ctx.now}",
        f"当前页面：{ctx.page}",
    ]
    state = ctx.state
    if state:
        lines.append("页面状态：" + "；".join(f"{key}={value}" for key, value in state.items()))
    if ctx.feedback:
        lines.append("上一轮界面动作失败（已告诉用户的要如实说明）：")
        lines.extend(f"- {item['target']}：{item['message']}" for item in ctx.feedback)
    lines.append("【/界面状态】")
    return "\n".join(lines)
