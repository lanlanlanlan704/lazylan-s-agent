# 流式分片拼接测试：分片/一次性给全/多工具/空参数 等最容易出错的组合。

import asyncio

from app.agent.documents.stream import iter_stream_events, parse_completion


def run(coro):
    return asyncio.run(coro)


async def _lines(*chunks):
    for chunk in chunks:
        yield chunk


async def _collect(chunks) -> tuple[str, list[dict]]:
    text = ""
    calls: list[dict] = []
    async for event in iter_stream_events(_lines(*chunks)):
        if event["type"] == "text":
            text += event["text"]
        else:
            text = event["text"]
            calls = event["tool_calls"]
    return text, calls


def test_fragmented_tool_call_is_assembled_by_index():
    chunks = [
        'data: {"choices":[{"delta":{"content":"我来改"}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","function":{"name":"docx_rep","arguments":"{\\"ind"}}]}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"ex\\": 1, \\"text\\": \\"新\\"}"}}]}}]}',
        "data: [DONE]",
    ]
    text, calls = run(_collect(chunks))

    assert text == "我来改"
    assert len(calls) == 1
    assert calls[0]["id"] == "call_1"
    assert calls[0]["function"]["name"] == "docx_rep"
    assert calls[0]["function"]["arguments"] == '{"index": 1, "text": "新"}'


def test_text_and_tool_call_in_same_chunk():
    chunks = [
        'data: {"choices":[{"delta":{"content":"好的","tool_calls":[{"index":0,"id":"c1","function":{"name":"read_document","arguments":"{}"}}]}}]}',
        "data: [DONE]",
    ]
    text, calls = run(_collect(chunks))

    assert text == "好的"
    assert len(calls) == 1
    assert calls[0]["function"]["name"] == "read_document"


def test_multiple_tools_ordered_by_index():
    chunks = [
        'data: {"choices":[{"delta":{"tool_calls":[{"index":1,"id":"c2","function":{"name":"b","arguments":"{}"}}]}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","function":{"name":"a","arguments":"{}"}}]}}]}',
        "data: [DONE]",
    ]
    _, calls = run(_collect(chunks))

    assert [c["function"]["name"] for c in calls] == ["a", "b"]


def test_empty_arguments_defaults_to_object():
    chunks = [
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","function":{"name":"list_documents"}}]}}]}',
        "data: [DONE]",
    ]
    _, calls = run(_collect(chunks))

    assert calls[0]["function"]["arguments"] == "{}"


def test_broken_chunk_is_skipped():
    text, calls = run(_collect(["data: {not json", "data: [DONE]"]))

    assert text == ""
    assert calls == []


def test_parse_completion_shapes_like_stream():
    body = {
        "choices": [
            {
                "message": {
                    "content": "改好了",
                    "tool_calls": [
                        {"id": "c1", "function": {"name": "read_document", "arguments": "{}"}}
                    ],
                }
            }
        ]
    }
    text, calls = parse_completion(body)

    assert text == "改好了"
    assert calls[0]["function"]["name"] == "read_document"
