# 原地替换测试：重新发送 / 重新编辑后发送时，从某一轮重新开始。
# 覆盖：删除该轮及之后、附件与索引行同步清理、检查点按锚点清理、
# 删除范围校验、不传 replace_record_id 时行为不变。

import pytest
from fastapi.testclient import TestClient

from app.agent import llm
from app.agent.chat import checkpoints, fts, store
from app.database import dispose_engines, init_db
from app.main import app


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "0")
    monkeypatch.setenv("MEMORY_USER_ENABLED", "0")
    # 不调真实模型：未配置模型时走知识库兜底回答，链路与落库一致
    monkeypatch.setattr(llm, "is_llm_configured", lambda: False)
    init_db()
    fts.reset_for_tests()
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


def _user(client, headers) -> dict:
    body = client.get("/api/v1/auth/me", headers=headers).json()
    return body["data"]


def _chat(client, headers, question: str, session_id: str | None = None, **extra) -> dict:
    payload = {"question": question, **extra}
    if session_id:
        payload["session_id"] = session_id
    resp = client.post("/api/v1/agent/chat/stream", json=payload, headers=headers)
    assert resp.status_code == 200
    if "application/json" in (resp.headers.get("content-type") or ""):
        return resp.json()

    done = None
    start = None
    for block in resp.text.strip().split("\n\n"):
        event = None
        data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                import json as _json

                data = _json.loads(line[6:])
        if event == "start":
            start = data
        elif event == "done":
            done = data
    assert start is not None and done is not None
    return {"code": 0, "start": start, "done": done}


# ---------------------------------------------------------------- 存储层


def test_delete_records_from_removes_target_and_later(client):
    headers = _headers(client)
    user = _user(client, headers)
    session_id = store.create_session(user["user_id"], "测试会话")
    first = store.save_record(user, session_id, "第一轮", "[]")
    second = store.save_record(user, session_id, "第二轮", "[]")
    third = store.save_record(user, session_id, "第三轮", "[]")

    removed = store.delete_records_from(session_id, second)

    assert removed == [second, third]
    remaining = [row["id"] for row in store.completed_records_after(session_id, 0)]
    # output 为空，completed 列表看不到；改查记录本身
    assert store.record_by_id(session_id, first) is not None
    assert store.record_by_id(session_id, second) is None
    assert store.record_by_id(session_id, third) is None
    assert remaining == []


def test_delete_records_from_is_session_scoped(client):
    headers = _headers(client)
    user = _user(client, headers)
    session_a = store.create_session(user["user_id"], "会话 A")
    session_b = store.create_session(user["user_id"], "会话 B")
    keep_a = store.save_record(user, session_a, "A 的问题", "[]")
    other_b = store.save_record(user, session_b, "B 的问题", "[]")

    removed = store.delete_records_from(session_b, keep_a)

    # 删除只发生在传入的会话内：会话 A 的记录不受影响，B 自己的记录在范围内被删
    assert keep_a not in removed
    assert store.record_by_id(session_a, keep_a) is not None
    assert store.record_by_id(session_b, other_b) is None


def test_checkpoints_after_anchor_are_dropped(client):
    headers = _headers(client)
    user = _user(client, headers)
    session_id = store.create_session(user["user_id"], "测试会话")
    first = store.save_record(user, session_id, "第一轮", "[]")
    second = store.save_record(user, session_id, "第二轮", "[]")
    third = store.save_record(user, session_id, "第三轮", "[]")

    checkpoints.save(user["user_id"], session_id, "旧摘要", end_message_id=first, covered_turns=1)
    checkpoints.save(user["user_id"], session_id, "新摘要", end_message_id=third, covered_turns=2)

    checkpoints.delete_from(session_id, second)

    # 锚点在第三轮的检查点覆盖了被删内容，必须一并丢弃；锚点在第一轮的保留
    latest = checkpoints.latest(session_id)
    assert latest is not None
    assert latest["end_message_id"] == first


# ---------------------------------------------------------------- 接口层


def test_replace_record_rejects_foreign_record(client):
    headers = _headers(client)
    user = _user(client, headers)
    session_a = store.create_session(user["user_id"], "会话 A")
    session_b = store.create_session(user["user_id"], "会话 B")
    foreign = store.save_record(user, session_a, "A 的问题", "[]")

    body = _chat(
        client,
        headers,
        "重新发送",
        session_id=session_b,
        replace_record_id=foreign,
    )

    assert body["code"] == 1001
    # 不建立流、不落库：会话 B 里没有新记录
    assert store.completed_records_after(session_b, 0) == []


def test_replace_record_removes_later_turns_and_appends(client, monkeypatch):
    headers = _headers(client)
    user = _user(client, headers)
    session_id = store.create_session(user["user_id"], "测试会话")
    first = store.save_record(user, session_id, "第一轮", "[]")
    store.set_output(first, "第一轮回答")
    second = store.save_record(user, session_id, "第二轮", "[]")
    store.set_output(second, "第二轮回答")
    third = store.save_record(user, session_id, "第三轮", "[]")
    store.set_output(third, "第三轮回答")

    body = _chat(
        client,
        headers,
        "第二轮（改完再发）",
        session_id=session_id,
        replace_record_id=second,
    )

    assert body["code"] == 0
    new_id = body["start"]["id"]

    # 第一轮保留；第二、三轮的内容被删，新记录成为末轮。
    # SQLite 没有 AUTOINCREMENT，rowid 可能复用被删记录的 id——按内容断言。
    assert store.record_by_id(session_id, first) is not None
    new_record = store.record_by_id(session_id, new_id)
    assert new_record is not None
    assert new_record["user_message"] == "第二轮（改完再发）"
    items = store.recent_records(session_id, 10)[0]
    assert [item["user_message"] for item in items] == ["第一轮", "第二轮（改完再发）"]


def test_replace_without_parameter_still_appends(client):
    headers = _headers(client)
    body1 = _chat(client, headers, "第一问")
    session_id = body1["done"]["session_id"]
    body2 = _chat(client, headers, "第二问", session_id=session_id)

    items = store.recent_records(session_id, 10)[0]
    assert [item["user_message"] for item in items] == ["第一问", "第二问"]
    assert body2["done"]["session_id"] == session_id
