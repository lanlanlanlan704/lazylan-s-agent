# Generative UI 渲染协议：受白名单严格约束的 Widget 结构与校验。
#
# 为什么要有这个文件：模型可以"自己拼卡片"，但绝不能把任意 HTML/SVG/脚本透传给前端。
# 这里只认四类结构化组件，每类字段、类型、条数、长度都有上限；不认识的字段、
# 危险字段（html / script / on* / href …）一律拒绝，而不是"过滤后照样渲染"。
#
# 纯数据模块：不依赖 Web 框架、不碰数据库，路由与工具层共用。
# 前端对应组件（Batch 3B）：schedule_grid / course_picker / chart / kv_card。

import json
import math
import re
import secrets

WIDGET_TYPES = ("schedule_grid", "course_picker", "chart", "kv_card")

# 一轮对话最多展示的卡片数；超出的直接丢弃，避免刷屏
MAX_WIDGETS_PER_TURN = 6

MAX_TITLE = 60
MAX_CAPTION = 160
MAX_FOOTER = 120

# 单张卡片序列化后的上限（字符数）；防止模型塞一整张表进来
MAX_WIDGET_CHARS = 12000

# 卡片里不允许出现的字段：可以承载脚本/样式/外链的都不放行
DANGEROUS_KEYS = {
    "html",
    "innerhtml",
    "outerhtml",
    "svg",
    "script",
    "style",
    "iframe",
    "object",
    "embed",
    "src",
    "href",
    "srcdoc",
    "formaction",
    "xlink:href",
    "onload",
    "onerror",
    "onclick",
    "onmouseover",
    "onfocus",
    "onchange",
    "__proto__",
    "constructor",
    "prototype",
}

_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# 任何形如 <tag> / </tag> / <!... 的内容都按 HTML 拒绝（这些卡片只显示纯文本）
_TAG_RE = re.compile(r"<\s*/?\s*[a-zA-Z!][^>]*>")

CHART_TYPES = ("bar", "line", "pie")

# course_picker 的动作意图：enroll = 待选清单（按钮「选这门」），
# drop = 已选清单（按钮「退这门」）。缺省按 enroll 处理。
COURSE_PICKER_INTENTS = ("enroll", "drop")


class WidgetError(ValueError):
    """Widget 不合规：参数被拒绝，错误信息回灌给模型让它自己修正。"""


# ---------------------------------------------------------------- 基础校验


def _clean_text(value, field: str, limit: int, *, required: bool = False) -> str:
    """校验并规范化一行为纯文本；含 HTML 标签、超长、类型不对都拒绝。"""
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise WidgetError(f"{field} 必须是字符串")
    text = _CTRL_RE.sub("", value)
    text = " ".join(text.split())
    if _TAG_RE.search(text):
        raise WidgetError(f"{field} 不能包含 HTML 标签")
    if len(text) > limit:
        raise WidgetError(f"{field} 过长（上限 {limit} 字，当前 {len(text)} 字），请精简后再渲染")
    if required and not text:
        raise WidgetError(f"{field} 不能为空")
    return text


