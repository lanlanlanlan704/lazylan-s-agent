# 模型流式响应解析：思考链 + 文本增量 + tool_calls 分片聚合。
# 这里是全项目最容易出错的地方，五个要点都写在下面的循环里。

import json
from typing import AsyncIterator

from app.agent.llm import ThinkTagSplitter, extract_reasoning_delta, split_think_text


def _empty_call(index: int) -> dict:
    return {
        "index": index,
        "id": "",
        "type": "function",
        "function": {"name": "", "arguments": ""},
    }


def _finalize(calls: dict[int, dict]) -> list[dict]:
    """按 index 排序，给空 arguments 兜底成 {}。"""
    ordered = [calls[key] for key in sorted(calls)]
    result = []
    for call in ordered:
        arguments = call["function"]["arguments"] or "{}"
        result.append(
            {
                "id": call["id"],
                "type": "function",
                "function": {"name": call["function"]["name"], "arguments": arguments},
            }
        )
    return result


async def iter_stream_events(lines: AsyncIterator[str]) -> AsyncIterator[dict]:
    """解析 SSE 行，产出 {"type": "thinking" | "text"} 与最终的 {"type": "end"}。

    - 文本、思考内容与 tool_calls 用独立分支处理，同一块里可能同时出现
    - tool_calls 按 index 聚合，不按 id（首个分片的 id 可能为空）
    - arguments 在拼接完成前绝不解析
    """
    text_parts: list[str] = []
    thinking_parts: list[str] = []
    calls: dict[int, dict] = {}
    splitter = ThinkTagSplitter()

    async for raw in lines:
        line = raw.strip()
        if not line or not line.startswith("data:"):
            continue

        data = line[5:].strip()
        if data == "[DONE]":
            break

        try:
            chunk = json.loads(data)
        except json.JSONDecodeError:
            continue

        choices = chunk.get("choices") or []
        if not choices:
            continue

        delta = choices[0].get("delta") or {}

        reasoning = extract_reasoning_delta(delta)
        if reasoning:
            thinking_parts.append(reasoning)
            yield {"type": "thinking", "text": reasoning}

        piece = delta.get("content")
        if piece:
            for kind, part in splitter.feed(piece):
                if kind == "thinking":
                    thinking_parts.append(part)
                    yield {"type": "thinking", "text": part}
                else:
                    text_parts.append(part)
                    yield {"type": "text", "text": part}

        for fragment in delta.get("tool_calls") or []:
            index = fragment.get("index", 0)
            slot = calls.setdefault(index, _empty_call(index))

            if fragment.get("id"):
                slot["id"] += fragment["id"]

            function = fragment.get("function") or {}
            if function.get("name"):
                slot["function"]["name"] += function["name"]
            if function.get("arguments"):
                slot["function"]["arguments"] += function["arguments"]

    for kind, part in splitter.flush():
        if kind == "thinking":
            thinking_parts.append(part)
            yield {"type": "thinking", "text": part}
        else:
            text_parts.append(part)
            yield {"type": "text", "text": part}

    yield {
        "type": "end",
        "text": "".join(text_parts),
        "thinking": "".join(thinking_parts),
        "tool_calls": _finalize(calls),
    }


def parse_completion_full(body: dict) -> tuple[str, str, list[dict]]:
    """非流式响应 → (正文文本, 思考内容, tool_calls)。"""
    choices = body.get("choices") or []
    if not choices:
        return "", "", []

    message = choices[0].get("message") or {}
    reasoning = extract_reasoning_delta(message)
    raw_content = message.get("content") or ""
    text, inline_thinking = split_think_text(raw_content)
    thinking = f"{reasoning}{inline_thinking}"

    calls = []
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        calls.append(
            {
                "id": call.get("id") or "",
                "type": call.get("type") or "function",
                "function": {
                    "name": function.get("name") or "",
                    "arguments": function.get("arguments") or "{}",
                },
            }
        )
    return text, thinking, calls


def parse_completion(body: dict) -> tuple[str, list[dict]]:
    """非流式响应 → (文本, tool_calls)，保持兼容旧调用方。"""
    text, _, calls = parse_completion_full(body)
    return text, calls
