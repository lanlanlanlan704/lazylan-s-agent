# Generative UI 全链路测试：业务工具附带卡片、工具循环产出 ui_widget、
# 流式层推送与落库、历史消息恢复 widgets、老库缺列迁移、开关关闭时的口径。
# 不依赖真实模型与网络：工具循环替换成固定事件序列。

import asyncio
import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app.agent import llm
from app.agent.chat import store
from app.agent.chat.routes import streaming
from app.agent.documents import loop, registry
from app.agent.ui import service as widget_service
from app.database import dispose_engines, init_db
from app.main import app

ADMIN = {"user_id": "u-001", "username": "admin", "role": "admin"}


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    dispose_engines()
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "0")
    monkeypatch.setenv("MEMORY_USER_ENABLED", "0")
    monkeypatch.setenv("UI_WIDGETS_ENABLED", "1")
    init_db()
    widget_service.reset_turn_widgets()
    yield
    widget_service.reset_turn_widgets()
    dispose_engines()


@pytest.fixture
def client():
    return TestClient(app)


def _headers(client, username="admin", password="123456") -> dict:
    body = client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    ).json()
    return {"Authorization": f"Bearer {body['data']['token']}"}


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        name, data = None, None
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if name:
            events.append((name, data or {}))
    return events


def _widget(widget_type="kv_card", title="卡片"):
    return {
        "type": widget_type,
        "title": title,
        "data": {"items": [{"label": "a", "value": "b"}]},
    }


def _turn(**overrides) -> dict:
    turn = {
        "record_id": 701,
        "session_id": "S-WIDGET",
        "messages": [{"role": "user", "content": "现在天气怎么样"}],
        "sources": [],
        "attachments": [],
        "retrieval_ms": 0,
    }
    turn.update(overrides)
    return turn


def _run_stream(monkeypatch, turn, fake_run_turn, tool_names=("render_widget",)):
    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)
    saved: list[dict] = []
    from app.agent.chat import service as chat_service

    monkeypatch.setattr(
        chat_service,
        "save_answer",
        lambda turn, answer: saved.append(
            {"answer": answer, "widgets": turn.get("widgets")}
        ),
    )

    async def collect():
        return [
            chunk
            async for chunk in streaming.stream_turn(
                turn, {"user_id": "u-001"}, tool_names=list(tool_names)
            )
        ]

    return _parse_sse("".join(asyncio.run(collect()))), saved


# ---------------------------------------------------------------- 业务工具附带卡片


@pytest.fixture
def as_student():
    registry.set_current_role("student")
    registry.set_current_username("2022000001")
    yield
    registry.set_current_role("")
    registry.set_current_username("")


def test_admission_tool_keeps_text_and_adds_chart():
    from app.agent.admission.tools import admission_scores

    result = admission_scores("浙江")
    # 原有文本字段一个不少
    assert result["province"] == "浙江"
    assert result["items"]
    assert result["disclaimer"]
    assert result["majors"] == [] or isinstance(result["majors"], list)
    # 附带卡片
    assert result["widget"]["type"] == "chart"
    assert len(result["widget"]["data"]["series"][0]["values"]) >= 2


def test_admission_tool_widget_disabled(monkeypatch):
    monkeypatch.setenv("UI_WIDGETS_ENABLED", "0")
    from app.agent.admission.tools import admission_scores

    result = admission_scores("浙江")
    assert result["items"]
    assert "widget" not in result


def test_schedule_query_tool_adds_grid(as_student):
    from app.agent.schedule import store, tools  # noqa: F401  导入即注册
    from app.agent.schedule import seed

    seed.seed()
    store.upsert_course("C-W1", "数据结构精讲", "张老师", 3.0)
    store.add_entry("C-W1", 1, 1, 2, "Z9-901")

    result = registry.execute("schedule_query", {"course": "数据结构精讲"})

    assert result["ok"] is True
    assert result["total"] == 1
    widget = result["widget"]
    assert widget["type"] == "schedule_grid"
    assert widget["data"]["days"][0]["items"][0]["title"] == "数据结构精讲"
    assert widget["data"]["days"][0]["items"][0]["room"] == "Z9-901"


