# 办公 Agent 对话与会话测试。
# 覆盖：自动建会话、会话隔离、分页、流式输出、落库。
# 不依赖真实模型：通过 monkeypatch 关闭或替换 LLM 调用。
# 每个用例使用独立的临时数据库。

import json
import time

import pytest
from fastapi.testclient import TestClient

from app.agent import llm
from app.agent.chat import service as chat_service
from app.agent.chat import store
from app.agent.chat.models import AgentChatRecord
from app.database import dispose_engines, get_session, init_db
from app.main import app


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    # 默认关闭联网搜索，避免测试产生真实请求和费用
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "0")
    # 原有聊天用例继续验证无工具链路；跨会话记忆与知识库工具用例按需单独开启。
    monkeypatch.setenv("MEMORY_USER_ENABLED", "0")
    monkeypatch.setenv("KNOWLEDGE_TOOL_ENABLED", "0")
    init_db()
    yield
    dispose_engines()


@pytest.fixture
def client():
    return TestClient(app)


def _auth_headers(client, username="admin", password="123456") -> dict:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


@pytest.fixture
def headers(client):
    return _auth_headers(client)


def _chat(client, headers, question: str, session_id: str | None = None) -> dict:
    """调用流式接口并把事件拼成和旧非流式接口一致的返回结构。"""
    payload = {"question": question}
    if session_id:
        payload["session_id"] = session_id
    resp = client.post("/api/v1/agent/chat/stream", json=payload, headers=headers)
    assert resp.status_code == 200

    # 参数错误、未登录、会话不存在等情况返回的是 JSON
    if "application/json" in (resp.headers.get("content-type") or ""):
        return resp.json()

    events = _parse_sse(resp.text)
    answer = "".join(data.get("text", "") for name, data in events if name == "token")
    done = next((data for name, data in events if name == "done"), {})
    error = next((data for name, data in events if name == "error"), None)

    if error is not None:
        return {
            "code": 4001,
            "message": error.get("message", ""),
            "data": {"session_id": done.get("session_id")},
        }

    return {
        "code": 0,
        "message": "ok",
        "data": {
            "answer": answer,
            "sources": done.get("sources", []),
            "session_id": done.get("session_id"),
        },
    }


def _stream(client, headers, question: str, session_id: str | None = None) -> list[tuple[str, dict]]:
    payload = {"question": question}
    if session_id:
        payload["session_id"] = session_id
    resp = client.post("/api/v1/agent/chat/stream", json=payload, headers=headers)
    return _parse_sse(resp.text)


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        event = None
        data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if event:
            events.append((event, data))
    return events


# ---------------------------------------------------------------------------
# 参数与登录
# ---------------------------------------------------------------------------

def test_empty_question_returns_1001(client, headers):
    assert _chat(client, headers, "   ")["code"] == 1001


def test_missing_question_returns_1001(client, headers):
    resp = client.post("/api/v1/agent/chat/stream", json={}, headers=headers)
    assert resp.json()["code"] == 1001


def test_chat_requires_login(client):
    resp = client.post(
        "/api/v1/agent/chat/stream", json={"question": "ABB 机器人实验室在哪？"}
    )
    assert resp.json()["code"] == 1002


# ---------------------------------------------------------------------------
# 回答内容
# ---------------------------------------------------------------------------

def test_knowledge_answer_has_sources(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)

    body = _chat(client, headers, "C1 楼的 ABB 机器人实验室在哪个房间？")
    assert body["code"] == 0
    data = body["data"]
    assert "442" in data["answer"]
    assert data["sources"]
    assert data["sources"][0]["doc_id"]
    assert data["session_id"].startswith("S-")


def test_out_of_scope_does_not_make_things_up(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)

    body = _chat(client, headers, "明天食堂的糖醋排骨多少钱？")
    assert body["code"] == 0
    assert body["data"]["sources"] == []
    assert "无法回答" in body["data"]["answer"]


