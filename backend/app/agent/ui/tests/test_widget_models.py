# Generative UI 协议层测试：四类组件白名单校验、危险字段/HTML 拒绝、
# 条数与长度上限、render_widget 工具口径、卡片构建失败不影响业务结果。
# 全部是纯函数测试，不碰数据库与网络。

import json

import pytest

from app.agent.ui import models, service
from app.agent.ui.models import MAX_WIDGETS_PER_TURN, WidgetError


@pytest.fixture(autouse=True)
def widgets_on(monkeypatch):
    monkeypatch.setenv("UI_WIDGETS_ENABLED", "1")
    service.reset_turn_widgets()
    yield
    service.reset_turn_widgets()


# ---------------------------------------------------------------- 合法卡片


def test_schedule_grid_valid():
    widget = models.build_widget(
        "schedule_grid",
        "周课表",
        {
            "days": [
                {
                    "weekday": 1,
                    "label": "周一",
                    "items": [
                        {
                            "title": "数据结构",
                            "subtitle": "张老师",
                            "room": "A1-205",
                            "start_period": 1,
                            "end_period": 2,
                            "tag": "必修",
                        }
                    ],
                }
            ]
        },
    )
    assert widget["type"] == "schedule_grid"
    assert widget["widget_id"].startswith("W-")
    assert widget["data"]["total"] == 1
    assert widget["data"]["days"][0]["label"] == "周一"


def test_schedule_grid_defaults_label():
    widget = models.build_widget(
        "schedule_grid",
        "周课表",
        {"days": [{"weekday": 3, "items": [{"title": "操作系统", "start_period": 3, "end_period": 4}]}]},
    )
    assert widget["data"]["days"][0]["label"] == "周3"


def test_course_picker_valid():
    widget = models.build_widget(
        "course_picker",
        "可选课程",
        {
            "courses": [
                {
                    "course_id": "C-001",
                    "name": "数据结构",
                    "teacher": "张老师",
                    "credits": 3,
                    "slots": ["周一 第1-2节 A1-205"],
                    "remaining": 20,
                    "enrolled": False,
                    "conflict": False,
                    "full": False,
                    "tags": ["推荐"],
                }
            ],
            "total": 1,
            "hint": "共 1 门",
        },
    )
    assert widget["data"]["courses"][0]["name"] == "数据结构"
    assert widget["data"]["hint"] == "共 1 门"


def test_chart_valid_bar_line_pie():
    bar = models.build_widget(
        "chart",
        "分数趋势",
        {"chart_type": "bar", "labels": ["2023", "2024"], "series": [{"name": "最低分", "values": [560, 561]}]},
    )
    assert bar["data"]["chart_type"] == "bar"

    line = models.build_widget(
        "chart",
        "分数趋势",
        {"labels": ["2023", "2024"], "series": [{"name": "最低分", "values": [560.5, 561]}]},
    )
    # 缺省 chart_type 落到 bar；数值保留 4 位小数
    assert line["data"]["chart_type"] == "bar"
    assert line["data"]["series"][0]["values"] == [560.5, 561.0]

    pie = models.build_widget(
        "chart",
        "占比",
        {"chart_type": "pie", "labels": ["已选", "未选"], "series": [{"name": "占比", "values": [3, 7]}]},
    )
    assert pie["data"]["chart_type"] == "pie"


def test_kv_card_valid():
    widget = models.build_widget(
        "kv_card",
        "当前天气",
        {
            "items": [
                {"label": "天气", "value": "晴", "emphasis": True},
                {"label": "气温", "value": "20°C"},
            ],
            "badge": "实时天气",
            "footer": "数据来源 Open-Meteo",
        },
    )
    assert widget["data"]["items"][0]["emphasis"] is True
    assert widget["data"]["badge"] == "实时天气"


def test_caption_optional_and_preserved():
    with_caption = models.build_widget("kv_card", "卡片", {"items": [{"label": "a", "value": "b"}]}, "一句话说明")
    assert with_caption["caption"] == "一句话说明"
    without = models.build_widget("kv_card", "卡片", {"items": [{"label": "a", "value": "b"}]})
    assert "caption" not in without


