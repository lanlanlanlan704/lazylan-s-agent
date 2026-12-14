"""用户记忆：写入、注入、去重、上限、权限。会话记忆与滚动摘要已下线，不再有对应用例。"""

import pytest
from fastapi.testclient import TestClient

from app.agent import llm, memory
from app.agent.chat import service as chat_service
from app.agent.chat import store as chat_store
from app.agent.memory.models import AgentUserMemory
from app.database import dispose_engines, get_session, init_db
from app.main import app


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    dispose_engines()
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "0")
    monkeypatch.setenv("MEMORY_USER_ENABLED", "1")
    monkeypatch.setenv("MEMORY_USER_LIMIT", "20")
    monkeypatch.setenv("MEMORY_USER_MAX_LENGTH", "500")
    monkeypatch.setenv("MEMORY_USER_MAX_ITEMS", "200")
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


def test_user_memory_write_and_dedup():
    first = memory.remember_for_user("U-001", "用户的实验室在 C1-442")
    second = memory.remember_for_user("U-001", "用户的实验室在 C1-442")

    assert first["id"] == second["id"]
    with get_session() as db:
        assert db.query(AgentUserMemory).count() == 1


def test_user_memory_is_isolated_by_user():
    memory.remember_for_user("U-001", "用户的实验室在 C1-442")

    assert memory.list_user_memories("U-002") == []
    assert memory.list_user_memories("U-001")[0]["content"] == "用户的实验室在 C1-442"


def test_user_memory_rejects_sensitive_content():
    with pytest.raises(ValueError):
        memory.remember_for_user("U-001", "我的手机号是 13812345678")
    with pytest.raises(ValueError):
        memory.remember_for_user("U-001", "密码：abc123")


def test_user_memory_rejects_empty_and_too_long():
    with pytest.raises(ValueError):
        memory.remember_for_user("U-001", "   ")
    with pytest.raises(ValueError):
        memory.remember_for_user("U-001", "长" * 501)


def test_user_memory_trim_removes_oldest(monkeypatch):
    monkeypatch.setenv("MEMORY_USER_MAX_ITEMS", "3")
    for index in range(5):
        memory.remember_for_user("U-001", f"事实{index}")

    items = memory.list_user_memories("U-001", limit=10)
    assert len(items) == 3
    assert items[0]["content"] == "事实4"


def test_remember_tool_writes_user_memory(monkeypatch):
    from app.agent.documents import registry

    registry.set_current_user("U-001")
    result = registry.execute("remember", {"content": "用户的导师是王老师"})

    assert result["ok"] is True
    assert memory.list_user_memories("U-001")[0]["content"] == "用户的导师是王老师"


def test_remember_tool_rejects_when_disabled(monkeypatch):
    from app.agent.documents import registry

    monkeypatch.setenv("MEMORY_USER_ENABLED", "0")
    registry.set_current_user("U-001")
    result = registry.execute("remember", {"content": "用户的导师是王老师"})

    assert result["ok"] is False


@pytest.mark.anyio
async def test_prepare_turn_injects_user_memory(monkeypatch):
    memory.remember_for_user("U-001", "用户的实验室在 C1-442")

    class FakeKnowledge:
        @staticmethod
        def search(*args, **kwargs):
            return []

    monkeypatch.setattr(chat_service, "knowledge", FakeKnowledge())

    user = {"user_id": "U-001", "username": "小张", "role": "student"}
    turn = await chat_service.prepare_turn(user, "我的实验室在哪", None)

    system_text = "\n".join(
        item["content"] for item in turn["messages"] if item["role"] == "system"
    )
    assert "用户的实验室在 C1-442" in system_text


def test_user_memory_endpoints_scoped_to_owner(client, monkeypatch):
    headers_admin = _auth_headers(client)
    memory.remember_for_user("u-001", "admin 的偏好")

    # 管理员能看到自己的
    resp = client.get("/api/v1/agent/memories", headers=headers_admin)
    assert any(item["content"] == "admin 的偏好" for item in resp.json()["data"]["items"])

    # 删除别人的返回 404
    memory.remember_for_user("u-003", "学生的事实")
    other = memory.list_user_memories("u-003")[0]
    resp = client.delete(f"/api/v1/agent/memories/{other['id']}", headers=headers_admin)
    assert resp.json()["code"] == 1004 or resp.json()["code"] != 0
