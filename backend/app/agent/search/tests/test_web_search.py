# 联网搜索测试：搜索结果解析 + 对话集成（知识库未命中时触发）。

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app.agent import llm
from app.agent import search as web_search
from app.agent.chat.models import AgentChatRecord
from app.agent.search import service as search_service
from app.database import dispose_engines, get_session, init_db
from app.main import app


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "0")
    init_db()
    yield
    dispose_engines()


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def headers(client):
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "123456"},
    )
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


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


def _chat(client, headers, question: str) -> dict:
    """调用流式接口并把事件拼成统一结构。"""
    resp = client.post(
        "/api/v1/agent/chat/stream", json={"question": question}, headers=headers
    )
    assert resp.status_code == 200

    if "application/json" in (resp.headers.get("content-type") or ""):
        return resp.json()

    events = _parse_sse(resp.text)
    answer = "".join(data.get("text", "") for name, data in events if name == "token")
    done = next((data for name, data in events if name == "done"), {})
    return {
        "code": 0,
        "message": "ok",
        "data": {
            "answer": answer,
            "sources": done.get("sources", []),
            "session_id": done.get("session_id"),
        },
    }


# ---------------------------------------------------------------------------
# 对话集成
# ---------------------------------------------------------------------------

def test_knowledge_hit_does_not_trigger_search(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    monkeypatch.setattr(web_search, "is_enabled", lambda: True)

    calls = []

    async def fake_search(*args, **kwargs):
        calls.append(args)
        return []

    monkeypatch.setattr(web_search, "search_web", fake_search)

    body = _chat(client, headers, "C1 楼的 ABB 机器人实验室在哪个房间？")
    assert body["code"] == 0
    assert calls == []


def test_knowledge_miss_uses_search(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    monkeypatch.setattr(web_search, "is_enabled", lambda: True)

    async def fake_search(query, original_question=None):
        return [
            {
                "title": "示例大学食堂·测试网页",
                "url": "https://example.com/school",
                "summary": "这是联网搜索返回的摘要",
                "snippet": "短摘要",
                "score": 2.5,
            }
        ]

    monkeypatch.setattr(web_search, "search_web", fake_search)

    body = _chat(client, headers, "明天食堂的糖醋排骨多少钱？")
    assert body["code"] == 0

    urls = [item.get("url") for item in body["data"]["sources"]]
    assert "https://example.com/school" in urls

    with get_session() as db:
        row = db.query(AgentChatRecord).one()
    assert "这是联网搜索返回的摘要" in row.input


def test_irrelevant_search_results_are_dropped(client, headers, monkeypatch):
    """联网结果与本校无关时（如外地图书馆），既不进依据也不进模型输入。"""
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    monkeypatch.setattr(web_search, "is_enabled", lambda: True)

    async def fake_search(query, original_question=None):
        return [
            {
                "title": "宁波图书馆开放时间",
                "url": "https://ningbo.example.com/hours",
                "summary": "宁波图书馆周一闭馆",
                "snippet": "周一闭馆",
                "score": 2.5,
            },
            {
                "title": "北京图书馆",
                "url": "https://bj.example.com",
                "summary": "北京图书馆开放时间",
                "snippet": "",
                "score": 2.0,
            },
        ]

    monkeypatch.setattr(web_search, "search_web", fake_search)

    body = _chat(client, headers, "图书馆几点关门？")
    assert body["code"] == 0

    urls = [item.get("url") for item in body["data"]["sources"] if item.get("url")]
    assert urls == []
    with get_session() as db:
        row = db.query(AgentChatRecord).one()
    assert "宁波图书馆" not in row.input
    assert "北京图书馆" not in row.input


def test_search_failure_falls_back(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    monkeypatch.setattr(web_search, "is_enabled", lambda: True)

    async def broken(*args, **kwargs):
        raise RuntimeError("search down")

    monkeypatch.setattr(web_search, "search_web", broken)

    body = _chat(client, headers, "明天食堂的糖醋排骨多少钱？")
    assert body["code"] == 0
    assert body["data"]["sources"] == []


def test_search_disabled_does_not_call(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    monkeypatch.setattr(web_search, "is_enabled", lambda: False)

    calls = []

    async def fake_search(*args, **kwargs):
        calls.append(args)
        return []

    monkeypatch.setattr(web_search, "search_web", fake_search)

    body = _chat(client, headers, "明天食堂的糖醋排骨多少钱？")
    assert body["code"] == 0
    assert calls == []


# ---------------------------------------------------------------------------
# 搜索结果解析
# ---------------------------------------------------------------------------

class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeAsyncClient:
    def __init__(self, payload=None, error=None):
        self.payload = payload or {"results": []}
        self.error = error

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, *args, **kwargs):
        if self.error is not None:
            raise self.error
        return FakeResponse(self.payload)


def _patch_client(monkeypatch, payload=None, error=None):
    monkeypatch.setattr(
        search_service.httpx,
        "AsyncClient",
        lambda *args, **kwargs: FakeAsyncClient(payload, error),
    )


def test_search_web_sorts_by_score_and_maps_fields(monkeypatch):
    _patch_client(
        monkeypatch,
        payload={
            "results": [
                {"title": "低分", "url": "https://a.com", "summary": "A", "rerank_score": 1.0},
                {"title": "高分", "url": "https://b.com", "summary": "B", "rerank_score": 2.8},
            ]
        },
    )

    items = asyncio.run(search_service.search_web("测试"))

    assert [item["title"] for item in items] == ["高分", "低分"]
    assert items[0]["url"] == "https://b.com"
    assert items[0]["summary"] == "B"


def test_search_web_skips_results_without_url(monkeypatch):
    _patch_client(
        monkeypatch,
        payload={
            "results": [
                {"title": "无链接", "url": "", "summary": "X"},
                {"title": "有链接", "url": "https://ok.com", "summary": "Y"},
            ]
        },
    )

    items = asyncio.run(search_service.search_web("测试"))
    assert [item["title"] for item in items] == ["有链接"]


def test_search_web_returns_empty_on_error(monkeypatch):
    _patch_client(monkeypatch, error=RuntimeError("network down"))
    assert asyncio.run(search_service.search_web("测试")) == []


def test_search_web_returns_empty_when_no_results(monkeypatch):
    _patch_client(monkeypatch, payload={"results": []})
    assert asyncio.run(search_service.search_web("测试")) == []