# ---------------------------------------------------------------- 拒绝：类型/字段/危险内容


def test_unknown_widget_type_rejected():
    with pytest.raises(WidgetError, match="不支持的 widget 类型"):
        models.build_widget("table", "表格", {"rows": []})


def test_dangerous_keys_rejected():
    for key in ("html", "script", "style", "href", "onclick", "__proto__", "constructor"):
        with pytest.raises(WidgetError):
            models.build_widget("kv_card", "卡片", {"items": [{"label": "a", "value": "b", key: "x"}]})


def test_html_in_text_rejected():
    with pytest.raises(WidgetError, match="HTML"):
        models.build_widget("kv_card", "<script>alert(1)</script>", {"items": [{"label": "a", "value": "b"}]})
    with pytest.raises(WidgetError, match="HTML"):
        models.build_widget(
            "kv_card",
            "卡片",
            {"items": [{"label": "a", "value": "<img src=x onerror=alert(1)>"}]},
        )
    with pytest.raises(WidgetError, match="HTML"):
        models.build_widget("schedule_grid", "课表", {"days": [{"weekday": 1, "label": "<b>周一</b>", "items": []}]})


def test_unknown_field_rejected():
    with pytest.raises(WidgetError, match="不认识字段"):
        models.build_widget("kv_card", "卡片", {"items": [{"label": "a", "value": "b"}], "extra": 1})


def test_title_required_and_lengths():
    with pytest.raises(WidgetError):
        models.build_widget("kv_card", "   ", {"items": [{"label": "a", "value": "b"}]})
    with pytest.raises(WidgetError, match="过长"):
        models.build_widget("kv_card", "标" * (models.MAX_TITLE + 1), {"items": [{"label": "a", "value": "b"}]})
    with pytest.raises(WidgetError, match="不能包含 HTML"):
        models.build_widget("kv_card", "卡片", {"items": [{"label": "a", "value": "<b>x</b>"}]})


def test_type_errors_rejected():
    with pytest.raises(WidgetError):
        models.build_widget("kv_card", "卡片", {"items": "not-a-list"})
    with pytest.raises(WidgetError):
        models.build_widget("kv_card", "卡片", {"items": [{"label": 1, "value": "b"}]})
    with pytest.raises(WidgetError):
        models.build_widget("chart", "图", {"labels": [1], "series": [{"name": "n", "values": [1]}]})


def test_number_guards_reject_bool_and_inf():
    with pytest.raises(WidgetError):
        models.build_widget(
            "chart", "图", {"labels": ["a"], "series": [{"name": "n", "values": [True]}]}
        )
    with pytest.raises(WidgetError):
        models.build_widget(
            "chart", "图", {"labels": ["a"], "series": [{"name": "n", "values": [float("inf")]}]}
        )
    with pytest.raises(WidgetError):
        models.build_widget("kv_card", "卡片", {"items": [{"label": "a", "value": "b", "emphasis": 1}]})


# ---------------------------------------------------------------- 拒绝：数量与取值上限


def test_schedule_grid_limits():
    with pytest.raises(WidgetError, match="条数过多"):
        models.build_widget(
            "schedule_grid",
            "课表",
            {"days": [{"weekday": i % 7 + 1, "items": []} for i in range(8)]},
        )
    with pytest.raises(WidgetError, match="重复"):
        models.build_widget(
            "schedule_grid",
            "课表",
            {"days": [{"weekday": 1, "items": []}, {"weekday": 1, "items": []}]},
        )
    with pytest.raises(WidgetError, match="节次不合法"):
        models.build_widget(
            "schedule_grid",
            "课表",
            {"days": [{"weekday": 1, "items": [{"title": "课", "start_period": 4, "end_period": 2}]}]},
        )
    with pytest.raises(WidgetError, match="超出范围"):
        models.build_widget(
            "schedule_grid",
            "课表",
            {"days": [{"weekday": 8, "items": []}]},
        )