@pytest.mark.anyio
async def test_prepare_turn_skips_web_search_when_disallowed(monkeypatch):
    """走本地工具的问答不联网：既省时间，也避免回答下面附一串不相干的搜索引用。"""
    calls = []

    async def fake_search(question, rewritten=""):
        calls.append(question)
        return [{"title": "无关新闻", "url": "https://example.com"}]

    monkeypatch.setattr(chat_service.web_search, "is_enabled", lambda: True)
    monkeypatch.setattr(chat_service.web_search, "search_web", fake_search)

    turn = await chat_service.prepare_turn(
        {"user_id": "u-001", "username": "admin"},
        "帮我看看周三的课表",
        None,
        allow_search=False,
    )

    assert calls == []
    assert turn["sources"] == []


def test_llm_answer_is_used_when_configured(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)

    async def fake_stream(messages):
        assert any("ABB" in m["content"] for m in messages if m["role"] == "user")
        yield "ABB 机器人实验室位于 C1 教学楼 442 房间。"

    monkeypatch.setattr(llm, "stream_chat_completion", fake_stream)

    body = _chat(client, headers, "ABB 机器人实验室在哪？")
    assert body["code"] == 0
    assert "442" in body["data"]["answer"]


def test_llm_failure_returns_4001_and_keeps_record(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)

    async def broken(_messages):
        raise RuntimeError("upstream timeout")
        yield  # pragma: no cover

    monkeypatch.setattr(llm, "stream_chat_completion", broken)

    question = "ABB 机器人实验室在哪？"
    body = _chat(client, headers, question)
    assert body["code"] == 4001

    with get_session() as db:
        row = db.query(AgentChatRecord).one()
    assert row.user_message == question
    assert row.output is None
    assert question in row.input


# ---------------------------------------------------------------------------
# 会话
# ---------------------------------------------------------------------------

def test_session_is_created_automatically_with_title(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)

    question = "C1 楼的 ABB 机器人实验室在哪个房间？"
    body = _chat(client, headers, question)
    assert body["code"] == 0

    sessions = client.get("/api/v1/agent/sessions", headers=headers).json()
    items = sessions["data"]["items"]
    assert len(items) == 1
    assert items[0]["session_id"] == body["data"]["session_id"]
    assert items[0]["title"] == question[:20]
    assert items[0]["message_count"] == 1


def test_continue_existing_session_keeps_context(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)

    first = _chat(client, headers, "C1 楼的 ABB 机器人实验室在哪个房间？")
    session_id = first["data"]["session_id"]
    assert "442" in first["data"]["answer"]

    second = _chat(client, headers, "那它属于哪个学院？", session_id=session_id)
    assert second["code"] == 0
    assert second["data"]["session_id"] == session_id

    messages = client.get(
        f"/api/v1/agent/sessions/{session_id}/messages", headers=headers
    ).json()
    assert len(messages["data"]["items"]) == 2

    # 第二轮发给模型的 input 里应包含第一轮的回答
    with get_session() as db:
        row = (
            db.query(AgentChatRecord)
            .filter(AgentChatRecord.session_id == session_id)
            .order_by(AgentChatRecord.id.desc())
            .first()
        )
    assert "442" in row.input


def test_unknown_or_foreign_session_returns_1004(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)

    assert _chat(client, headers, "问题", session_id="S-NOT-EXIST")["code"] == 1004

    session_id = _chat(client, headers, "ABB 机器人实验室在哪？")["data"]["session_id"]
    viewer_headers = _auth_headers(client, username="222608854005")
    assert _chat(client, viewer_headers, "偷看", session_id=session_id)["code"] == 1004
    assert (
        client.get(
            f"/api/v1/agent/sessions/{session_id}/messages", headers=viewer_headers
        ).json()["code"]
        == 1004
    )


def test_sessions_are_user_scoped_and_sorted(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)

    first = _chat(client, headers, "第一个问题")["data"]["session_id"]
    time.sleep(0.02)
    second = _chat(client, headers, "第二个问题")["data"]["session_id"]

    items = client.get("/api/v1/agent/sessions", headers=headers).json()["data"]["items"]
    assert [item["session_id"] for item in items] == [second, first]

    viewer_headers = _auth_headers(client, username="222608854005")
    viewer_items = client.get(
        "/api/v1/agent/sessions", headers=viewer_headers
    ).json()["data"]["items"]
    assert viewer_items == []


