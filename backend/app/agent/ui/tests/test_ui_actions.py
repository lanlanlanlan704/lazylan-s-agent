# 界面动作测试：清单、界面状态解析、三个工具的参数校验与失败口径、
# 工具循环产出 ui_action、提示词只列本角色目的地、落库仍是原文。
# 不依赖真实模型：流式用例替换 tool_loop.run_turn，工具用例在显式设置的 ContextVar 下直接调用。

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent import llm
from app.agent.documents import registry
from app.agent.ui import catalog, context, tools
from app.database import dispose_engines, init_db
from app.main import app


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "0")
    monkeypatch.setenv("MEMORY_USER_ENABLED", "0")
    init_db()
    yield
    dispose_engines()


@pytest.fixture
def client():
    return TestClient(app)


def _headers(client, username="admin", password="123456") -> dict:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        name, data = None, None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        if name:
            events.append((name, data or {}))
    return events


def _ui_context(page="profile", actions=(), state=None, feedback=()):
    raw = {"page": page, "actions": list(actions), "state": dict(state or {})}
    return context.parse_context(raw, list(feedback))


# ---------------------------------------------------------------- 清单


def test_catalog_filters_by_role():
    student_ids = {item["id"] for item in catalog.for_role("student")}
    assert "profile.timetable" in student_ids
    assert "profile.admin_users" not in student_ids
    assert "profile.teaching" not in student_ids

    admin_ids = {item["id"] for item in catalog.for_role("admin")}
    assert "profile.admin_users" in admin_ids
    assert "profile.timetable" not in admin_ids

    visitor_ids = {item["id"] for item in catalog.for_role("visitor")}
    assert "profile.timetable" not in visitor_ids
    assert "profile.files" not in visitor_ids
    assert "profile.password" in visitor_ids


def test_catalog_get_respects_role():
    item = catalog.get("profile.password", "student")
    assert item is not None
    assert "修改个人信息" in item["location"]
    assert catalog.get("profile.admin_users", "student") is None


def test_catalog_ids_match_frontend():
    """前后端清单靠 id 对齐：前端每个 id 后端都要认识，后端每个 id 前端都要能到达。"""
    js_path = (
        Path(__file__).resolve().parents[5]
        / "frontend"
        / "src"
        / "views"
        / "agent"
        / "ui"
        / "destinations.js"
    )
    if not js_path.exists():
        pytest.skip("前端清单文件不存在（只跑后端仓库时跳过）")
    text = js_path.read_text(encoding="utf-8")
    # 匹配 id: 'xxx' 或 id: "xxx"
    frontend_ids = set(re.findall(r"""[{,]\s*id:\s*['"]([a-z_.]+)['"]""", text))
    backend_ids = {item["id"] for item in catalog.DESTINATIONS}
    assert frontend_ids == backend_ids


# ---------------------------------------------------------------- 界面状态解析


def test_ui_context_invalid_is_ignored():
    assert context.parse_context(None) is None
    assert context.parse_context({"page": "login"}) is None
    assert context.parse_context("not a dict") is None
    # 超长字符串被截断，不抛异常
    ctx = context.parse_context(
        {"page": "profile", "state": {"selected_building": "x" * 500}}
    )
    assert len(ctx.state["selected_building"]) <= 64


def test_render_state_includes_feedback():
    ctx = context.parse_context(
        {"page": "profile", "state": {}},
        [{"target": "profile.timetable", "message": "页面元素未出现", "ok": False}],
    )
    text = context.render_state(ctx)
    assert "【界面状态】" in text
    assert "profile.timetable" in text
    assert "页面元素未出现" in text


# ---------------------------------------------------------------- 工具


def test_open_ui_unknown_target():
    registry.set_current_role("student")
    context.set_context(_ui_context())
    result = registry.execute("open_ui", {"target": "nonexistent.target"})
    assert result["ok"] is False
    assert "未知位置" in result["error"]


def test_open_ui_target_not_for_role():
    registry.set_current_role("student")
    context.set_context(_ui_context())
    result = registry.execute("open_ui", {"target": "profile.admin_users"})
    assert result["ok"] is False


def test_open_ui_returns_action():
    registry.set_current_role("student")
    context.set_context(_ui_context())
    result = registry.execute("open_ui", {"target": "profile.password"})
    assert result["ok"] is True
    assert result["title"] == "修改密码"
    assert "修改个人信息" in result["location"]
    assert result["ui_action"]["type"] == "navigate"
    assert result["ui_action"]["target"] == "profile.password"


def test_open_ui_without_page_ui():
    registry.set_current_role("student")
    context.set_context(None)
    result = registry.execute("open_ui", {"target": "profile.password"})
    assert result["ok"] is False


def test_mount_ui_tools():
    assert tools.mount_tool_names("profile", []) == ["open_ui"]
    # 后端未定义的动作不挂
    assert tools.mount_tool_names("profile", ["nope"]) == ["open_ui"]