def test_chart_limits():
    with pytest.raises(WidgetError, match="数量"):
        models.build_widget(
            "chart",
            "图",
            {"labels": ["a", "b"], "series": [{"name": "n", "values": [1]}]},
        )
    with pytest.raises(WidgetError, match="饼图"):
        models.build_widget(
            "chart",
            "图",
            {
                "chart_type": "pie",
                "labels": ["a"],
                "series": [{"name": "n", "values": [1]}, {"name": "m", "values": [2]}],
            },
        )
    with pytest.raises(WidgetError):
        models.build_widget(
            "chart",
            "图",
            {"chart_type": "radar", "labels": ["a"], "series": [{"name": "n", "values": [1]}]},
        )
    with pytest.raises(WidgetError, match="条数过多"):
        models.build_widget(
            "chart",
            "图",
            {"labels": [str(i) for i in range(25)], "series": [{"name": "n", "values": [0] * 25}]},
        )


def test_widget_size_limit(monkeypatch):
    monkeypatch.setattr(models, "MAX_WIDGET_CHARS", 200)
    with pytest.raises(WidgetError, match="卡片内容过大"):
        models.build_widget(
            "kv_card",
            "卡片",
            {"items": [{"label": f"k{i}", "value": "值" * 20} for i in range(8)]},
        )


def test_validate_widget_rejects_tampered_payload():
    widget = models.build_widget("kv_card", "卡片", {"items": [{"label": "a", "value": "b"}]})
    clean = models.validate_widget(widget)
    assert clean["widget_id"] == widget["widget_id"]

    tampered = dict(widget, data={"items": [{"label": "a", "value": "<script>x</script>"}]})
    with pytest.raises(WidgetError):
        models.validate_widget(tampered)

    with pytest.raises(WidgetError):
        models.validate_widget("not-a-dict")
    with pytest.raises(WidgetError):
        models.validate_widget({"type": 1, "title": "x", "data": {}})
    with pytest.raises(WidgetError):
        models.validate_widget({"type": "kv_card", "title": "x", "data": {}, "widget_id": 5})


# ---------------------------------------------------------------- 本轮收集


def test_collect_dedupes_and_caps(monkeypatch):
    service.begin_turn()
    base = {"type": "kv_card", "title": "卡片", "data": {"items": [{"label": "a", "value": "b"}]}}
    first = models.validate_widget(base)
    assert service.collect(first) is True
    assert service.collect(first) is False  # 相同内容只收一次

    for index in range(MAX_WIDGETS_PER_TURN + 3):
        item = models.validate_widget(
            {"type": "kv_card", "title": f"卡片{index}", "data": {"items": [{"label": "a", "value": "b"}]}}
        )
        service.collect(item)
    assert len(service.turn_widgets()) == MAX_WIDGETS_PER_TURN

    service.reset_turn_widgets()
    assert service.turn_widgets() == []


def test_signature_ignores_widget_id():
    a = models.build_widget("kv_card", "卡片", {"items": [{"label": "a", "value": "b"}]}, widget_id="W-1")
    b = dict(a, widget_id="W-2")
    assert models.signature(a) == models.signature(b)


# ---------------------------------------------------------------- render_widget 工具


def _execute(name, args):
    from app.agent.documents import registry
    from app.agent.ui import widget_tools  # noqa: F401  导入即注册

    return registry.execute(name, args)


def test_render_widget_registered_with_description():
    from app.agent.documents import registry
    from app.agent.ui import widget_tools  # noqa: F401

    entry = registry.TOOLS["render_widget"]
    assert "什么时候该用我" in entry["description"]
    assert "schedule_grid" in entry["description"]
    assert entry["inputSchema"]["required"] == ["widget_type", "title", "data"]


def test_render_widget_returns_widget_and_summary():
    result = _execute(
        "render_widget",
        {
            "widget_type": "course_picker",
            "title": "可选课程",
            "data": {"courses": [{"course_id": "C-001", "name": "数据结构"}], "total": 1},
        },
    )
    assert result["ok"] is True
    assert result["widget"]["type"] == "course_picker"
    assert "选课候选列表" in result["summary"]
    assert result["widget_type"] == "course_picker"