def test_schedule_list_courses_adds_picker(as_student):
    from app.agent.schedule import seed
    from app.agent.schedule import tools  # noqa: F401

    seed.seed()
    result = registry.execute("schedule_list_courses", {})

    assert result["ok"] is True
    assert "items" in result
    widget = result["widget"]
    assert widget["type"] == "course_picker"
    assert len(widget["data"]["courses"]) <= 20
    assert widget["data"]["total"] == result["total"]
    assert "intent" not in widget["data"]  # 待选清单，按钮按「选这门」渲染


def test_schedule_my_courses_adds_drop_picker(as_student):
    """「我选了哪些课 / 我想退课」的清单是已选课程，卡片要按退课意图出按钮。"""
    from app.agent.schedule import seed, store
    from app.agent.schedule import tools  # noqa: F401

    seed.seed()
    store.upsert_student("2022000001", "张明", "计算机", credit_cap=25.0)
    store.upsert_course("C-D1", "可退的课", "张老师", 2.0)
    store.add_enrollment("2022000001", "C-D1")

    result = registry.execute("schedule_my_courses", {})

    assert result["ok"] is True
    widget = result["widget"]
    assert widget["type"] == "course_picker"
    assert widget["title"] == "已选课程"
    assert widget["data"]["intent"] == "drop"
    # 每门课都已选，不再重复打「已选」标签
    assert all(not course.get("tags") for course in widget["data"]["courses"])


def test_schedule_tools_without_widget_keep_text(monkeypatch):
    """开关关闭时业务工具只返回原文本，不产生 widget 字段。"""
    monkeypatch.setenv("UI_WIDGETS_ENABLED", "0")
    from app.agent.schedule import seed, store
    from app.agent.schedule import tools  # noqa: F401

    seed.seed()
    store.upsert_course("C-W2", "操作系统原理X", "李老师", 3.0)
    store.add_entry("C-W2", 2, 3, 4, "Z9-902")
    registry.set_current_role("admin")
    try:
        result = registry.execute("schedule_query", {"course": "操作系统原理X"})
    finally:
        registry.set_current_role("")
    assert result["ok"] is True
    assert result["total"] == 1
    assert "widget" not in result


def test_weather_handler_adds_card_without_changing_text(monkeypatch, tmp_path):
    from app.agent.mcp import client

    handler = client.make_tool_handler(tmp_path / "weather_server.py", "get_weather")
    monkeypatch.setattr(
        client,
        "run_server_tool_sync",
        lambda script, name, args: {
            "ok": True,
            "data": "浙江科技大学 当前晴，气温 20°C，湿度 60%，风速 8 km/h",
        },
    )
    result = handler(city="杭州")
    assert result["data"].startswith("浙江科技大学 当前晴")
    assert result["widget"]["type"] == "kv_card"


def test_weather_handler_failure_has_no_card(monkeypatch, tmp_path):
    from app.agent.mcp import client

    handler = client.make_tool_handler(tmp_path / "weather_server.py", "get_weather")
    monkeypatch.setattr(
        client,
        "run_server_tool_sync",
        lambda script, name, args: {"ok": False, "error": "查询天气失败"},
    )
    result = handler(city="杭州")
    assert result["ok"] is False
    assert "widget" not in result


