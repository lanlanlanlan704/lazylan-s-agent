# 模型流式响应解析：文本增量 + tool_calls 分片聚合。
# 这里是全项目最容易出错的地方，五个要点都写在下面的循环里。

import json
from typing import AsyncIterator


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
    """解析 SSE 行，产出 {"type": "text"} 与最终的 {"type": "end"}。

    - 文本与 tool_calls 用两个独立分支处理，同一块里可能同时出现
    - tool_calls 按 index 聚合，不按 id（首个分片的 id 可能为空）
    - arguments 在拼接完成前绝不解析
    """
    text_parts: list[str] = []
    calls: dict[int, dict] = {}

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

        piece = delta.get("content")
        if piece:
            text_parts.append(piece)
            yield {"type": "text", "text": piece}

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

    yield {"type": "end", "text": "".join(text_parts), "tool_calls": _finalize(calls)}


def parse_completion(body: dict) -> tuple[str, list[dict]]:
    """非流式响应 → (文本, tool_calls)，与流式结果形状一致。"""
    choices = body.get("choices") or []
    if not choices:
        return "", []

    message = choices[0].get("message") or {}
    text = message.get("content") or ""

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
    return text, calls