def test_render_widget_rejects_invalid_and_leaks_no_widget():
    result = _execute(
        "render_widget",
        {"widget_type": "chart", "title": "图", "data": {"labels": ["a"], "series": []}},
    )
    assert result["ok"] is False
    assert "widget" not in result
    assert "series" in result["error"]

    injected = _execute(
        "render_widget",
        {
            "widget_type": "kv_card",
            "title": "卡片",
            "data": {"items": [{"label": "a", "value": "b"}], "html": "<script>x</script>"},
        },
    )
    assert injected["ok"] is False
    assert "不允许字段" in injected["error"]


def test_render_widget_disabled_by_switch(monkeypatch):
    """开关关闭时 render_widget 仍可调用，但会话层不挂载；这里验证业务构建器不产卡片。"""
    monkeypatch.setenv("UI_WIDGETS_ENABLED", "0")
    assert service.timetable_widget([{"weekday": 1, "weekday_name": "周一", "items": [
        {"course_name": "数据结构", "start_period": 1, "end_period": 2}
    ]}]) is None
    assert service.course_picker_widget([{"course_id": "C-1", "name": "课"}]) is None


# ---------------------------------------------------------------- 业务构建器


def test_timetable_widget_from_service_days():
    widget = service.timetable_widget(
        [
            {
                "weekday": 2,
                "weekday_name": "周二",
                "items": [
                    {"course_name": "操作系统", "teacher": "李老师", "room": "B2-301",
                     "start_period": 3, "end_period": 4},
                    {"course_name": "", "start_period": 5, "end_period": 6},
                ],
            }
        ],
        total=2,
        footer="共 1 门",
    )
    assert widget["data"]["days"][0]["label"] == "周二"
    assert [item["title"] for item in widget["data"]["days"][0]["items"]] == ["操作系统"]
    assert widget["data"]["total"] == 2
    assert widget["data"]["footer"] == "共 1 门"


def test_timetable_widget_empty_returns_none():
    assert service.timetable_widget([]) is None
    assert service.timetable_widget([{"weekday": 1, "items": []}]) is None
    assert service.timetable_widget("bad") is None


def test_course_picker_tags_and_limit():
    items = [
        {"course_id": "C-1", "name": "已选课", "credits": 3, "enrolled": True},
        {"course_id": "C-2", "name": "冲突课", "conflicts_with_enrolled": [{"course_name": "x"}]},
        {"course_id": "C-3", "name": "满员课", "full": True},
        {"course_id": "C-4", "name": "正常课"},
    ]
    widget = service.course_picker_widget(items, limit=2)
    assert widget["data"]["total"] == 4
    assert "只展示前 2 门" in widget["data"]["hint"]
    assert widget["data"]["courses"][0]["tags"] == ["已选"]

    full = service.course_picker_widget(items, limit=10)
    assert {course["name"]: course.get("tags") for course in full["data"]["courses"]} == {
        "已选课": ["已选"],
        "冲突课": ["时间冲突"],
        "满员课": ["已满"],
        "正常课": [],
    }


def test_course_picker_skips_items_without_id_or_name():
    assert service.course_picker_widget([{"course_id": "", "name": "x"}]) is None
    assert service.course_picker_widget([{"name": "x"}]) is None


def test_course_picker_intent_drop():
    """退课清单：data.intent=drop 会落字段；已选课不再打「已选」标签（整张表都是已选）。"""
    items = [
        {"course_id": "C-1", "name": "已选课", "enrolled": True},
        {"course_id": "C-2", "name": "另一门", "enrolled": True},
    ]
    widget = service.course_picker_widget(items, title="已选课程", intent="drop")

    assert widget["data"]["intent"] == "drop"
    assert [course.get("tags") for course in widget["data"]["courses"]] == [[], []]
    # 重新校验一遍白名单也放行
    assert models.validate_widget(widget)["data"]["intent"] == "drop"