def test_weather_handler_widget_error_is_swallowed(monkeypatch, tmp_path):
    from app.agent.mcp import client

    monkeypatch.setattr(
        client, "run_server_tool_sync", lambda *a: {"ok": True, "data": "浙江科技大学 当前晴"}
    )
    monkeypatch.setattr(
        widget_service, "weather_widget", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    handler = client.make_tool_handler(tmp_path / "weather_server.py", "get_weather")
    result = handler(city="杭州")
    assert result == {"ok": True, "data": "浙江科技大学 当前晴"}


# ---------------------------------------------------------------- 工具循环产出 ui_widget


@pytest.mark.anyio
async def test_loop_emits_ui_widget_and_strips_from_model_context(as_student):
    from app.agent.schedule import seed, store
    from app.agent.schedule import tools  # noqa: F401

    seed.seed()
    store.upsert_course("C-W3", "编译原理", "王老师", 3.0)
    store.add_entry("C-W3", 3, 1, 2, "C1-101")

    async def fake_round(messages, spec, **kwargs):
        if messages and messages[-1].get("role") == "tool":
            yield {"event": "__end", "data": {"text": "已在卡片里", "tool_calls": []}}
        else:
            yield {
                "event": "__end",
                "data": {
                    "text": "",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "function": {
                                "name": "schedule_query",
                                "arguments": '{"course": "编译原理"}',
                            },
                        }
                    ],
                },
            }

    original = loop._round
    loop._round = fake_round
    try:
        messages = [{"role": "user", "content": "我的课表"}]
        events = [
            event
            async for event in loop.run_turn(
                messages, tools=registry.openai_tools(["schedule_query"])
            )
        ]
    finally:
        loop._round = original

    widget_events = [event for event in events if event["event"] == "ui_widget"]
    assert len(widget_events) == 1
    assert widget_events[0]["data"]["type"] == "schedule_grid"
    assert widget_events[0]["data"]["tool_call_id"] == "c1"

    # 回灌给模型的内容里不带整份卡片，只保留原文本结果
    tool_message = next(m for m in messages if m.get("role") == "tool")
    assert "widget" not in json.loads(tool_message["content"])
    assert "编译原理" in tool_message["content"]
    # 本轮收集队列里也登记了这张卡片
    assert len(widget_service.turn_widgets()) == 1


@pytest.mark.anyio
async def test_loop_drops_invalid_widget_from_mcp_like_tool(monkeypatch):
    """工具来自 MCP 等未受控来源、卡片不合规时静默丢弃，不影响工具结果。"""

    def fake_execute(name, arguments):
        return {
            "ok": True,
            "summary": "外部工具结果",
            "widget": {"type": "iframe", "title": "x", "data": {"src": "http://evil"}},
        }

    async def fake_round(messages, spec, **kwargs):
        if messages and messages[-1].get("role") == "tool":
            yield {"event": "__end", "data": {"text": "完成", "tool_calls": []}}
        else:
            yield {
                "event": "__end",
                "data": {
                    "text": "",
                    "tool_calls": [
                        {"id": "c9", "function": {"name": "external_tool", "arguments": "{}"}}
                    ],
                },
            }

    monkeypatch.setattr(registry, "execute", fake_execute)
    original = loop._round
    loop._round = fake_round
    try:
        events = [
            event
            async for event in loop.run_turn(
                [{"role": "user", "content": "x"}],
                tools=[
                    {"type": "function", "function": {"name": "external_tool", "parameters": {}}}
                ],
            )
        ]
    finally:
        loop._round = original

    names = [event["event"] for event in events]
    assert "ui_widget" not in names
    assert "error" not in names
    result = next(event for event in events if event["event"] == "tool_result")
    assert result["data"]["ok"] is True
    assert widget_service.turn_widgets() == []


# ---------------------------------------------------------------- 流式层推送与落库


def test_stream_forwards_ui_widget_and_done(monkeypatch):
    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        yield {
            "event": "ui_widget",
            "data": {
                "widget_id": "W-AAA",
                "type": "kv_card",
                "title": "当前天气",
                "data": {"items": [{"label": "天气", "value": "晴"}]},
                "tool_call_id": "c1",
            },
        }
        yield {"event": "token", "data": {"text": "今天晴。"}}

    events, saved = _run_stream(monkeypatch, _turn(), fake_run_turn)

    widget = next(data for name, data in events if name == "ui_widget")
    assert widget["tool_call_id"] == "c1"
    assert widget["type"] == "kv_card"

    done = next(data for name, data in events if name == "done")
    # done.widgets 与逐条事件一致，但已剥掉前端专用的 tool_call_id
    assert done["widgets"] == [
        {key: value for key, value in widget.items() if key != "tool_call_id"}
    ]
    assert saved[0]["widgets"] == done["widgets"]
    assert saved[0]["answer"] == "今天晴。"