# ---------------------------------------------------------------- 提示词


def test_prompt_lists_role_targets():
    from app.agent.ui.prompt import build_hint

    ctx = _ui_context(page="profile")
    hint = build_hint(ctx, "student", ["open_ui"])
    assert "profile.timetable" in hint
    assert "profile.admin_users" not in hint


# ---------------------------------------------------------------- 工具循环与流式


@pytest.mark.anyio
async def test_loop_emits_ui_action(monkeypatch):
    from app.agent.documents import loop

    async def fake_round(messages, spec):
        if messages and messages[-1].get("role") == "tool":
            yield {"event": "__end", "data": {"text": "已打开", "tool_calls": []}}
        else:
            calls = [
                {
                    "id": "c1",
                    "function": {
                        "name": "open_ui",
                        "arguments": '{"target": "profile.password"}',
                    },
                }
            ]
            yield {"event": "__end", "data": {"text": "", "tool_calls": calls}}

    monkeypatch.setattr(loop, "_round", fake_round)
    registry.set_current_role("student")
    context.set_context(_ui_context())

    messages = [{"role": "user", "content": "我要改密码"}]
    events = [
        event
        async for event in loop.run_turn(
            messages,
            tools=[
                {
                    "type": "function",
                    "function": {"name": "open_ui", "description": "x", "parameters": {}},
                }
            ],
        )
    ]
    names = [event["event"] for event in events]
    assert "ui_action" in names
    assert names.index("ui_action") < names.index("tool_result")

    # 回灌给模型的内容里不带 ui_action（模型已有 title/location，不重复占 token）
    tool_message = next(m for m in messages if m.get("role") == "tool")
    assert "ui_action" not in tool_message["content"]
    assert "修改密码" in tool_message["content"]


def test_stream_forwards_ui_action(client, monkeypatch):
    from app.agent.chat.routes import streaming

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        yield {
            "event": "ui_action",
            "data": {"id": "c1", "type": "navigate", "target": "profile.password",
                     "title": "修改密码", "location": "个人空间页"},
        }
        yield {"event": "token", "data": {"text": "已帮你打开。"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)

    headers = _headers(client)
    resp = client.post(
        "/api/v1/agent/chat/stream",
        json={"question": "我要改密码", "ui_context": {"page": "profile"}},
        headers=headers,
    )
    events = _parse_sse(resp.text)
    names = [name for name, _ in events]
    assert "ui_action" in names
    action = next(data for name, data in events if name == "ui_action")
    assert action["target"] == "profile.password"


def test_ui_state_not_persisted(client, monkeypatch):
    """界面状态只拼在本轮请求里，落库的 user_message 是原文。"""
    from app.agent.chat.routes import streaming

    captured = {}

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        captured["messages"] = list(messages)
        yield {"event": "token", "data": {"text": "好的。"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)

    headers = _headers(client)
    resp = client.post(
        "/api/v1/agent/chat/stream",
        json={
            "question": "怎么改密码",
            "ui_context": {
                "page": "profile",
                "state": {},
            },
        },
        headers=headers,
    )
    events = _parse_sse(resp.text)
    done = next(data for name, data in events if name == "done")

    last_user = [m for m in captured["messages"] if m.get("role") == "user"][-1]
    assert "【界面状态】" in last_user["content"]
    assert "怎么改密码" in last_user["content"]

    session_id = done["session_id"]
    history = client.get(
        f"/api/v1/agent/sessions/{session_id}/messages", headers=headers
    ).json()
    assert history["data"]["items"][0]["user_message"] == "怎么改密码"


def _capture_tools(client, monkeypatch, question, ui_context=None, enabled="1"):
    """跑一轮并取模型实际拿到的工具名；开启记忆工具保证一定会进工具循环。"""
    from app.agent.chat.routes import streaming

    captured = {}

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        captured["tools"] = [item["function"]["name"] for item in (tools or [])]
        captured["messages"] = list(messages)
        yield {"event": "token", "data": {"text": "好的。"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)
    monkeypatch.setenv("MEMORY_USER_ENABLED", "1")
    monkeypatch.setenv("UI_ACTIONS_ENABLED", enabled)

    payload = {"question": question}
    if ui_context is not None:
        payload["ui_context"] = ui_context
    client.post(
        "/api/v1/agent/chat/stream",
        json=payload,
        headers=_headers(client),
    )
    return captured


def test_mount_open_ui_with_ui_context(client, monkeypatch):
    captured = _capture_tools(client, monkeypatch, "你好", {"page": "profile"})
    assert "open_ui" in captured["tools"]


def test_no_ui_tools_without_ui_context(client, monkeypatch):
    captured = _capture_tools(client, monkeypatch, "你好")
    assert "open_ui" not in captured["tools"]


def test_no_ui_tools_when_disabled(client, monkeypatch):
    captured = _capture_tools(client, monkeypatch, "你好", {"page": "profile"}, enabled="0")
    assert "open_ui" not in captured["tools"]
