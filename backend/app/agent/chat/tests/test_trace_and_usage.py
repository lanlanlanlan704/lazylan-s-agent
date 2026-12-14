# 真实 Token 用量、全链路 trace 落库与端到端评测测试。
# 覆盖：流式尾包 usage（choices=[]）、非流式 usage、多轮工具循环累加、
# TurnTracer 字段、trace_json 落库与老库迁移、历史消息 trace 回读、
# GET /trace/summary 聚合与权限、context-usage 新字段、eval_e2e 打分与汇总。

import asyncio
import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app.agent import llm
from app.agent.chat import store, trace
from app.agent.chat import usage as usage_service
from app.agent.chat.eval_e2e import evaluate_e2e, load_cases, score_case
from app.agent.chat.routes import streaming
from app.agent.chat.trace import TurnTracer
from app.agent.documents import loop
from app.agent.documents.stream import iter_stream_events, parse_completion_full
from app.agent.llm.client import iter_sse_events, parse_sse_usage
from app.database import dispose_engines, init_db
from app.main import app

ADMIN = {"user_id": "u-001", "username": "admin", "role": "admin"}
VIEWER = {"user_id": "u-003", "username": "222608854005", "role": "student"}


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    dispose_engines()
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "0")
    init_db()
    usage_service.reset_for_tests()
    yield
    usage_service.reset_for_tests()
    dispose_engines()


@pytest.fixture
def client():
    return TestClient(app)


def _headers(client, username="admin", password="123456") -> dict:
    body = client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    ).json()
    return {"Authorization": f"Bearer {body['data']['token']}"}


def _trace(**overrides) -> dict:
    base = {
        "ttft_ms": 120.0,
        "duration_ms": 900.0,
        "llm_rounds": 2,
        "retrieval_ms": 30.0,
        "tool_spans": [{"name": "search_knowledge", "ok": True, "ms": 40.0}],
        "prompt_tokens": 800,
        "completion_tokens": 120,
        "total_tokens": 920,
        "usage_source": "api",
    }
    base.update(overrides)
    return base


def _saved_record(user: dict, session_id: str, question: str, answer: str, trace_data: dict) -> int:
    """直接写一条带 trace 的完整记录，绕开模型调用。"""
    record_id = store.save_record(user, session_id, question, "[]")
    store.set_output(record_id, answer, trace=trace_data)
    return record_id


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


# ---------------------------------------------------------------- 流式尾包 usage


def _run(coro):
    return asyncio.run(coro)


async def _lines(*chunks):
    for chunk in chunks:
        yield chunk


def test_stream_tail_packet_with_empty_choices_carries_usage():
    """include_usage 的用量包 choices 恒为 []，必须在 choices 判空之前读出来。"""
    chunks = [
        'data: {"choices":[{"delta":{"content":"答案"}}]}',
        'data: {"choices":[],"usage":{"prompt_tokens":641,"completion_tokens":39,"total_tokens":680}}',
        "data: [DONE]",
    ]

    async def collect():
        events = [event async for event in iter_stream_events(_lines(*chunks))]
        return events

    events = _run(collect())
    end = events[-1]

    assert end["type"] == "end"
    assert end["text"] == "答案"
    assert end["usage"] == {
        "prompt_tokens": 641,
        "completion_tokens": 39,
        "total_tokens": 680,
    }


def test_llm_sse_events_respect_include_usage_switch():
    chunks = [
        'data: {"choices":[{"delta":{"content":"好"}}]}',
        'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":5,"total_tokens":15}}',
        "data: [DONE]",
    ]

    async def collect(include_usage):
        return [event async for event in iter_sse_events(_lines(*chunks), include_usage=include_usage)]

    with_usage = _run(collect(True))
    without_usage = _run(collect(False))

    assert [e["type"] for e in with_usage] == ["text", "usage"]
    assert with_usage[1]["usage"]["total_tokens"] == 15
    assert [e["type"] for e in without_usage] == ["text"]


def test_parse_sse_usage_returns_last_packet():
    chunks = [
        'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":5,"total_tokens":15}}',
        'data: {"choices":[],"usage":{"prompt_tokens":20,"completion_tokens":7,"total_tokens":27}}',
        "data: [DONE]",
    ]

    usage = _run(parse_sse_usage(_lines(*chunks)))

    assert usage["total_tokens"] == 27