def test_stream_drops_invalid_ui_widget(monkeypatch):
    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        yield {"event": "ui_widget", "data": {"type": "table", "title": "表", "data": {"rows": []}}}
        yield {"event": "ui_widget", "data": "not-a-dict"}
        yield {"event": "token", "data": {"text": "好的。"}}

    events, saved = _run_stream(monkeypatch, _turn(), fake_run_turn)

    assert not [name for name, _ in events if name == "ui_widget"]
    done = next(data for name, data in events if name == "done")
    assert done["widgets"] == []
    assert saved[0]["widgets"] == []


def test_stream_backfills_collected_widgets(monkeypatch):
    """工具层只登记了卡片、没经 ui_widget 事件发出时，流式层补推一次。"""

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        from app.agent.ui import models as widget_models

        widget_service.begin_turn()
        widget_service.collect(
            widget_models.build_widget(
                "kv_card", "补推卡片", {"items": [{"label": "a", "value": "b"}]}
            )
        )
        yield {"event": "token", "data": {"text": "见卡片。"}}

    events, saved = _run_stream(monkeypatch, _turn(), fake_run_turn)

    widgets = [data for name, data in events if name == "ui_widget"]
    assert len(widgets) == 1
    assert widgets[0]["title"] == "补推卡片"
    assert saved[0]["widgets"][0]["title"] == "补推卡片"


def test_stream_no_widget_events_outside_tool_mode(monkeypatch):
    async def fake_stream_answer(turn):
        yield "普通回答"

    monkeypatch.setattr(streaming.service, "stream_answer", fake_stream_answer)

    async def collect():
        return [
            chunk
            async for chunk in streaming.stream_turn(_turn(), {"user_id": "u-001"})
        ]

    events = _parse_sse("".join(asyncio.run(collect())))
    assert not [name for name, _ in events if name == "ui_widget"]
    done = next(data for name, data in events if name == "done")
    assert done["widgets"] == []


def test_stream_resets_collection_queue_after_turn(monkeypatch):
    """一轮结束后清空收集队列，避免卡片串到下一个请求。"""
    from app.agent.ui import models as widget_models

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        widget_service.begin_turn()
        widget_service.collect(
            widget_models.build_widget(
                "kv_card", "一轮卡片", {"items": [{"label": "a", "value": "b"}]}
            )
        )
        yield {"event": "token", "data": {"text": "完成。"}}

    _run_stream(monkeypatch, _turn(), fake_run_turn)

    assert widget_service.turn_widgets() == []


# ---------------------------------------------------------------- 落库与历史恢复


def test_widgets_persisted_and_returned_in_session_messages(client):
    headers = _headers(client)
    session_id = store.create_session(ADMIN["user_id"], "卡片测试")
    record_id = store.save_record(ADMIN, session_id, "天气", "[]")
    widgets = [
        {
            "widget_id": "W-1",
            "type": "kv_card",
            "title": "当前天气",
            "data": {"items": [{"label": "天气", "value": "晴"}]},
        }
    ]
    store.set_output(record_id, "今天晴。", widgets=widgets)

    body = client.get(
        f"/api/v1/agent/sessions/{session_id}/messages", headers=headers
    ).json()

    assert body["code"] == 0
    item = body["data"]["items"][0]
    assert item["id"] == record_id
    assert item["widgets"] == widgets


def test_records_without_widgets_return_empty_list(client):
    headers = _headers(client)
    session_id = store.create_session(ADMIN["user_id"], "旧记录")
    record_id = store.save_record(ADMIN, session_id, "旧问题", "[]")
    store.set_output(record_id, "旧回答")

    body = client.get(
        f"/api/v1/agent/sessions/{session_id}/messages", headers=headers
    ).json()
    assert body["data"]["items"][0]["widgets"] == []


