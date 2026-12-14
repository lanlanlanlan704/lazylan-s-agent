# 对话打断测试：活跃轮次登记、停止接口、流式取消与不落库。

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.agent.chat import active_turns
from app.agent.chat import service as chat_service
from app.agent.chat.routes import streaming
from app.database import dispose_engines, init_db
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


def _headers(client, username="admin", password="123456") -> dict:
    body = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    ).json()
    return {"Authorization": f"Bearer {body['data']['token']}"}


# ---------------------------------------------------------------- 登记表


def test_register_and_cancel_own_turn():
    active_turns.register(101, "u-001")
    try:
        assert active_turns.is_cancelled(101) is False
        assert active_turns.cancel(101, "u-001") is True
        assert active_turns.is_cancelled(101) is True
    finally:
        active_turns.unregister(101)


def test_cannot_cancel_other_or_unknown_turn():
    active_turns.register(102, "u-001")
    try:
        assert active_turns.cancel(102, "u-999") is False
        assert active_turns.is_cancelled(102) is False
    finally:
        active_turns.unregister(102)

    assert active_turns.cancel(99999, "u-001") is False


def test_unregister_clears_turn():
    active_turns.register(103, "u-001")
    active_turns.unregister(103)
    assert active_turns.is_cancelled(103) is False
    assert active_turns.cancel(103, "u-001") is False


# ---------------------------------------------------------------- 停止接口


def test_stop_endpoint_cancels_own_turn(client):
    headers = _headers(client)
    active_turns.register(201, "u-001")
    try:
        body = client.post(
            "/api/v1/agent/chat/stop", json={"turn_id": 201}, headers=headers
        ).json()
        assert body["code"] == 0
        assert body["data"]["stopped"] is True
        assert active_turns.is_cancelled(201) is True
    finally:
        active_turns.unregister(201)


def test_stop_endpoint_is_idempotent_for_foreign_turn(client):
    headers = _headers(client)
    active_turns.register(202, "u-other")
    try:
        body = client.post(
            "/api/v1/agent/chat/stop", json={"turn_id": 202}, headers=headers
        ).json()
        assert body["data"]["stopped"] is False
    finally:
        active_turns.unregister(202)


def test_stop_endpoint_requires_login(client):
    body = client.post("/api/v1/agent/chat/stop", json={"turn_id": 1}).json()
    assert body["code"] == 1002


# ---------------------------------------------------------------- 流式取消


def _turn() -> dict:
    return {
        "record_id": 301,
        "session_id": "S-TEST",
        "messages": [],
        "sources": [],
        "attachments": [],
    }


def test_stream_cancel_skips_save_and_done(monkeypatch):
    saves: list[str] = []

    async def fake_stream(_turn):
        yield "第一段"
        yield "第二段"

    monkeypatch.setattr(chat_service, "stream_answer", fake_stream)
    monkeypatch.setattr(chat_service, "save_answer", lambda turn, text: saves.append(text))

    async def run():
        events = []
        generator = streaming.stream_turn(_turn(), {"user_id": "u-001"})
        events.append(await anext(generator))       # start
        events.append(await anext(generator))       # token 第一段
        assert active_turns.cancel(301, "u-001") is True
        async for chunk in generator:
            events.append(chunk)
        return events

    events = asyncio.run(run())

    assert events[0].startswith("event: start")
    assert events[1].startswith("event: token")
    assert not any(chunk.startswith("event: done") for chunk in events)
    assert saves == []
    assert active_turns.is_cancelled(301) is False   # finally 已注销


def test_stream_normal_completion_saves_and_done(monkeypatch):
    saves: list[str] = []

    async def fake_stream(_turn):
        yield "完整"
        yield "回答"

    monkeypatch.setattr(chat_service, "stream_answer", fake_stream)
    monkeypatch.setattr(chat_service, "save_answer", lambda turn, text: saves.append(text))

    async def run():
        return [chunk async for chunk in streaming.stream_turn(_turn(), {"user_id": "u-001"})]

    events = asyncio.run(run())

    assert events[0].startswith("event: start")
    assert saves == ["完整回答"]
    assert events[-1].startswith("event: done")
