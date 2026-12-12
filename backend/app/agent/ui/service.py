# Generative UI 能力层：把业务数据整理成受约束的 widget，并收集"本轮产出的卡片"。
#
# 两类入口：
#   1. 业务工具（排课 / 录取 / 天气）在返回文本之外，顺带用这里的 builder 产出对应卡片；
#   2. 模型主动调用 render_widget 时，由工具层构造卡片。
#
# 卡片一律经 models.build_widget 校验，构建失败只记日志、不产生卡片——
# 卡片是"锦上添花"，绝不能因为它把一次成功的工具调用变成失败。
#
# 收集用 ContextVar（与 hitl/service.py 的挂起卡片队列同一种写法）：
# 工具循环开始时 reset，工具执行时 collect（按内容签名去重），
# 这样同一轮里模型重复查一次课表也不会刷出两张一模一样的卡片。
# 本文件不依赖 Web 框架，能力函数可原样包成 MCP 工具。

import logging
import re
from contextvars import ContextVar

from app.agent.ui.models import MAX_WIDGETS_PER_TURN, WidgetError, build_widget, signature

logger = logging.getLogger(__name__)

_turn_widgets: ContextVar[list | None] = ContextVar("ui_turn_widgets", default=None)


# ---------------------------------------------------------------- 本轮卡片收集


def begin_turn() -> None:
    """开始一轮：清空本轮卡片收集队列（工具循环入口调用）。"""
    _turn_widgets.set([])


def collect(widget: dict) -> bool:
    """登记一张本轮要展示的卡片；已出现过相同内容或超过上限时返回 False。"""
    current = _turn_widgets.get()
    if current is None:
        current = []
        _turn_widgets.set(current)
    sig = signature(widget)
    if any(signature(item) == sig for item in current):
        return False
    if len(current) >= MAX_WIDGETS_PER_TURN:
        return False
    current.append(widget)
    return True


def turn_widgets() -> list[dict]:
    """本轮已收集的卡片（按产出顺序）。"""
    return list(_turn_widgets.get() or [])


def reset_turn_widgets() -> None:
    """结束一轮：清空收集队列，避免串到后续请求。"""
    _turn_widgets.set(None)


# ---------------------------------------------------------------- 构建辅助


def _build(widget_type: str, title: str, data: dict, caption: str = "") -> dict | None:
    """安全构建：开关关闭或任何校验失败都只记日志并返回 None。"""
    from app.agent import config

    if not config.ui_widgets_enabled():
        return None
    try:
        return build_widget(widget_type, title, data, caption)
    except WidgetError as exc:
        logger.info("widget dropped type=%s reason=%s", widget_type, exc)
        return None
    except Exception:
        logger.exception("widget build failed type=%s", widget_type)
        return None


def attach(result: dict, widget: dict | None) -> dict:
    """把卡片挂到工具结果上；没有卡片时原样返回。

    工具循环会把 `widget` 从结果里取走（模型不需要重复读整份卡片数据），
    所以这里的字段名只对工具层与循环层有意义。
    """
    if widget:
        result["widget"] = widget
    return result


def _clip(value, limit: int) -> str:
    """业务字段截断成单行纯文本；非字符串返回空串。"""
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


# ---------------------------------------------------------------- 课表网格


def timetable_widget(
    days: list[dict],
    *,
    title: str = "周课表",
    total: int | None = None,
    footer: str = "",
    caption: str = "",
) -> dict | None:
    """由按星期分组的排课记录生成 `schedule_grid` 课表网格。

    输入即 schedule/service.py 里 `query_timetable` / `my_timetable` 的 `days`
    结构（`[{weekday, weekday_name, items: [...]}]`），多余字段自动忽略。
    """
    if not isinstance(days, list) or not days:
        return None
    groups = []
    for group in days:
        if not isinstance(group, dict):
            continue
        items = []
        for entry in group.get("items") or []:
            if not isinstance(entry, dict):
                continue
            items.append(
                {
                    "title": _clip(
                        entry.get("course_name") or entry.get("name") or entry.get("title"), 40
                    ),
                    "subtitle": _clip(entry.get("teacher"), 40),
                    "room": _clip(entry.get("room"), 24),
                    "start_period": entry.get("start_period"),
                    "end_period": entry.get("end_period"),
                }
            )
        items = [item for item in items if item["title"]]
        if not items:
            continue
        groups.append(
            {
                "weekday": group.get("weekday"),
                "label": _clip(group.get("weekday_name"), 12),
                "items": items,
            }
        )
    if not groups:
        return None
    data = {"days": groups}
    if total is not None:
        data["total"] = int(total)
    if footer:
        data["footer"] = _clip(footer, 120)
    return _build("schedule_grid", title, data, caption)