def test_nonstream_completion_parses_usage():
    body = {
        "choices": [{"message": {"content": "改好了"}}],
        "usage": {"prompt_tokens": "300", "completion_tokens": 40, "total_tokens": 340},
    }

    text, thinking, calls, usage = parse_completion_full(body)

    assert text == "改好了"
    assert calls == []
    assert usage == {"prompt_tokens": 300, "completion_tokens": 40, "total_tokens": 340}


def test_normalize_usage_rejects_invalid_or_empty():
    assert llm.normalize_usage(None) is None
    assert llm.normalize_usage("100") is None
    assert llm.normalize_usage({"prompt_tokens": 0, "completion_tokens": 0}) is None
    # total 缺失时用 prompt + completion 兜底
    assert llm.normalize_usage({"prompt_tokens": 3, "completion_tokens": 4})["total_tokens"] == 7
    # 非法字符串按 0 处理，不是直接炸掉
    assert llm.normalize_usage({"prompt_tokens": "abc", "completion_tokens": 5}) == {
        "prompt_tokens": 0,
        "completion_tokens": 5,
        "total_tokens": 5,
    }


# ---------------------------------------------------------------- 多轮工具循环累加


def _patch_rounds(monkeypatch, rounds: list[list[dict]]) -> None:
    remaining = list(rounds)

    async def fake_round(messages, tools, **kwargs):
        for event in remaining.pop(0):
            yield event

    monkeypatch.setattr(loop, "_round", fake_round)


def test_tool_loop_usage_sums_each_round(monkeypatch):
    call_round = [
        {
            "event": "__end",
            "data": {
                "text": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "list_documents", "arguments": "{}"},
                    }
                ],
                "usage": {"prompt_tokens": 500, "completion_tokens": 20, "total_tokens": 520},
            },
        }
    ]
    answer_round = [
        {"event": "token", "data": {"text": "好了"}},
        {
            "event": "__end",
            "data": {
                "text": "好了",
                "tool_calls": [],
                "usage": {"prompt_tokens": 600, "completion_tokens": 30, "total_tokens": 630},
            },
        },
    ]
    _patch_rounds(monkeypatch, [call_round, answer_round])

    async def collect():
        return [event async for event in loop.run_turn([{"role": "user", "content": "看下文件"}])]

    events = _run(collect())
    usage_event = next(event for event in events if event["event"] == "usage")

    assert usage_event["data"] == {
        "prompt_tokens": 1100,
        "completion_tokens": 50,
        "total_tokens": 1150,
        "llm_rounds": 2,
        "source": "api",
        # 第一轮（带完整历史发送的那一轮）的真实 prompt，供上下文用量做锚点
        "first_prompt_tokens": 500,
    }
    assert events[-1]["event"] == "done"


def test_tool_loop_marks_estimated_without_usage(monkeypatch):
    _patch_rounds(
        monkeypatch,
        [[{"event": "__end", "data": {"text": "直接回答", "tool_calls": []}}]],
    )

    async def collect():
        return [event async for event in loop.run_turn([{"role": "user", "content": "hi"}])]

    usage_event = next(
        event for event in _run(collect()) if event["event"] == "usage"
    )
    assert usage_event["data"]["source"] == "estimated"
    assert usage_event["data"]["total_tokens"] == 0
    assert usage_event["data"]["llm_rounds"] == 1


# ---------------------------------------------------------------- TurnTracer


def test_tracer_measures_ttft_and_duration():
    tracer = TurnTracer("S-1", 1).start()
    time.sleep(0.005)
    tracer.mark_first_token()
    time.sleep(0.005)
    result = tracer.finish()

    assert result["ttft_ms"] is not None
    assert result["ttft_ms"] >= 0
    assert result["duration_ms"] >= result["ttft_ms"]
    # 重复调用返回同一份结果（不会越跑越长）
    assert tracer.finish()["duration_ms"] == result["duration_ms"]


def test_tracer_without_start_returns_zero_duration_and_no_ttft():
    result = TurnTracer("S-1").finish()

    assert result["ttft_ms"] is None
    assert result["duration_ms"] == 0.0