def test_course_picker_intent_default_enroll_not_stored():
    """缺省 / enroll 是同一件事：不落 intent 字段，已选课仍标「已选」。"""
    items = [{"course_id": "C-1", "name": "已选课", "enrolled": True}]
    for intent in ("enroll", None, "bogus"):
        kwargs = {"intent": intent} if intent is not None else {}
        widget = service.course_picker_widget(items, **kwargs)
        assert "intent" not in widget["data"]
        assert widget["data"]["courses"][0]["tags"] == ["已选"]


def test_course_picker_intent_rejects_unknown_value():
    with pytest.raises(WidgetError):
        models.build_widget(
            "course_picker",
            "已选课程",
            {"courses": [{"course_id": "C-1", "name": "课"}], "total": 1, "intent": "delete"},
        )


def test_admission_widget_line_for_multi_year():
    result = {
        "province": "浙江",
        "year": None,
        "major": None,
        "items": [
            {"province": "浙江", "year": 2023, "min_score": 560},
            {"province": "浙江", "year": 2024, "min_score": 561},
        ],
        "disclaimer": "仅供参考",
        "updated_at": "2026-11",
    }
    widget = service.admission_widget(result)
    assert widget["type"] == "chart"
    assert widget["data"]["labels"] == ["2023", "2024"]
    assert widget["data"]["series"][0]["values"] == [560, 561]
    assert widget["data"]["unit"] == "分"


def test_admission_widget_kv_for_single_year_or_major():
    single = service.admission_widget(
        {"province": "河南", "year": 2024, "major": None,
         "items": [{"province": "河南", "year": 2024, "min_score": 560}]}
    )
    assert single["type"] == "kv_card"
    labels = {item["label"]: item["value"] for item in single["data"]["items"]}
    assert labels["年份"] == "2024"
    assert labels["最低分"] == "560 分"

    major = service.admission_widget(
        {"province": "浙江", "year": 2024, "major": "计算机科学与技术",
         "items": [{"year": 2023, "min_score": 600}, {"year": 2024, "min_score": 610}]}
    )
    assert major["type"] == "kv_card"
    assert service.admission_widget({"items": []}) is None


def test_weather_widget_parses_current_weather():
    widget = service.weather_widget(
        "get_weather",
        "浙江科技大学 当前晴，气温 20°C，湿度 60%，风速 8 km/h",
    )
    assert widget["type"] == "kv_card"
    labels = {item["label"]: item["value"] for item in widget["data"]["items"]}
    assert labels["天气"] == "晴"
    assert labels["气温"] == "20°C"
    assert labels["湿度"] == "60%"
    assert labels["风速"] == "8 km/h"


def test_weather_widget_forecast_and_failures():
    forecast = service.weather_widget(
        "get_forecast",
        "浙江科技大学 未来 3 天预报：\n- 周一（12-14）：晴，5~14°C，降水概率 10%",
    )
    assert forecast["type"] == "kv_card"
    assert "未来 3 天" in str(forecast["data"]["items"])

    assert service.weather_widget("get_weather", "查询天气失败：超时") is None
    assert service.weather_widget("get_weather", "定位失败") is None
    assert service.weather_widget("get_weather", "") is None
    assert service.weather_widget("get_forecast", "浙江科技大学 未来 0 天预报：") is None


def test_attach_keeps_result_without_widget():
    result = {"ok": True, "summary": "x"}
    assert service.attach(result, None) is result
    assert "widget" not in result
    widget = {"widget_id": "W-1", "type": "kv_card", "title": "t", "data": {}}
    assert service.attach(result, widget)["widget"] == widget


def test_build_failure_does_not_raise():
    """业务构建器遇到脏数据只返回 None，不让工具调用失败。"""
    assert service.course_picker_widget([{"course_id": "C-1", "name": "<script>x</script>"}]) is None
    widget = service.timetable_widget(
        [{"weekday": 1, "weekday_name": "周一", "items": [
            {"course_name": "数据结构", "start_period": 1, "end_period": 2}
        ]}]
    )
    assert json.dumps(widget, ensure_ascii=False)  # 可序列化