def test_messages_pagination(client, headers):
    user = {"user_id": "u-001", "username": "admin", "role": "admin"}
    session_id = store.create_session(user["user_id"], "分页测试")
    for i in range(25):
        record_id = store.save_record(user, session_id, f"问题{i}", f"[user]问题{i}")
        store.set_output(record_id, f"回答{i}")

    body = client.get(
        f"/api/v1/agent/sessions/{session_id}/messages?limit=20", headers=headers
    ).json()
    items = body["data"]["items"]
    assert len(items) == 20
    assert items[-1]["user_message"] == "问题24"
    assert body["data"]["has_more"] is True

    older = client.get(
        f"/api/v1/agent/sessions/{session_id}/messages?limit=20&before_id={items[0]['id']}",
        headers=headers,
    ).json()
    older_items = older["data"]["items"]
    assert len(older_items) == 5
    assert older_items[0]["user_message"] == "问题0"
    assert older["data"]["has_more"] is False


# ---------------------------------------------------------------------------
# 流式
# ---------------------------------------------------------------------------

def test_stream_fallback_creates_session_and_saves(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)

    events = _stream(client, headers, "C1 楼的 ABB 机器人实验室在哪个房间？")
    assert events[0][0] == "start"
    assert events[0][1]["id"]
    assert events[1][0] == "token"
    assert "442" in events[1][1]["text"]

    done = events[-1]
    assert done[0] == "done"
    assert done[1]["session_id"].startswith("S-")
    assert done[1]["id"]

    with get_session() as db:
        row = db.query(AgentChatRecord).one()
    assert row.output and "442" in row.output


def test_stream_model_tokens(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)

    async def fake_stream(_messages):
        yield "ABB "
        yield "442"

    monkeypatch.setattr(llm, "stream_chat_completion", fake_stream)

    events = _stream(client, headers, "ABB 机器人实验室在哪？")
    tokens = "".join(data["text"] for name, data in events if name == "token")
    assert tokens == "ABB 442"
    assert events[-1][0] == "done"


def test_stream_requires_login(client):
    resp = client.post(
        "/api/v1/agent/chat/stream",
        json={"question": "ABB 机器人实验室在哪？"},
    )
    assert resp.json()["code"] == 1002


def test_stream_invalid_session_returns_1004(client, headers):
    resp = client.post(
        "/api/v1/agent/chat/stream",
        json={"question": "问题", "session_id": "S-NOT-EXIST"},
        headers=headers,
    )
    assert resp.json()["code"] == 1004


# ---------------------------------------------------------------------------
# 排课意图分流
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "question",
    ["给我排下课表", "排一下课", "帮我把没排的课排上", "周三有什么课", "把操作系统排到周五5-6节", "那先把这20分选了"],
)
def test_schedule_intent_matches_colloquial_wording(question):
    """口语说法也要能命中，否则会掉到纯问答、模型手里没有排课工具。"""
    from app.agent.chat import service

    assert service.is_schedule_question(question) is True


def test_unrelated_question_is_not_schedule_intent():
    from app.agent.chat import service

    assert service.is_schedule_question("C1 楼的 ABB 机器人实验室在哪个房间？") is False


def test_schedule_question_uses_tool_loop(client, headers, monkeypatch):
    """问到课表时走工具循环，并把排课工具暴露给模型。"""
    from app.agent.chat.routes import streaming

    captured: dict = {}

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        captured["tools"] = [item["function"]["name"] for item in (tools or [])]
        yield {"event": "token", "data": {"text": "周三第 1-2 节是数据结构。"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)

    body = _chat(client, headers, "周三有什么课？")
    assert body["code"] == 0
    assert "数据结构" in body["data"]["answer"]
    assert "schedule_query" in captured["tools"]


def test_course_mention_mounts_schedule_tools(client, headers, monkeypatch):
    """「选数据结构」不带"选课/课表"关键词，靠课程名识别，仍要挂上选课工具。"""
    from app.agent.chat.routes import streaming
    from app.agent.schedule import seed

    seed.seed()
    captured: dict = {}

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        captured["tools"] = [item["function"]["name"] for item in (tools or [])]
        yield {"event": "token", "data": {"text": "已为你选上数据结构。"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)

    body = _chat(client, headers, "选数据结构")
    assert body["code"] == 0
    assert "schedule_enroll" in captured["tools"]


def test_schedule_switch_off_falls_back_to_plain_chat(client, headers, monkeypatch):
    """SCHEDULE_ENABLED=0 时，课表问题也走纯问答，不进工具循环。"""
    from app.agent.chat.routes import streaming

    monkeypatch.setenv("SCHEDULE_ENABLED", "0")
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)

    async def fail_run_turn(messages, tools=None, cancel=None, before_round=None):
        raise AssertionError("开关关闭时不应进入工具循环")
        yield  # pragma: no cover

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fail_run_turn)

    events = _stream(client, headers, "周三有什么课？")
    names = [name for name, _ in events]
    assert "tool_call" not in names
    assert names[-1] == "done"