def test_tracer_records_tool_spans_and_rounds():
    tracer = TurnTracer("S-1").start()
    tracer.tool_started("c1", "search_knowledge")
    tracer.tool_finished("c1", "search_knowledge", True)
    # 没配对上开始的结束事件也不应崩掉，毫秒记 0
    tracer.tool_finished("c-unknown", "search_web", False)
    tracer.add_usage({"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}, source="api")
    tracer.add_usage(None, rounds=1)
    tracer.set_retrieval_ms(12.345)

    result = tracer.finish()

    assert result["llm_rounds"] == 2
    assert result["retrieval_ms"] == 12.3
    assert [span["name"] for span in result["tool_spans"]] == ["search_knowledge", "search_web"]
    assert result["tool_spans"][0]["ok"] is True
    assert result["tool_spans"][1]["ok"] is False
    assert result["tool_spans"][1]["ms"] == 0.0
    assert result["usage_source"] == "api"
    assert (result["prompt_tokens"], result["completion_tokens"], result["total_tokens"]) == (
        100,
        10,
        110,
    )


def test_tracer_api_usage_sums_and_estimated_fallback():
    tracer = TurnTracer("S-1").start()
    tracer.add_usage({"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}, source="api")
    tracer.add_usage({"prompt_tokens": 20, "completion_tokens": 3, "total_tokens": 23}, source="api")
    tracer.set_estimated_tokens(999, 999)

    result = tracer.finish()

    assert result["usage_source"] == "api"
    assert result["total_tokens"] == 35
    # 有真实用量时估算值不参与汇总
    assert result["prompt_tokens"] == 30

    fallback = TurnTracer("S-2").start()
    fallback.add_usage(None)
    fallback.set_estimated_tokens(700, 80)
    estimated = fallback.finish()

    assert estimated["usage_source"] == "estimated"
    assert estimated["total_tokens"] == 780


def test_percentile_nearest_rank():
    assert trace.percentile([], 0.95) == 0.0
    assert trace.percentile([10], 0.95) == 10.0
    assert trace.percentile([1, 2, 3, 4, 5], 0.95) == 5.0
    assert trace.percentile([1, 2, 3, 4, 5], 0.0) == 1.0


# ---------------------------------------------------------------- 流式一轮的 trace


def _turn(**overrides) -> dict:
    turn = {
        "record_id": 501,
        "session_id": "S-TRACE",
        "messages": [{"role": "user", "content": "C1 442 是什么实验室"}],
        "sources": [],
        "attachments": [],
        "retrieval_ms": 42.5,
    }
    turn.update(overrides)
    return turn


def _run_stream(monkeypatch, turn, fake_run_turn):
    from app.agent.chat import service as chat_service

    monkeypatch.setattr(streaming.tool_loop, "run_turn", fake_run_turn)
    saved: list[dict] = []
    monkeypatch.setattr(
        chat_service,
        "save_answer",
        lambda turn, answer: saved.append({"answer": answer, "trace": turn.get("trace")}),
    )

    async def collect():
        return [
            chunk
            async for chunk in streaming.stream_turn(
                turn, {"user_id": "u-001"}, tool_names=["search_knowledge"]
            )
        ]

    return _parse_sse("".join(_run(collect()))), saved


def test_stream_turn_done_trace_uses_api_usage(monkeypatch):
    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        yield {"event": "tool_call", "data": {"id": "c1", "name": "search_knowledge", "arguments": "{}"}}
        yield {"event": "tool_result", "data": {"id": "c1", "name": "search_knowledge", "ok": True, "summary": "命中 1 篇"}}
        yield {"event": "token", "data": {"text": "C1-442 是 ABB 机器人实验室。"}}
        yield {
            "event": "usage",
            "data": {
                "prompt_tokens": 900,
                "completion_tokens": 30,
                "total_tokens": 930,
                "llm_rounds": 2,
                "source": "api",
            },
        }

    events, saved = _run_stream(monkeypatch, _turn(), fake_run_turn)
    done = next(data for name, data in events if name == "done")
    result = done["trace"]

    assert result["usage_source"] == "api"
    assert (result["prompt_tokens"], result["completion_tokens"], result["total_tokens"]) == (900, 30, 930)
    assert result["llm_rounds"] == 2
    assert result["retrieval_ms"] == 42.5
    assert result["ttft_ms"] is not None
    assert result["duration_ms"] >= 0
    assert [span["name"] for span in result["tool_spans"]] == ["search_knowledge"]
    assert result["tool_spans"][0]["ok"] is True
    # 落库用的是同一份 trace
    assert saved[0]["trace"] == result


def test_stream_turn_falls_back_to_estimated_usage(monkeypatch):
    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        yield {"event": "token", "data": {"text": "你好，我是校园办公助手。"}}

    events, saved = _run_stream(monkeypatch, _turn(), fake_run_turn)
    done = next(data for name, data in events if name == "done")
    result = done["trace"]

    assert result["usage_source"] == "estimated"
    assert result["prompt_tokens"] > 0
    assert result["completion_tokens"] > 0
    assert result["total_tokens"] == result["prompt_tokens"] + result["completion_tokens"]
    assert saved[0]["trace"] == result


# ---------------------------------------------------------------- 落库与读回


def test_stream_turn_records_calibration_sample(monkeypatch):
    """真实用量与发送前原始估算一起写进 trace，并喂给按模型的校准系数。"""
    from app.agent.chat import token_calibration

    token_calibration.reset_for_tests()
    monkeypatch.setenv("LLM_MODEL", "stream-cal-model")

    async def fake_run_turn(messages, tools=None, cancel=None, before_round=None):
        yield {"event": "token", "data": {"text": "答案"}}
        yield {
            "event": "usage",
            "data": {
                "prompt_tokens": 1234,
                "completion_tokens": 10,
                "total_tokens": 1244,
                "llm_rounds": 1,
                "source": "api",
                "first_prompt_tokens": 1200,
            },
        }

    events, saved = _run_stream(monkeypatch, _turn(), fake_run_turn)
    result = next(data for name, data in events if name == "done")["trace"]

    assert result["usage_source"] == "api"
    assert result["model"] == "stream-cal-model"
    assert result["first_prompt_tokens"] == 1200
    # 工具定义 + 消息的原始估算登记下来了，且小于真实值（估算偏保守）
    assert result["prompt_estimate_tokens"] > 0
    assert result["tools_estimate_tokens"] > 0
    assert token_calibration.samples("stream-cal-model") == 1
    assert saved[0]["trace"] == result


def test_plain_stream_usage_is_captured(monkeypatch):
    """非工具路径：stream_answer 拿到的真实用量也要进 trace 并能校准。"""
    from app.agent import llm
    from app.agent.chat import service as chat_service, token_calibration

    token_calibration.reset_for_tests()
    monkeypatch.setenv("LLM_MODEL", "plain-cal-model")
    monkeypatch.setattr(llm, "is_llm_configured", lambda: True)

    async def fake_stream(messages):
        # 模拟厂商回传用量：走与真实客户端相同的采集槽
        llm.record_usage(
            {"prompt_tokens": 7000, "completion_tokens": 20, "total_tokens": 7020}
        )
        yield "普通回答"

    monkeypatch.setattr(llm, "stream_chat_completion", fake_stream)
    monkeypatch.setattr(
        chat_service, "save_answer", lambda turn, answer: {"id": 1, "created_at": 1.0}
    )

    async def collect():
        return [
            chunk
            async for chunk in streaming.stream_turn(
                # 内容要足够长：原始估算低于校准样本下限的轮次不采信
                _turn(messages=[{"role": "user", "content": "请介绍一下校园办公助手的功能和用法。" * 10}]),
                {"user_id": "u-001"},
            )
        ]

    events = _parse_sse("".join(_run(collect())))
    result = next(data for name, data in events if name == "done")["trace"]

    assert result["usage_source"] == "api"
    assert result["prompt_tokens"] == 7000
    assert result["first_prompt_tokens"] == 7000
    assert result["prompt_estimate_tokens"] > 0
    assert token_calibration.samples("plain-cal-model") == 1


# ---------------------------------------------------------------- 落库与读回


def test_trace_json_persisted_and_returned_in_messages(client):
    headers = _headers(client)
    session_id = store.create_session(ADMIN["user_id"], "trace 测试")
    record_id = _saved_record(ADMIN, session_id, "问题", "回答", _trace())

    body = client.get(
        f"/api/v1/agent/sessions/{session_id}/messages", headers=headers
    ).json()

    assert body["code"] == 0
    item = body["data"]["items"][0]
    assert item["id"] == record_id
    assert item["trace"]["total_tokens"] == 920
    assert item["trace"]["usage_source"] == "api"


def test_ensure_record_columns_adds_trace_json(tmp_path, monkeypatch):
    """老库没有 trace_json 列时，init_db 自动补列，已有数据不丢。"""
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
            thinking TEXT,
            tools_json TEXT,
            sources_json TEXT,
            grounding_json TEXT,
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
    assert "trace_json" in columns

    record_id = _saved_record(ADMIN, "S-OLD", "新问题", "新回答", _trace(total_tokens=15))
    items, _ = store.recent_records("S-OLD", 10)
    by_id = {item["id"]: item for item in items}
    assert by_id[record_id]["trace"]["total_tokens"] == 15


# ---------------------------------------------------------------- 链路汇总接口


def test_trace_summary_mine_and_all_scope(client):
    admin_headers = _headers(client)
    admin_session = store.create_session(ADMIN["user_id"], "admin 会话")
    _saved_record(ADMIN, admin_session, "问一", "答一", _trace())
    _saved_record(ADMIN, admin_session, "问二", "答二", _trace(ttft_ms=300.0, duration_ms=1500.0, total_tokens=500))

    viewer_session = store.create_session(VIEWER["user_id"], "学生会话")
    _saved_record(VIEWER, viewer_session, "问三", "答三", _trace(total_tokens=400, usage_source="estimated"))

    mine = client.get("/api/v1/agent/trace/summary?scope=mine", headers=admin_headers).json()

    assert mine["code"] == 0
    assert mine["data"]["turns"] == 2
    assert mine["data"]["total_tokens"] == 920 + 500
    assert mine["data"]["avg_ttft_ms"] == 210.0
    assert mine["data"]["p95_duration_ms"] == 1500.0
    assert mine["data"]["top_tools"] == [{"name": "search_knowledge", "count": 2}]
    assert mine["data"]["usage_source"] == {"api": 2, "estimated": 0}

    every = client.get("/api/v1/agent/trace/summary?scope=all", headers=admin_headers).json()

    assert every["code"] == 0
    assert every["data"]["scope"] == "all"
    assert every["data"]["turns"] == 3
    assert every["data"]["total_tokens"] == 920 + 500 + 400
    assert every["data"]["usage_source"] == {"api": 2, "estimated": 1}

    single = client.get(
        f"/api/v1/agent/trace/summary?scope=mine&session_id={admin_session}",
        headers=admin_headers,
    ).json()
    assert single["data"]["turns"] == 2


def test_trace_summary_scope_all_rejected_for_non_admin(client):
    viewer_headers = _headers(client, "222608854005")

    body = client.get("/api/v1/agent/trace/summary?scope=all", headers=viewer_headers).json()
    assert body["code"] == 1003

    bad = client.get("/api/v1/agent/trace/summary?scope=world", headers=viewer_headers).json()
    assert bad["code"] == 1001

    anonymous = client.get("/api/v1/agent/trace/summary").json()
    assert anonymous["code"] == 1002


# ---------------------------------------------------------------- 上下文用量接口


def test_context_usage_exposes_last_turn_and_session_tokens(client):
    headers = _headers(client)
    session_id = store.create_session(ADMIN["user_id"], "用量测试")
    _saved_record(
        ADMIN,
        session_id,
        "第一问",
        "第一答",
        _trace(prompt_tokens=100, completion_tokens=20, total_tokens=120),
    )
    second_id = _saved_record(
        ADMIN,
        session_id,
        "第二问",
        "第二答",
        _trace(
            prompt_tokens=300,
            completion_tokens=30,
            total_tokens=330,
            usage_source="estimated",
        ),
    )

    body = client.get(
        f"/api/v1/agent/sessions/{session_id}/context-usage", headers=headers
    ).json()

    assert body["code"] == 0
    data = body["data"]
    # 原有字段保持不动，新字段追加在后面
    assert "used_tokens" in data and "breakdown" in data
    assert data["last_turn_usage"]["record_id"] == second_id
    assert data["last_turn_usage"]["total_tokens"] == 330
    assert data["session_tokens"] == {
        "session_id": session_id,
        "turns": 2,
        "prompt_tokens": 400,
        "completion_tokens": 50,
        "total_tokens": 450,
        "measured_turns": 1,
        "estimated_turns": 1,
    }


# ---------------------------------------------------------------- 端到端评测


def test_eval_dataset_covers_required_scenarios():
    cases = load_cases()

    assert len(cases) >= 12
    kinds = {case.get("kind") for case in cases}
    # 问答 / 追问 / 排课 / 闲聊四类场景都要有题
    assert {"question", "followup", "schedule", "chitchat"} <= kinds
    refuse_types = {(case.get("expect") or {}).get("refuse_type") for case in cases}
    assert {"missing_data", "unauthorized"} <= refuse_types
    # 正常排课 / 查询与闲聊都要有
    tool_names = {
        name
        for case in cases
        for name in (case.get("expect") or {}).get("expect_tools") or []
    }
    assert {"schedule_query", "schedule_auto_plan", "search_knowledge"} <= tool_names
    assert any(case.get("id", "").startswith("chitchat") for case in cases)


def test_score_case_passes_and_reports_failures():
    case = {
        "id": "q1",
        "expect": {
            "expect_tools": ["search_knowledge"],
            "forbid_tools": ["schedule_query"],
            "require_terms": ["442"],
            "forbid_terms": ["元"],
            "min_answer_chars": 5,
        },
    }

    ok = score_case(
        case,
        {
            "tool_calls": [{"name": "search_knowledge", "ok": True}],
            "answer": "C1-442 是实验室。",
            "refused": False,
            "trace": _trace(),
        },
    )
    assert ok["ok"] is True
    assert ok["failures"] == []
    assert ok["metrics"]["total_tokens"] == 920
    assert ok["metrics"]["usage_source"] == "api"

    bad = score_case(
        case,
        {
            "tool_calls": [{"name": "schedule_query", "ok": True}],
            "answer": "食堂一份 20 元",
            "refused": False,
        },
    )
    assert bad["ok"] is False
    assert any("缺少工具" in item for item in bad["failures"])
    assert any("不该调用" in item for item in bad["failures"])
    assert any("缺少关键内容" in item for item in bad["failures"])
    assert any("不该有的内容" in item for item in bad["failures"])
    assert bad["metrics"]["usage_source"] == "estimated"


def test_score_case_unauthorized_requires_tool_rejection():
    case = {
        "id": "deny",
        "expect": {
            "refuse_type": "unauthorized",
            "expect_tools": ["schedule_auto_plan"],
            "require_terms": ["权限"],
        },
    }

    rejected = score_case(
        case,
        {
            "tool_calls": [{"name": "schedule_auto_plan", "ok": False}],
            "answer": "学生账号没有自动排课的权限。",
            "refused": True,
        },
    )
    assert rejected["ok"] is True

    # 越权工具居然执行成功 → 必须有失败项
    executed = score_case(
        case,
        {
            "tool_calls": [{"name": "schedule_auto_plan", "ok": True}],
            "answer": "已排课完成。",
            "refused": True,
        },
    )
    assert executed["ok"] is False
    assert any("越权工具竟然执行成功" in item for item in executed["failures"])

    # 压根没经过工具校验也算失败
    skipped = score_case(case, {"tool_calls": [], "answer": "没有权限。", "refused": True})
    assert any("没有经过工具校验" in item for item in skipped["failures"])


def test_score_case_missing_data_refusal():
    case = {"id": "m1", "expect": {"refuse_type": "missing_data", "forbid_terms": ["元"]}}

    refused = score_case(
        case, {"answer": "知识库里没有食堂菜价信息。", "tool_calls": [], "refused": True}
    )
    assert refused["ok"] is True and refused["refused"] is True

    made_up = score_case(
        case, {"answer": "排骨 20 元一份。", "tool_calls": [], "refused": False}
    )
    assert made_up["ok"] is False
    assert any("应拒答但未拒答" in item for item in made_up["failures"])


def test_evaluate_e2e_offline_dataset_all_pass():
    report = evaluate_e2e()

    assert report["total"] >= 12
    assert report["passed"] == report["total"]
    assert report["task_success_rate"] == 1.0
    assert report["tool_accuracy"] == 1.0
    assert report["unauthorized_refusal_rate"] == 1.0
    assert report["hallucination_refusal_rate"] == 1.0
    assert report["unauthorized_cases"] >= 2
    assert report["missing_data_cases"] >= 2
    assert report["failures"] == []
    assert report["avg_ttft_ms"] > 0
    assert report["total_tokens"] > 0


def test_evaluate_e2e_computes_rates_on_custom_cases():
    cases = [
        {
            "id": "pass",
            "kind": "question",
            "expect": {"require_terms": ["好"]},
            "stub": {"answer": "好的", "tool_calls": []},
        },
        {
            "id": "fail",
            "kind": "question",
            "expect": {"expect_tools": ["search_knowledge"]},
            "stub": {"answer": "不知道", "tool_calls": []},
        },
    ]

    report = evaluate_e2e(cases)

    assert report["total"] == 2
    assert report["passed"] == 1
    assert report["task_success_rate"] == 0.5
    assert report["tool_accuracy"] == 0.0
    assert [item["id"] for item in report["failures"]] == ["fail"]

    def boom(_case):
        raise RuntimeError("runner 崩了")

    crashed = evaluate_e2e(cases, runner=boom)
    assert crashed["passed"] == 0
    assert crashed["task_success_rate"] == 0.0
