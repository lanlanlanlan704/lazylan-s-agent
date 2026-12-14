# Agentic RAG 工具挂载、思考过程透传、引用归因过滤与过程持久化测试。

import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app.agent import knowledge, llm
from app.agent import search as web_search
from app.agent.chat import store
from app.agent.chat.models import AgentChatRecord
from app.agent.chat.routes import streaming
from app.agent.documents import registry
from app.database import dispose_engines, get_session, init_db
from app.main import app


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    dispose_engines()
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "0")
    monkeypatch.setenv("MEMORY_USER_ENABLED", "0")
    monkeypatch.setenv("KNOWLEDGE_TOOL_ENABLED", "1")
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


@pytest.fixture
def headers(client):
    return _headers(client)


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        event = None
        data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if event:
            events.append((event, data or {}))
    return events


def test_knowledge_tool_mode_skips_presearch_and_mounts_tool(client, headers, monkeypatch):
    """开启 KNOWLEDGE_TOOL_ENABLED 且 LLM 已配置时，不在 prepare_turn 盲搜知识库。"""
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)
    presearch_calls = []
    monkeypatch.setattr(knowledge, "search", lambda *a, **kw: presearch_calls.append(a) or [])

    captured = {}

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        captured["tools"] = [t["function"]["name"] for t in (tools or [])]
        yield {"event": "token", "data": {"text": "你好！请问有什么可以帮你？"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)

    resp = client.post("/api/v1/agent/chat/stream", json={"question": "你好"}, headers=headers)
    events = _parse_sse(resp.text)
    done = next(data for name, data in events if name == "done")

    assert presearch_calls == []
    assert "search_knowledge" in captured["tools"]
    assert done["sources"] == []


def test_citation_tag_filters_sources_and_strips_from_output(client, headers, monkeypatch):
    """只把模型实际引用的条目留在 done.sources，[[CITE:...]] 标记不出现在正文中。"""
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)
    monkeypatch.setattr(
        knowledge,
        "search",
        lambda *a, **kw: [
            {"doc_id": "doc-001", "title": "楼宇代码", "content": "C1 442", "score": 0.9},
            {"doc_id": "doc-003", "title": "无关文档", "content": "招生分数", "score": 0.4},
        ],
    )

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        yield {"event": "thinking", "data": {"text": "先检索一下实验室位置。"}}
        yield {"event": "tool_call", "data": {"id": "c1", "name": "search_knowledge", "arguments": '{"query":"ABB"}'}}
        res = registry.execute("search_knowledge", {"query": "ABB"})
        yield {"event": "tool_result", "data": {"id": "c1", "name": "search_knowledge", "ok": res["ok"], "summary": "命中 2 篇"}}
        yield {"event": "token", "data": {"text": "ABB 实验室在 C1-442。"}}
        yield {"event": "token", "data": {"text": "\n[[CITE:K1]]"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)

    resp = client.post("/api/v1/agent/chat/stream", json={"question": "ABB 实验室在哪？"}, headers=headers)
    events = _parse_sse(resp.text)
    tokens = "".join(data["text"] for name, data in events if name == "token")
    thinking = "".join(data["text"] for name, data in events if name == "thinking")
    done = next(data for name, data in events if name == "done")

    assert "CITE" not in tokens
    assert "C1-442" in tokens
    assert thinking == "先检索一下实验室位置。"
    assert [s["doc_id"] for s in done["sources"]] == ["doc-001"]
    assert done["thinking"] == "先检索一下实验室位置。"
    assert len(done["tools"]) == 1
    assert done["tools"][0]["name"] == "search_knowledge"

    # 刷新页面后读取历史消息也能拿回 thinking / tools / sources
    msgs = client.get(
        f"/api/v1/agent/sessions/{done['session_id']}/messages", headers=headers
    ).json()["data"]["items"]
    assert len(msgs) == 1
    assert "CITE" not in msgs[0]["output"]
    assert msgs[0]["thinking"] == "先检索一下实验室位置。"
    assert [s["doc_id"] for s in msgs[0]["sources"]] == ["doc-001"]
    assert msgs[0]["tools"][0]["name"] == "search_knowledge"


def test_cite_none_clears_all_candidate_sources(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)
    monkeypatch.setattr(
        knowledge,
        "search",
        lambda *a, **kw: [
            {"doc_id": "doc-003", "title": "招生分数", "content": "587", "score": 0.4},
        ],
    )

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        yield {"event": "tool_call", "data": {"id": "c1", "name": "search_knowledge", "arguments": '{"query":"食堂"}'}}
        registry.execute("search_knowledge", {"query": "食堂"})
        yield {"event": "tool_result", "data": {"id": "c1", "name": "search_knowledge", "ok": True, "summary": "命中 1 篇"}}
        yield {"event": "token", "data": {"text": "知识库里没有食堂菜价信息。[[CITE:NONE]]"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)

    resp = client.post("/api/v1/agent/chat/stream", json={"question": "食堂排骨多少钱"}, headers=headers)
    events = _parse_sse(resp.text)
    tokens = "".join(data["text"] for name, data in events if name == "token")
    done = next(data for name, data in events if name == "done")

    assert "CITE" not in tokens
    assert done["sources"] == []


def test_schedule_turn_does_not_mount_knowledge_search(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)
    monkeypatch.setattr(web_search, "is_enabled", lambda: True)
    captured = {}

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        captured["tools"] = [t["function"]["name"] for t in (tools or [])]
        yield {"event": "token", "data": {"text": "周三有数据结构课。"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)

    client.post("/api/v1/agent/chat/stream", json={"question": "周三有什么课？"}, headers=headers)
    assert "schedule_query" in captured["tools"]
    assert "search_knowledge" not in captured["tools"]
    assert "search_web" not in captured["tools"]


def test_legacy_sqlite_table_migrates_process_columns(tmp_path, monkeypatch):
    """已有旧表缺少 thinking / tools_json / sources_json 时，init_db 自动补列不丢失数据。"""
    dispose_engines()
    db_path = tmp_path / "legacy.db"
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

    items, _ = store.recent_records("S-OLD", 10)
    assert len(items) == 1
    assert items[0]["output"] == "旧回答"
    assert items[0]["thinking"] == ""
    assert items[0]["tools"] == []
    assert items[0]["sources"] == []


def test_citation_stripper_handles_fragmented_tag_and_fallback():
    from app.agent.chat.citations import CitationTagStripper, resolve_turn_sources

    stripper = CitationTagStripper()
    out = []
    for piece in ["这是答案。", "[[CI", "TE: W1, K1]", "]"]:
        out.append(stripper.feed(piece))
    out.append(stripper.flush())

    assert "".join(out) == "这是答案。"
    assert stripper.cited_refs == ["W1", "K1"]

    candidates = {
        "K1": {"ref": "K1", "doc_id": "d1", "title": "知识库文档", "low_confidence": False},
        "W1": {"ref": "W1", "title": "网页结果", "url": "https://example.com"},
        "K2": {"ref": "K2", "doc_id": "d2", "title": "低置信噪声", "low_confidence": True},
    }
    selected = resolve_turn_sources(candidates, stripper.cited_refs, "".join(out))
    assert [s["title"] for s in selected] == ["网页结果", "知识库文档"]

    # 未输出标签但回答明确拒答时，直接清空依据
    assert resolve_turn_sources(candidates, None, "知识库中没有相关信息。") == []
    # 未输出标签且非拒答时，自动过滤掉 low_confidence 噪声
    fallback = resolve_turn_sources(candidates, None, "正常回答内容。")
    assert [s["title"] for s in fallback] == ["知识库文档", "网页结果"]

