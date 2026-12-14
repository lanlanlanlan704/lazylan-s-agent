"""历史检索与跨会话：FTS 索引、四个工具、权限边界。对应开发文档 3.7。"""

import json
import time

import pytest
from fastapi.testclient import TestClient

from app.agent.chat import checkpoints, context_budget, fts, store, tools as chat_tools
from app.agent.chat.models import AgentChatRecord
from app.agent.documents import registry
from app.database import dispose_engines, get_session, init_db
from app.main import app


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    dispose_engines()
    fts.reset_for_tests()
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "0")
    init_db()
    yield
    dispose_engines()
    fts.reset_for_tests()


@pytest.fixture
def client():
    return TestClient(app)


def _auth_headers(client, username="admin", password="123456") -> dict:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    body = resp.json()
    return {"Authorization": f"Bearer {body['data']['token']}"}


def _record(session_id: str, user_id: str, question: str, answer: str) -> int:
    with get_session() as db:
        row = AgentChatRecord(
            session_id=session_id,
            user_id=user_id,
            username="小张",
            user_message=question,
            input="[]",
            output=answer,
            created_at=time.time(),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id


def _seed(session_id: str, user_id: str, question: str, answer: str) -> int:
    record_id = _record(session_id, user_id, question, answer)
    fts.index_message(user_id, session_id, record_id, question, answer)
    return record_id


def test_fts_matches_two_char_chinese_words():
    session_id = store.create_session("U-001", "实验室与组会")
    fts.index_session("U-001", session_id, "实验室与组会")
    _seed(session_id, "U-001", "我的实验室在哪", "在 C1-442")

    for word in ("报告", "实验室", "组会", "地址"):
        terms = fts.query_terms([word])
        rows = fts.search("U-001", terms)
        if word in ("实验室", "组会"):
            assert rows, f"2 字词 {word} 应命中"
        else:
            assert isinstance(rows, list)


def test_fts_is_scoped_by_user():
    session_id = store.create_session("U-001", "隐私")
    _seed(session_id, "U-001", "我的实验室在哪", "C1-442")

    assert fts.search("U-002", fts.query_terms(["实验室"])) == []


def test_index_session_does_not_touch_message_rows():
    session_id = store.create_session("U-001", "旧标题")
    _seed(session_id, "U-001", "问题一", "回答一")

    fts.index_session("U-001", session_id, "新标题")

    from app.database import get_engine
    from sqlalchemy import text

    with get_engine().begin() as conn:
        messages = conn.execute(
            text("SELECT count(*) FROM agent_chat_fts WHERE doc_type = 'message'")
        ).scalar()
        sessions = conn.execute(
            text("SELECT count(*) FROM agent_chat_fts WHERE doc_type = 'session'")
        ).scalar()
    assert messages == 1
    assert sessions == 1


def test_list_sessions_excludes_current_and_filters_days(monkeypatch):
    current = store.create_session("U-001", "当前会话")
    older = store.create_session("U-001", "上周的汇报")
    _record(older, "U-001", "汇报材料怎么写", "先列提纲")
    time.sleep(0.01)

    registry.set_current_user("U-001")
    registry.set_session(current)

    result = chat_tools.list_sessions(limit=10)
    ids = [item["session_id"] for item in result["sessions"]]

    assert current not in ids
    assert older in ids
    assert result["sessions"][0]["preview"]


def test_search_history_global_limit_and_per_session_cap(monkeypatch):
    current = store.create_session("U-001", "当前")
    session_a = store.create_session("U-001", "会话A")
    session_b = store.create_session("U-001", "会话B")
    for index in range(4):
        _seed(session_a, "U-001", f"实验室问题{index}", f"实验室回答{index}")
    _seed(session_b, "U-001", "实验室在 C2", "是的")

    registry.set_current_user("U-001")
    registry.set_session(current)

    result = chat_tools.search_history(["实验室"], scope="other", limit=10)
    hits = result["hits"]

    assert len(hits) <= 10
    per_session = {}
    for hit in hits:
        per_session[hit["session_id"]] = per_session.get(hit["session_id"], 0) + 1
    assert all(count <= 2 for count in per_session.values())


def test_search_history_current_scope(monkeypatch):
    session_id = store.create_session("U-001", "本会话")
    _seed(session_id, "U-001", "我的实验室在 C1-442", "记住了")

    registry.set_current_user("U-001")
    registry.set_session(session_id)

    result = chat_tools.search_history(["实验室"], scope="current")
    assert result["hits"]
    assert all(hit["session_id"] == session_id for hit in result["hits"])


def test_search_history_requires_keywords(monkeypatch):
    session_id = store.create_session("U-001", "本会话")
    registry.set_current_user("U-001")
    registry.set_session(session_id)

    with pytest.raises(registry.ToolError):
        chat_tools.search_history([])


def test_read_session_summary_uses_latest_checkpoint(monkeypatch):
    session_id = store.create_session("U-001", "有摘要")
    checkpoints.save("U-001", session_id, "## 核心目标\n- 完成汇报", 3, 1)

    registry.set_current_user("U-001")
    result = chat_tools.read_session_summary(session_id)

    assert "核心目标" in result["summary"]


def test_read_session_summary_without_checkpoint_returns_preview(monkeypatch):
    session_id = store.create_session("U-001", "无摘要")
    _record(session_id, "U-001", "第一问", "第一答")

    registry.set_current_user("U-001")
    result = chat_tools.read_session_summary(session_id)

    assert result["summary"] is None
    assert result["recent_turns"][0]["user_message"] == "第一问"


def test_read_session_summary_rejects_other_user(monkeypatch):
    session_id = store.create_session("U-001", "别人的")
    registry.set_current_user("U-002")

    with pytest.raises(registry.ToolError):
        chat_tools.read_session_summary(session_id)


def test_read_history_can_read_own_other_session(monkeypatch):
    current = store.create_session("U-001", "当前")
    other = store.create_session("U-001", "另一个")
    record_id = _seed(other, "U-001", "原稿全文", "回答")

    registry.set_current_user("U-001")
    registry.set_session(current)

    result = chat_tools.read_history(record_id, session_id=other)
    assert result["user_message"] == "原稿全文"
    # 不传 session_id 时默认当前会话，找不到这条记录
    with pytest.raises(registry.ToolError):
        chat_tools.read_history(record_id)


def test_read_history_rejects_other_user(monkeypatch):
    session_id = store.create_session("U-001", "别人的")
    record_id = _record(session_id, "U-001", "问题", "回答")

    registry.set_current_user("U-002")
    registry.set_session(session_id)

    with pytest.raises(registry.ToolError):
        chat_tools.read_history(record_id)


def test_context_usage_endpoint_is_stateless_and_sums(client, monkeypatch):
    headers = _auth_headers(client)
    session_id = store.create_session("u-001", "用量")
    _record(session_id, "u-001", "问题", "回答")

    resp = client.get(f"/api/v1/agent/sessions/{session_id}/context-usage", headers=headers)
    body = resp.json()

    assert body["code"] == 0
    data = body["data"]
    assert data["used_tokens"] == sum(data["breakdown"].values())
    assert data["threshold_tokens"] == min(
        int(data["window_tokens"] * 0.75), 150000
    ) or data["threshold_tokens"] == 150000


def test_context_usage_endpoint_rejects_other_user(client, monkeypatch):
    headers = _auth_headers(client)
    session_id = store.create_session("U-999", "别人的")

    resp = client.get(f"/api/v1/agent/sessions/{session_id}/context-usage", headers=headers)
    assert resp.json()["code"] == 1004


def test_context_usage_reflects_real_request_snapshot():
    """用量应来自最近一次真实发送的 messages，而不是估算系统开销。"""
    from app.agent.chat import usage as usage_service

    usage_service.reset_for_tests()
    session_id = store.create_session("u-001", "用量快照")
    snapshot = [
        {"role": "system", "content": "你是助手" * 50},
        {"role": "user", "content": context_budget.SUMMARY_MARK + " - cp-1]\n热摘要正文"},
        {"role": "assistant", "content": "好"},
        {"role": "user", "content": "当前问题：实验室在哪"},
    ]
    with get_session() as db:
        from app.agent.chat.models import AgentChatRecord
        import time as _t

        db.add(
            AgentChatRecord(
                session_id=session_id,
                user_id="u-001",
                username="小张",
                user_message="当前问题：实验室在哪",
                input=json.dumps(snapshot, ensure_ascii=False),
                output=None,  # 进行中的轮次也要计入
                created_at=_t.time(),
            )
        )
        db.commit()

    data = usage_service.usage(session_id)
    assert data["breakdown"]["summary"] > 0
    assert data["breakdown"]["history"] > 0
    assert data["breakdown"]["system_and_tools"] > 0
    assert data["used_tokens"] == sum(data["breakdown"].values())


def test_context_usage_counts_finished_answer_in_history():
    """最新一轮的模型回答必须计入原文：下一轮请求会把它重新发出去。"""
    from app.agent.chat import usage as usage_service

    usage_service.reset_for_tests()
    session_id = store.create_session("u-001", "回答计入")
    answer = "这是一段比较长的回答。" * 40
    _seed(session_id, "u-001", "问题", answer)

    data = usage_service.usage(session_id)
    # 原文应包含问题与回答，远大于只有问题几个字的量级
    assert data["breakdown"]["history"] > len(answer) // 2
    assert data["used_tokens"] == sum(data["breakdown"].values())