def test_remember_request_uses_tool_and_persists_memory(client, headers, monkeypatch):
    """用户明确说记住时，模型得到 remember 工具，工具结果写入用户记忆。"""
    from app.agent.chat.routes import streaming
    from app.agent.documents import registry

    monkeypatch.setenv("MEMORY_USER_ENABLED", "1")
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)
    captured = {}

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        captured["tools"] = [item["function"]["name"] for item in (tools or [])]
        result = registry.execute("remember", {"content": "我的实验室在 C1-442"})
        yield {"event": "tool_result", "data": {"name": "remember", "result": result}}
        yield {"event": "token", "data": {"text": "好的，我会在本会话中记住。"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)

    events = _stream(client, headers, "记住：我的实验室在 C1-442")
    done = next(data for name, data in events if name == "done")
    assert "remember" in captured["tools"]

    body = client.get("/api/v1/agent/memories", headers=headers).json()
    assert body["code"] == 0
    assert body["data"]["items"][0]["content"] == "我的实验室在 C1-442"


def test_user_memory_api_can_delete_and_rejects_foreign_user(client, headers, monkeypatch):
    from app.agent import memory

    monkeypatch.setenv("MEMORY_USER_ENABLED", "1")
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    item = memory.remember_for_user("u-001", "周五前提交材料")

    viewer_headers = _auth_headers(client, username="222608854005")
    deleted = client.delete(
        f"/api/v1/agent/memories/{item['id']}", headers=viewer_headers
    ).json()
    assert deleted["code"] != 0

    deleted = client.delete(
        f"/api/v1/agent/memories/{item['id']}", headers=headers
    ).json()
    assert deleted["code"] == 0
    assert client.get("/api/v1/agent/memories", headers=headers).json()["data"]["items"] == []


def test_model_gets_memory_tool_without_remember_keyword(client, headers, monkeypatch):
    """用户没说“记住”时也提供 remember，由模型自己判断是否调用。"""
    from app.agent.chat.routes import streaming
    from app.agent.documents import registry

    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)
    monkeypatch.setenv("MEMORY_USER_ENABLED", "1")
    captured = {}

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        captured["tools"] = [item["function"]["name"] for item in (tools or [])]
        result = registry.execute(
            "remember",
            {"content": "用户的实验室在 C1-442"},
        )
        yield {"event": "tool_result", "data": {"name": "remember", "result": result}}
        yield {"event": "token", "data": {"text": "已了解你的实验室位置。"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)

    body = _chat(client, headers, "我的实验室在 C1-442")
    assert body["code"] == 0
    assert "remember" in captured["tools"]

    memories = client.get("/api/v1/agent/memories", headers=headers).json()
    assert memories["code"] == 0
    assert memories["data"]["items"][0]["content"] == "用户的实验室在 C1-442"


def test_user_memory_api_is_owner_scoped_and_can_delete(client, headers, monkeypatch):
    from app.agent import memory

    monkeypatch.setenv("MEMORY_USER_ENABLED", "1")
    item = memory.remember_for_user("u-001", "用户偏好简洁回答")
    viewer_headers = _auth_headers(client, username="222608854005")

    assert client.get("/api/v1/agent/memories", headers=viewer_headers).json()["data"]["items"] == []
    foreign = client.delete(
        f"/api/v1/agent/memories/{item['id']}", headers=viewer_headers
    ).json()
    assert foreign["code"] == 1004

    deleted = client.delete(
        f"/api/v1/agent/memories/{item['id']}", headers=headers
    ).json()
    assert deleted["code"] == 0
    assert client.get("/api/v1/agent/memories", headers=headers).json()["data"]["items"] == []


# ---------------------------------------------------------------------------
# 重命名与删除
# ---------------------------------------------------------------------------

def test_rename_session(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    session_id = _chat(client, headers, "原来的问题")["data"]["session_id"]

    body = client.patch(
        f"/api/v1/agent/sessions/{session_id}",
        json={"title": "改好的标题"},
        headers=headers,
    ).json()
    assert body["code"] == 0
    assert body["data"]["title"] == "改好的标题"

    items = client.get("/api/v1/agent/sessions", headers=headers).json()["data"]["items"]
    assert items[0]["title"] == "改好的标题"


def test_rename_requires_non_empty_title(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    session_id = _chat(client, headers, "问题")["data"]["session_id"]

    body = client.patch(
        f"/api/v1/agent/sessions/{session_id}",
        json={"title": "   "},
        headers=headers,
    ).json()
    assert body["code"] == 1001


def test_rename_foreign_session_returns_1004(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    session_id = _chat(client, headers, "问题")["data"]["session_id"]

    viewer_headers = _auth_headers(client, username="222608854005")
    body = client.patch(
        f"/api/v1/agent/sessions/{session_id}",
        json={"title": "偷改"},
        headers=viewer_headers,
    ).json()
    assert body["code"] == 1004


def test_update_session_requires_a_field(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    session_id = _chat(client, headers, "问题")["data"]["session_id"]

    body = client.patch(
        f"/api/v1/agent/sessions/{session_id}", json={}, headers=headers
    ).json()
    assert body["code"] == 1001


def test_pin_session_moves_to_top(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)

    first = _chat(client, headers, "第一个问题")["data"]["session_id"]
    time.sleep(0.02)
    second = _chat(client, headers, "第二个问题")["data"]["session_id"]

    items = client.get("/api/v1/agent/sessions", headers=headers).json()["data"]["items"]
    assert items[0]["session_id"] == second
    assert items[0]["pinned"] is False

    body = client.patch(
        f"/api/v1/agent/sessions/{first}",
        json={"pinned": True},
        headers=headers,
    ).json()
    assert body["code"] == 0
    assert body["data"]["pinned"] is True

    items = client.get("/api/v1/agent/sessions", headers=headers).json()["data"]["items"]
    assert items[0]["session_id"] == first
    assert items[0]["pinned"] is True

    client.patch(
        f"/api/v1/agent/sessions/{first}",
        json={"pinned": False},
        headers=headers,
    )
    items = client.get("/api/v1/agent/sessions", headers=headers).json()["data"]["items"]
    assert items[0]["session_id"] == second


def test_pin_foreign_session_returns_1004(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    session_id = _chat(client, headers, "问题")["data"]["session_id"]

    viewer_headers = _auth_headers(client, username="222608854005")
    body = client.patch(
        f"/api/v1/agent/sessions/{session_id}",
        json={"pinned": True},
        headers=viewer_headers,
    ).json()
    assert body["code"] == 1004


def test_delete_session_removes_messages(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    first = _chat(client, headers, "第一个问题")
    session_id = first["data"]["session_id"]
    _chat(client, headers, "第二个问题", session_id=session_id)

    body = client.delete(f"/api/v1/agent/sessions/{session_id}", headers=headers).json()
    assert body["code"] == 0

    items = client.get("/api/v1/agent/sessions", headers=headers).json()["data"]["items"]
    assert items == []

    messages = client.get(
        f"/api/v1/agent/sessions/{session_id}/messages", headers=headers
    ).json()
    assert messages["code"] == 1004

    with get_session() as db:
        assert db.query(AgentChatRecord).count() == 0


def test_delete_foreign_session_returns_1004(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    session_id = _chat(client, headers, "问题")["data"]["session_id"]

    viewer_headers = _auth_headers(client, username="222608854005")
    body = client.delete(
        f"/api/v1/agent/sessions/{session_id}", headers=viewer_headers
    ).json()
    assert body["code"] == 1004


def test_session_management_requires_login(client):
    assert (
        client.patch("/api/v1/agent/sessions/S-1", json={"title": "x"}).json()["code"]
        == 1002
    )
    assert client.delete("/api/v1/agent/sessions/S-1").json()["code"] == 1002

