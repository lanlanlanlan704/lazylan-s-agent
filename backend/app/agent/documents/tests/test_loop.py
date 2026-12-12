# Agent 循环测试：假模型驱动，验证工具回灌、收敛、步数上限与失败处理。

import asyncio
import io
import json

import pytest

from app.agent.documents import loop, store
from app.agent.documents.registry import set_current_user

USER = "u1"


def run(coro):
    return asyncio.run(coro)


async def _collect(agen) -> list[dict]:
    return [event async for event in agen]


def _docx_file() -> str:
    from docx import Document

    doc = Document()
    doc.add_paragraph("旧内容")
    buffer = io.BytesIO()
    doc.save(buffer)
    set_current_user(USER)
    return store.save_bytes(USER, "a.docx", "docx", buffer.getvalue())["file_id"]


def _tool_round(name: str, arguments: dict) -> list[dict]:
    return [
        {
            "event": "__end",
            "data": {
                "text": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(arguments)},
                    }
                ],
            },
        }
    ]


def _text_round(text: str) -> list[dict]:
    return [
        {"event": "token", "data": {"text": text}},
        {"event": "__end", "data": {"text": text, "tool_calls": []}},
    ]


def _patch_rounds(monkeypatch, rounds: list[list[dict]]) -> list[list[dict]]:
    remaining = list(rounds)
    seen: list[list[dict]] = []

    async def fake_round(messages, tools):
        seen.append(list(messages))
        for event in remaining.pop(0):
            yield event

    monkeypatch.setattr(loop, "_round", fake_round)
    return seen


def test_edit_then_finish(monkeypatch):
    file_id = _docx_file()
    _patch_rounds(
        monkeypatch,
        [
            _tool_round("docx_replace_paragraph", {"file_id": file_id, "index": 0, "text": "新内容"}),
            _text_round("已把第一段改好"),
        ],
    )

    events = run(_collect(loop.run_turn([{"role": "user", "content": "改第一段"}])))

    names = [event["event"] for event in events]
    assert "tool_call" in names
    assert "tool_result" in names
    assert names[-1] == "done"
    assert events[-1]["data"]["text"] == "已把第一段改好"

    from docx import Document

    doc = Document(store.get_owned(file_id, USER)["path"])
    assert [p.text for p in doc.paragraphs if p.text.strip()] == ["新内容"]


def test_tool_failure_is_fed_back(monkeypatch):
    file_id = _docx_file()
    seen = _patch_rounds(
        monkeypatch,
        [
            _tool_round("docx_replace_paragraph", {"file_id": file_id, "index": 99, "text": "x"}),
            _text_round("段落不存在，没改成"),
        ],
    )

    events = run(_collect(loop.run_turn([{"role": "user", "content": "改第九十九段"}])))

    result = next(event for event in events if event["event"] == "tool_result")
    assert result["data"]["ok"] is False

    # 第二轮请求里必须带上 role=tool 的结果，模型才能看到错误
    second_messages = seen[1]
    assert any(message["role"] == "tool" for message in second_messages)


def _fake_execute(monkeypatch, result: dict) -> None:
    """把工具执行结果整个替换掉，专注验证 SSE 事件的形状。"""
    monkeypatch.setattr(loop.registry, "execute", lambda name, arguments: dict(result))


def test_tool_result_carries_pending_flag(monkeypatch):
    # 写工具被 HITL 挂起：ok=True 但并没有落库，pending 必须原样透给前端，
    # 否则前端会把它当成"已执行"去刷新课表。
    _fake_execute(
        monkeypatch,
        {"ok": True, "pending": True, "summary": "该操作需要人工确认：选课：C1"},
    )
    _patch_rounds(monkeypatch, [_tool_round("schedule_enroll", {"course_id": "C1"}), _text_round("请确认")])

    events = run(_collect(loop.run_turn([{"role": "user", "content": "选 C1"}])))

    result = next(event for event in events if event["event"] == "tool_result")
    assert result["data"]["ok"] is True
    assert result["data"]["pending"] is True


def test_tool_result_pending_defaults_false(monkeypatch):
    # 普通工具结果里没有 pending 字段：显式补 False，前端无需判断键是否存在
    _fake_execute(monkeypatch, {"ok": True, "summary": "已完成"})
    _patch_rounds(monkeypatch, [_tool_round("noop_tool", {}), _text_round("好了")])

    events = run(_collect(loop.run_turn([{"role": "user", "content": "跑一下"}])))

    result = next(event for event in events if event["event"] == "tool_result")
    assert result["data"]["pending"] is False


def test_confirm_required_follows_tool_result(monkeypatch):
    # 挂起卡片必须在 tool_result 之后推，并带上 tool_call_id 供前端挂回具体调用
    from app.agent.hitl import service as hitl

    _fake_execute(
        monkeypatch,
        {"ok": True, "pending": True, "summary": "该操作需要人工确认：选课：C1"},
    )
    monkeypatch.setattr(
        hitl, "take_suspended_card", lambda result: {"action_id": "act-1", "tool_name": "schedule_enroll"}
    )
    _patch_rounds(monkeypatch, [_tool_round("schedule_enroll", {"course_id": "C1"}), _text_round("请确认")])

    events = run(_collect(loop.run_turn([{"role": "user", "content": "选 C1"}])))

    names = [event["event"] for event in events]
    assert names.index("tool_result") < names.index("confirm_required")
    card = next(event for event in events if event["event"] == "confirm_required")
    assert card["data"]["action_id"] == "act-1"
    assert card["data"]["tool_call_id"] == "call_1"


def test_model_failure_emits_error(monkeypatch):
    async def boom(messages, tools):
        raise RuntimeError("网络断了")
        yield  # pragma: no cover

    monkeypatch.setattr(loop, "_round", boom)

    events = run(_collect(loop.run_turn([{"role": "user", "content": "x"}])))

    assert events[-1]["event"] == "error"
