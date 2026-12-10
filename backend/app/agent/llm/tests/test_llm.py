# 模型客户端测试：SSE 增量解析和配置检测，不发起真实请求。

import asyncio

from app.agent.llm import client as llm_client


async def _lines(items):
    for item in items:
        yield item


def _collect(items):
    async def run():
        return [text async for text in llm_client.parse_sse_deltas(_lines(items))]

    return asyncio.run(run())


def test_parse_sse_deltas():
    items = [
        "",
        'data: {"choices":[{"delta":{"role":"assistant"}}]}',
        'data: {"choices":[{"delta":{"content":"你"}}]}',
        "data: not-json",
        'data: {"choices":[{"delta":{"content":"好"}}]}',
        "data: [DONE]",
        'data: {"choices":[{"delta":{"content":"不应出现"}}]}',
    ]
    assert _collect(items) == ["你", "好"]


def test_parse_sse_deltas_handles_empty():
    assert _collect([]) == []


def test_is_llm_configured_without_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    assert llm_client.is_llm_configured() is False


def test_is_llm_configured_with_key(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    assert llm_client.is_llm_configured() is True


def test_parse_sse_deltas_skips_reasoning_and_think_tags():
    items = [
        'data: {"choices":[{"delta":{"reasoning_content":"先分析问题"}}]}',
        'data: {"choices":[{"delta":{"content":"<thi"}}]}',
        'data: {"choices":[{"delta":{"content":"nk>再推理一下</th"}}]}',
        'data: {"choices":[{"delta":{"content":"ink>最终答案"}}]}',
        "data: [DONE]",
    ]
    assert _collect(items) == ["最终答案"]


def test_iter_sse_events_splits_thinking_and_text():
    items = [
        'data: {"choices":[{"delta":{"reasoning_content":"推理1"}}]}',
        'data: {"choices":[{"delta":{"content":"<think>推理2"}}]}',
        'data: {"choices":[{"delta":{"content":"</think>正文A"}}]}',
        'data: {"choices":[{"delta":{"content":"正文B"}}]}',
        "data: [DONE]",
    ]

    async def run():
        return [ev async for ev in llm_client.iter_sse_events(_lines(items))]

    events = asyncio.run(run())
    thinking = "".join(e["text"] for e in events if e["type"] == "thinking")
    text = "".join(e["text"] for e in events if e["type"] == "text")
    assert thinking == "推理1推理2"
    assert text == "正文A正文B"