def _as_int(value, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise WidgetError(f"{field} 必须是整数")
    if value < minimum or value > maximum:
        raise WidgetError(f"{field} 超出范围（{minimum}～{maximum}），收到 {value}")
    return value


def _as_number(value, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WidgetError(f"{field} 必须是数字")
    number = float(value)
    if not math.isfinite(number):
        raise WidgetError(f"{field} 必须是有限数字")
    if number < minimum or number > maximum:
        raise WidgetError(f"{field} 超出范围（{minimum}～{maximum}），收到 {value}")
    return round(number, 4)


def _as_bool(value, field: str) -> bool:
    if not isinstance(value, bool):
        raise WidgetError(f"{field} 必须是布尔值")
    return value


def _as_list(value, field: str, maximum: int, *, required: bool = False) -> list:
    if value is None:
        value = []
    if not isinstance(value, list):
        raise WidgetError(f"{field} 必须是数组")
    if len(value) > maximum:
        raise WidgetError(f"{field} 条数过多（上限 {maximum} 条，当前 {len(value)} 条）")
    if required and not value:
        raise WidgetError(f"{field} 不能为空")
    return value


def _as_dict(value, field: str) -> dict:
    if not isinstance(value, dict):
        raise WidgetError(f"{field} 必须是对象")
    return value


def _check_keys(obj: dict, allowed: set[str], field: str) -> None:
    """字段白名单：危险字段给出明确原因，其它未知字段同样拒绝。"""
    unknown = [key for key in obj if key not in allowed]
    for key in unknown:
        lowered = str(key).strip().lower()
        if lowered in DANGEROUS_KEYS or lowered.startswith("on"):
            raise WidgetError(f"{field} 不允许字段 {key}（可能承载脚本/样式/外链）")
        raise WidgetError(f"{field} 不认识字段 {key}，只支持：{'、'.join(sorted(allowed))}")


# ---------------------------------------------------------------- 四类组件


def _validate_schedule_grid(data: dict) -> dict:
    _check_keys(data, {"days", "total", "footer"}, "schedule_grid.data")

    days_raw = _as_list(data.get("days"), "schedule_grid.days", 7, required=True)
    days = []
    seen_days: set[int] = set()
    total_items = 0
    for day_index, raw in enumerate(days_raw):
        field = f"schedule_grid.days[{day_index}]"
        day = _as_dict(raw, field)
        _check_keys(day, {"weekday", "label", "items"}, field)
        weekday = _as_int(day.get("weekday"), f"{field}.weekday", 1, 7)
        if weekday in seen_days:
            raise WidgetError(f"{field}.weekday 重复（{weekday}），每天只保留一个分组")
        seen_days.add(weekday)

        items_raw = _as_list(day.get("items"), f"{field}.items", 20)
        items = []
        for item_index, raw_item in enumerate(items_raw):
            item_field = f"{field}.items[{item_index}]"
            item = _as_dict(raw_item, item_field)
            _check_keys(
                item,
                {"title", "subtitle", "room", "start_period", "end_period", "tag"},
                item_field,
            )
            start = _as_int(item.get("start_period"), f"{item_field}.start_period", 1, 20)
            end = _as_int(item.get("end_period"), f"{item_field}.end_period", 1, 20)
            if end < start:
                raise WidgetError(f"{item_field} 节次不合法：结束节 {end} 早于起始节 {start}")
            items.append(
                {
                    "title": _clean_text(item.get("title"), f"{item_field}.title", 40, required=True),
                    "subtitle": _clean_text(item.get("subtitle"), f"{item_field}.subtitle", 40),
                    "room": _clean_text(item.get("room"), f"{item_field}.room", 24),
                    "start_period": start,
                    "end_period": end,
                    "tag": _clean_text(item.get("tag"), f"{item_field}.tag", 12),
                }
            )
            total_items += 1

        days.append(
            {
                "weekday": weekday,
                "label": _clean_text(day.get("label"), f"{field}.label", 12) or f"周{weekday}",
                "items": items,
            }
        )
        if total_items > 120:
            raise WidgetError("schedule_grid 课程条目过多（上限 120 条）")

    cleaned = {"days": days}
    if "total" in data:
        cleaned["total"] = _as_int(data.get("total"), "schedule_grid.total", 0, 500)
    else:
        cleaned["total"] = total_items
    footer = _clean_text(data.get("footer"), "schedule_grid.footer", MAX_FOOTER)
    if footer:
        cleaned["footer"] = footer
    return cleaned


def _validate_course_picker(data: dict) -> dict:
    _check_keys(data, {"courses", "total", "hint", "footer", "intent"}, "course_picker.data")

    courses_raw = _as_list(data.get("courses"), "course_picker.courses", 20, required=True)
    courses = []
    for index, raw in enumerate(courses_raw):
        field = f"course_picker.courses[{index}]"
        course = _as_dict(raw, field)
        _check_keys(
            course,
            {
                "course_id",
                "name",
                "teacher",
                "credits",
                "slots",
                "remaining",
                "enrolled",
                "conflict",
                "full",
                "tags",
            },
            field,
        )
        slots_raw = _as_list(course.get("slots"), f"{field}.slots", 4)
        slots = [
            _clean_text(slot, f"{field}.slots[{slot_index}]", 40)
            for slot_index, slot in enumerate(slots_raw)
        ]
        tags_raw = _as_list(course.get("tags"), f"{field}.tags", 3)
        tags = [
            _clean_text(tag, f"{field}.tags[{tag_index}]", 10, required=True)
            for tag_index, tag in enumerate(tags_raw)
        ]
        item = {
            "course_id": _clean_text(course.get("course_id"), f"{field}.course_id", 24, required=True),
            "name": _clean_text(course.get("name"), f"{field}.name", 48, required=True),
            "teacher": _clean_text(course.get("teacher"), f"{field}.teacher", 24),
            "slots": [slot for slot in slots if slot],
            "tags": tags,
        }
        if "credits" in course:
            item["credits"] = _as_number(course.get("credits"), f"{field}.credits", 0, 30)
        if "remaining" in course:
            item["remaining"] = _as_int(course.get("remaining"), f"{field}.remaining", 0, 100000)
        for flag in ("enrolled", "conflict", "full"):
            if flag in course:
                item[flag] = _as_bool(course.get(flag), f"{field}.{flag}")
        courses.append(item)

    cleaned = {
        "courses": courses,
        "total": _as_int(data.get("total"), "course_picker.total", 0, 500),
    }
    intent = data.get("intent")
    if intent is not None:
        if intent not in COURSE_PICKER_INTENTS:
            raise WidgetError(
                f"course_picker.intent 只支持 {'、'.join(COURSE_PICKER_INTENTS)}，收到 {intent}"
            )
        if intent != "enroll":  # enroll 是缺省行为，不必落字段
            cleaned["intent"] = intent
    hint = _clean_text(data.get("hint"), "course_picker.hint", 160)
    if hint:
        cleaned["hint"] = hint
    footer = _clean_text(data.get("footer"), "course_picker.footer", MAX_FOOTER)
    if footer:
        cleaned["footer"] = footer
    return cleaned


def _validate_chart(data: dict) -> dict:
    _check_keys(
        data,
        {"chart_type", "labels", "series", "unit", "footer"},
        "chart.data",
    )

    chart_type = _clean_text(data.get("chart_type"), "chart.chart_type", 8) or "bar"
    if chart_type not in CHART_TYPES:
        raise WidgetError(f"chart.chart_type 只支持 {'/'.join(CHART_TYPES)}，收到 {chart_type}")

    labels_raw = _as_list(data.get("labels"), "chart.labels", 24, required=True)
    labels = [
        _clean_text(label, f"chart.labels[{index}]", 16, required=True)
        for index, label in enumerate(labels_raw)
    ]
    if not labels:
        raise WidgetError("chart.labels 不能为空")

    series_raw = _as_list(data.get("series"), "chart.series", 4, required=True)
    series = []
    for index, raw in enumerate(series_raw):
        field = f"chart.series[{index}]"
        entry = _as_dict(raw, field)
        _check_keys(entry, {"name", "values"}, field)
        values_raw = _as_list(entry.get("values"), f"{field}.values", 24, required=True)
        if len(values_raw) != len(labels):
            raise WidgetError(
                f"{field}.values 数量（{len(values_raw)}）必须与 labels（{len(labels)}）一致"
            )
        values = [
            _as_number(value, f"{field}.values[{value_index}]", -1e9, 1e9)
            for value_index, value in enumerate(values_raw)
        ]
        series.append(
            {
                "name": _clean_text(entry.get("name"), f"{field}.name", 24, required=True),
                "values": values,
            }
        )

    if chart_type == "pie" and len(series) != 1:
        raise WidgetError("chart 饼图只支持 1 组数据（series 只能有 1 项）")

    cleaned = {"chart_type": chart_type, "labels": labels, "series": series}
    unit = _clean_text(data.get("unit"), "chart.unit", 8)
    if unit:
        cleaned["unit"] = unit
    footer = _clean_text(data.get("footer"), "chart.footer", MAX_FOOTER)
    if footer:
        cleaned["footer"] = footer
    return cleaned


def _validate_kv_card(data: dict) -> dict:
    _check_keys(data, {"items", "badge", "footer"}, "kv_card.data")

    items_raw = _as_list(data.get("items"), "kv_card.items", 12, required=True)
    items = []
    for index, raw in enumerate(items_raw):
        field = f"kv_card.items[{index}]"
        item = _as_dict(raw, field)
        _check_keys(item, {"label", "value", "emphasis"}, field)
        entry = {
            "label": _clean_text(item.get("label"), f"{field}.label", 16, required=True),
            "value": _clean_text(item.get("value"), f"{field}.value", 48, required=True),
        }
        if "emphasis" in item:
            entry["emphasis"] = _as_bool(item.get("emphasis"), f"{field}.emphasis")
        items.append(entry)
    if not items:
        raise WidgetError("kv_card.items 不能为空")

    cleaned = {"items": items}
    badge = _clean_text(data.get("badge"), "kv_card.badge", 16)
    if badge:
        cleaned["badge"] = badge
    footer = _clean_text(data.get("footer"), "kv_card.footer", MAX_FOOTER)
    if footer:
        cleaned["footer"] = footer
    return cleaned


_VALIDATORS = {
    "schedule_grid": _validate_schedule_grid,
    "course_picker": _validate_course_picker,
    "chart": _validate_chart,
    "kv_card": _validate_kv_card,
}


# ---------------------------------------------------------------- 对外入口


def new_widget_id() -> str:
    """生成一张卡片的唯一 ID（W- 前缀 + 12 位十六进制）。"""
    return f"W-{secrets.token_hex(6).upper()}"


def widget_label(widget_type: str) -> str:
    """类型的中文名，用于工具回执。"""
    return {
        "schedule_grid": "课表网格",
        "course_picker": "选课候选列表",
        "chart": "图表",
        "kv_card": "信息卡片",
    }.get(widget_type, widget_type)


def build_widget(
    widget_type: str,
    title: str,
    data: dict,
    caption: str = "",
    widget_id: str | None = None,
) -> dict:
    """校验并构造一张卡片；不合规抛 WidgetError。

    返回结构即 SSE `ui_widget` 事件与 `widgets_json` 落库的同一份形状：
    {widget_id, type, title, caption?, data}。
    """
    if widget_type not in _VALIDATORS:
        raise WidgetError(
            f"不支持的 widget 类型：{widget_type}，只支持 {'、'.join(WIDGET_TYPES)}"
        )
    clean_title = _clean_text(title, "title", MAX_TITLE, required=True)
    clean_caption = _clean_text(caption, "caption", MAX_CAPTION)
    clean_data = _VALIDATORS[widget_type](_as_dict(data, "data"))

    widget = {
        "widget_id": widget_id or new_widget_id(),
        "type": widget_type,
        "title": clean_title,
        "data": clean_data,
    }
    if clean_caption:
        widget["caption"] = clean_caption
    _ensure_size(widget)
    return widget


def validate_widget(payload: dict) -> dict:
    """重新校验一张已构造的卡片（工具结果里带回来的 widget 走这里兜底）。"""
    if not isinstance(payload, dict):
        raise WidgetError("widget 必须是对象")
    widget_type = payload.get("type")
    if not isinstance(widget_type, str):
        raise WidgetError("widget.type 必须是字符串")
    widget_id = payload.get("widget_id")
    if widget_id is not None and not isinstance(widget_id, str):
        raise WidgetError("widget.widget_id 必须是字符串")
    return build_widget(
        widget_type,
        payload.get("title"),
        payload.get("data"),
        payload.get("caption") or "",
        widget_id=widget_id or None,
    )


def signature(widget: dict) -> str:
    """同一轮里判断"是不是同一张卡片"用的稳定签名（忽略 widget_id）。"""
    return json.dumps(
        {"type": widget.get("type"), "title": widget.get("title"), "data": widget.get("data")},
        ensure_ascii=False,
        sort_keys=True,
    )


def _ensure_size(widget: dict) -> None:
    size = len(json.dumps(widget, ensure_ascii=False))
    if size > MAX_WIDGET_CHARS:
        raise WidgetError(
            f"卡片内容过大（{size} 字符，上限 {MAX_WIDGET_CHARS}），请减少条目或精简文字"
        )