# ---------------------------------------------------------------- 选课候选


def course_picker_widget(
    items: list[dict],
    *,
    title: str = "可选课程",
    intent: str = "enroll",
    hint: str = "",
    footer: str = "",
    caption: str = "",
    limit: int = 20,
) -> dict | None:
    """由课程清单生成 `course_picker` 选课推荐/候选列表（最多前 20 门，按原顺序）。

    `intent` 告诉前端这张清单是用来做什么的：`enroll`（缺省）每行按钮「选这门」，
    `drop` 每行按钮「退这门」。传错值不会抛异常，卡片按缺省意图构建。
    """
    if not isinstance(items, list) or not items:
        return None
    if intent not in ("enroll", "drop"):
        intent = "enroll"
    courses = []
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        course = {
            "course_id": _clip(item.get("course_id"), 24),
            "name": _clip(item.get("name") or item.get("course_name"), 48),
            "teacher": _clip(item.get("teacher"), 24),
            "slots": [_clip(slot, 40) for slot in (item.get("slots") or [])[:4] if _clip(slot, 40)],
        }
        if item.get("credits") is not None:
            course["credits"] = item.get("credits")
        if item.get("remaining") is not None:
            course["remaining"] = item.get("remaining")
        if "enrolled" in item:
            course["enrolled"] = bool(item.get("enrolled"))
        if "full" in item:
            course["full"] = bool(item.get("full"))
        if item.get("conflicts_with_enrolled"):
            course["conflict"] = True
        if item.get("enrolled") and intent == "enroll":
            # 待选清单里「已选」是排除信号；退课清单里每门都已选，标签是噪音
            course["tags"] = ["已选"]
        elif item.get("conflicts_with_enrolled"):
            course["tags"] = ["时间冲突"]
        elif item.get("full"):
            course["tags"] = ["已满"]
        if not course["course_id"] or not course["name"]:
            continue
        courses.append(course)
    if not courses:
        return None
    text_hint = _clip(hint, 160)
    if len(items) > limit and not text_hint:
        text_hint = f"清单共 {len(items)} 门，卡片只展示前 {limit} 门"
    data = {"courses": courses, "total": len(items)}
    if intent == "drop":
        data["intent"] = "drop"
    if text_hint:
        data["hint"] = text_hint
    if footer:
        data["footer"] = _clip(footer, 120)
    return _build("course_picker", title, data, caption)


# ---------------------------------------------------------------- 录取分数