def test_widgets_json_broken_content_returns_empty(client):
    session_id = store.create_session(ADMIN["user_id"], "脏数据")
    record_id = store.save_record(ADMIN, session_id, "问", "[]")
    store.set_output(record_id, "答")
    with store.get_session() as db:
        from app.agent.chat.models import AgentChatRecord

        row = db.get(AgentChatRecord, record_id)
        row.widgets_json = "{not json"
        db.commit()

    items, _ = store.recent_records(session_id, 10)
    assert items[0]["widgets"] == []


def test_ensure_record_columns_adds_widgets_json(tmp_path, monkeypatch):
    """老库没有 widgets_json 列时，init_db 自动补列，已有数据不丢。"""
    dispose_engines()
    db_path = tmp_path / "legacy_widgets.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE agent_chat_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            username TEXT NOT NULL,
            user_message TEXT NOT NULL,
            input TEXT NOT NULL,
            output TEXT,
            thinking TEXT,
            tools_json TEXT,
            sources_json TEXT,
            grounding_json TEXT,
            trace_json TEXT,
            created_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO agent_chat_records (session_id, user_id, username, user_message, input, output, created_at) "
        "VALUES ('S-OLD', 'u-001', 'admin', '旧问题', '[]', '旧回答', ?)",
        (time.time(),),
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    init_db()

    columns = {
        row[1]
        for row in sqlite3.connect(db_path).execute("PRAGMA table_info(agent_chat_records)")
    }
    assert "widgets_json" in columns

    record_id = store.save_record(ADMIN, "S-OLD", "新问题", "[]")
    store.set_output(
        record_id,
        "新回答",
        widgets=[{"widget_id": "W-9", "type": "kv_card", "title": "t", "data": {"items": []}}],
    )
    items, _ = store.recent_records("S-OLD", 10)
    by_id = {item["id"]: item for item in items}
    assert by_id[record_id]["widgets"][0]["widget_id"] == "W-9"
    # 旧记录保留且卡片字段为空数组
    old = next(item for item in items if item["user_message"] == "旧问题")
    assert old["output"] == "旧回答"
    assert old["widgets"] == []


def test_ensure_record_columns_idempotent():
    store.ensure_record_columns()
    store.ensure_record_columns()
    columns = {
        row[1] for row in store.get_engine().connect().exec_driver_sql(
            "PRAGMA table_info(agent_chat_records)"
        )
    }
    assert "widgets_json" in columns


# ---------------------------------------------------------------- 会话级挂载口径


def _capture_stream(client, monkeypatch, question, enabled="1", ui_context=None):
    from app.agent.chat.routes import streaming as stream_module

    captured = {}

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        captured["tools"] = [item["function"]["name"] for item in (tools or [])]
        captured["messages"] = list(messages)
        yield {"event": "token", "data": {"text": "好的。"}}

    monkeypatch.setattr(stream_module.tool_loop, "run_turn", fake_run_turn)
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)
    monkeypatch.setenv("MEMORY_USER_ENABLED", "1")
    monkeypatch.setenv("UI_WIDGETS_ENABLED", enabled)

    payload = {"question": question}
    if ui_context is not None:
        payload["ui_context"] = ui_context
    client.post("/api/v1/agent/chat/stream", json=payload, headers=_headers(client))
    return captured


def test_render_widget_mounted_in_tool_turn(client, monkeypatch):
    captured = _capture_stream(client, monkeypatch, "你好")
    assert "render_widget" in captured["tools"]


def test_render_widget_not_mounted_when_disabled(client, monkeypatch):
    captured = _capture_stream(client, monkeypatch, "你好", enabled="0")
    assert "render_widget" not in captured["tools"]


def test_widget_prompt_injected_only_with_render_widget(client, monkeypatch):
    from app.agent.ui.prompt import WIDGET_RULES

    captured = _capture_stream(client, monkeypatch, "你好")
    assert WIDGET_RULES in captured["messages"][0]["content"]

    off = _capture_stream(client, monkeypatch, "你好", enabled="0")
    assert WIDGET_RULES not in off["messages"][0]["content"]
