# 回答后验核查（Grounding Check）测试：单元测试 + 流式 SSE 集成 + 落库兼容。

import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app.agent import knowledge, llm
from app.agent.chat import grounding, store
from app.agent.chat.models import AgentChatRecord
from app.agent.chat.routes import streaming
from app.agent.documents import registry
from app.database import dispose_engines, init_db
from app.main import app


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    dispose_engines()
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "0")
    monkeypatch.setenv("MEMORY_USER_ENABLED", "0")
    monkeypatch.setenv("KNOWLEDGE_TOOL_ENABLED", "1")
    monkeypatch.setenv("GROUNDING_CHECK_ENABLED", "1")
    monkeypatch.setenv("GROUNDING_APPEND_WARNING", "1")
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


def test_verify_grounding_passes_matching_evidence_and_format_variants():
    evidence = [
        "小和山校区楼宇代码\nABB 机器人实验室位于 C1 教学楼 442 房间，开放时间 8:00-22:00，专业实践报告需 8000 字以上，修业年限三年。"
    ]
    res = grounding.verify_grounding(
        "ABB 机器人实验室在 C1-442，08:00 开放，报告需 8000 字，学制 3 年。",
        evidence,
        context_texts=["ABB 实验室在哪？"],
        active=True,
    )
    assert res["status"] == "verified"
    assert res["unverified_claims"] == []
    assert res["checked_count"] >= 3


def test_verify_grounding_flags_invented_room_phone_and_score():
    evidence = ["图书馆开放时间为 8:00-22:00。"]
    res = grounding.verify_grounding(
        "图书馆在 C1-999，开放时间 8:00-22:30，咨询电话 0571-85070111，要求 95% 出勤。",
        evidence,
        context_texts=["图书馆什么时候关门？"],
        active=True,
    )
    assert res["status"] == "warn"
    assert "C1-999" in res["unverified_claims"]
    assert "22:30" in res["unverified_claims"]
    assert "0571-85070111" in res["unverified_claims"]
    assert "95%" in res["unverified_claims"]
    assert "8:00" in res["verified_claims"]


def test_verify_grounding_ignores_claims_from_user_question_and_refusals():
    # 用户自己提的 C1 999 且模型明确拒答时，不误报未核实（含“未查到”及“999 房间”写法变化）
    res = grounding.verify_grounding(
        "未查到 C1 999 房间属于哪个实验室，建议通过学校官方渠道核实。",
        [],
        context_texts=["C1 999 是什么实验室？"],
        active=True,
    )
    assert res["status"] == "skipped"
    assert res["unverified_claims"] == []


def test_verify_grounding_warns_when_tool_returned_empty_yet_model_fabricated():
    res = grounding.verify_grounding(
        "财务处报销咨询分机是 0571-88889999，在 ADM-308 办理。",
        [],
        context_texts=["财务处报销去哪问？"],
        active=True,
    )
    assert res["status"] == "warn"
    assert "0571-88889999" in res["unverified_claims"]
    assert "ADM-308" in res["unverified_claims"]


def test_stream_turn_appends_warning_and_persists_grounding(client, headers, monkeypatch):
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)
    monkeypatch.setattr(
        knowledge,
        "search",
        lambda *a, **kw: [
            {
                "doc_id": "doc-001",
                "title": "楼宇代码",
                "content": "ABB 机器人实验室位于 C1 教学楼 442 房间。",
                "score": 0.9,
            }
        ],
    )

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        yield {"event": "tool_call", "data": {"id": "c1", "name": "search_knowledge", "arguments": '{"query":"ABB"}'}}
        registry.execute("search_knowledge", {"query": "ABB"})
        yield {"event": "tool_result", "data": {"id": "c1", "name": "search_knowledge", "ok": True, "summary": "命中 1 份"}}
        # 故意编造一个原文没有的电话和错误房间号
        yield {"event": "token", "data": {"text": "ABB 实验室在 C1-445，联系电话 0571-85079999。[[CITE:K1]]"}}

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)

    resp = client.post("/api/v1/agent/chat/stream", json={"question": "ABB 实验室在哪？"}, headers=headers)
    events = _parse_sse(resp.text)
    tokens = "".join(data["text"] for name, data in events if name == "token")
    done = next(data for name, data in events if name == "done")

    assert done["grounding"]["status"] == "warn"
    assert "C1-445" in done["grounding"]["unverified_claims"]
    assert "0571-85079999" in done["grounding"]["unverified_claims"]
    assert "核查提示" in tokens

    msgs = client.get(
        f"/api/v1/agent/sessions/{done['session_id']}/messages", headers=headers
    ).json()["data"]["items"]
    assert len(msgs) == 1
    assert msgs[0]["grounding"]["status"] == "warn"
    assert "核查提示" in msgs[0]["output"]


def test_legacy_sqlite_table_migrates_grounding_column(tmp_path, monkeypatch):
    dispose_engines()
    db_path = tmp_path / "legacy_grounding.db"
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
    assert items[0]["grounding"] is None