def admission_widget(result: dict) -> dict | None:
    """录取分数汇总：多年份给折线图，单年份/分专业给键值卡片。"""
    if not isinstance(result, dict):
        return None
    items = [item for item in (result.get("items") or []) if isinstance(item, dict)]
    if not items:
        return None

    province = _clip(result.get("province"), 12) or "全部省份"
    years = sorted({item.get("year") for item in items if isinstance(item.get("year"), int)})
    scores = [item.get("min_score") for item in items if isinstance(item.get("min_score"), int)]

    # 多个年份的院校最低分：折线图更能看出趋势；分专业/单年份数据则用键值卡
    if not result.get("major") and len(years) >= 2:
        points = [
            {
                "year": year,
                "score": min(
                    item["min_score"]
                    for item in items
                    if item.get("year") == year and isinstance(item.get("min_score"), int)
                ),
            }
            for year in years
            if any(
                item.get("year") == year and isinstance(item.get("min_score"), int)
                for item in items
            )
        ]
        if len(points) >= 2:
            return _build(
                "chart",
                f"{province} 历年最低录取分",
                {
                    "chart_type": "line",
                    "labels": [str(point["year"]) for point in points],
                    "series": [{"name": "最低分", "values": [point["score"] for point in points]}],
                    "unit": "分",
                    "footer": _clip(result.get("disclaimer"), 120),
                },
            )

    kv_items = [
        {"label": "省份", "value": province},
        {"label": "年份", "value": str(result.get("year")) if result.get("year") else "历年"},
        {"label": "专业", "value": _clip(result.get("major"), 24) or "院校最低分"},
        {"label": "记录数", "value": f"{len(items)} 条"},
    ]
    if scores:
        kv_items.append({"label": "最低分", "value": f"{min(scores)} 分", "emphasis": True})
        kv_items.append({"label": "最高分", "value": f"{max(scores)} 分"})
    if result.get("updated_at"):
        kv_items.append({"label": "数据更新", "value": _clip(str(result.get("updated_at")), 16)})
    return _build(
        "kv_card",
        f"{province}录取分数",
        {"items": kv_items, "badge": "录取分数", "footer": _clip(result.get("disclaimer"), 120)},
    )


# ---------------------------------------------------------------- 天气


_WEATHER_PAIRS = (
    ("气温", re.compile(r"气温\s*(-?\d+(?:\.\d+)?)\s*°C")),
    ("湿度", re.compile(r"湿度\s*(\d+(?:\.\d+)?)\s*%")),
    ("风速", re.compile(r"风速\s*(\d+(?:\.\d+)?)\s*km/h")),
    ("今日气温", re.compile(r"今日\s*(-?\d+(?:\.\d+)?)~(-?\d+(?:\.\d+)?)\s*°C")),
    ("降水概率", re.compile(r"降水概率\s*(\d+(?:\.\d+)?)\s*%")),
)


def weather_widget(tool_name: str, text: str) -> dict | None:
    """把天气 MCP 工具返回的那句话整理成 `kv_card`（解析失败就不出卡片）。

    MCP server 只返回纯文本，这里按固定格式取字段；格式变了最多是"没有卡片"，
    不影响工具本身的返回。
    """
    raw = text if isinstance(text, str) else ""
    text = _clip(raw, 400)
    if not text or text.startswith(("定位失败", "查询天气失败")):
        return None

    place = _clip(text.split("当前")[0].split("未来")[0], 24) or "浙江科技大学"
    if tool_name == "get_forecast":
        # 天数优先取原文里的"未来 N 天"；取不到再数逐日条目。
        # 数条目要在 _clip 压平换行之前做，压平后只数括号兜底。
        found = re.search(r"未来\s*(\d+)\s*天", text)
        days = int(found.group(1)) if found else 0
        if not days:
            days = len(re.findall(r"^\s*-\s", raw, flags=re.MULTILINE)) or raw.count("（")
        if not days:
            return None
        return _build(
            "kv_card",
            f"{place} 天气预报",
            {
                "items": [
                    {"label": "地点", "value": place},
                    {"label": "预报天数", "value": f"未来 {days} 天", "emphasis": True},
                    {"label": "数据来源", "value": "Open-Meteo"},
                ],
                "badge": "天气预报",
            },
        )

    weather_text = ""
    match = re.search(r"当前([^，。]+)", text)
    if match:
        weather_text = _clip(match.group(1), 16)
    values: list[dict] = []
    if weather_text:
        values.append({"label": "天气", "value": weather_text, "emphasis": True})
    for label, pattern in _WEATHER_PAIRS:
        found = pattern.search(text)
        if not found:
            continue
        if label == "今日气温":
            value = f"{found.group(1)}~{found.group(2)}°C"
        elif label == "湿度":
            value = f"{found.group(1)}%"
        elif label == "风速":
            value = f"{found.group(1)} km/h"
        elif label == "降水概率":
            value = f"{found.group(1)}%"
        else:
            value = f"{found.group(1)}°C"
        values.append({"label": label, "value": value})
    if not values:
        return None
    return _build(
        "kv_card",
        f"{place} 当前天气",
        {"items": values, "badge": "实时天气", "footer": "数据来源 Open-Meteo"},
    )
