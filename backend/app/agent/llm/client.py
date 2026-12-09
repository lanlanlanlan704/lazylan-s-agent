# 模型客户端：调用 OpenAI 兼容的 /chat/completions 接口。
# 只要厂商兼容该协议（通义、DeepSeek、智谱、Ollama 等），改环境变量即可切换。

import json

import httpx

from app.agent.config import get_llm_settings


def is_llm_configured() -> bool:
    """是否配置了可用模型。未配置时由知识库兜底，方便本地先跑通链路。"""
    settings = get_llm_settings()
    return bool(settings["base_url"] and settings["api_key"])


async def parse_sse_deltas(lines):
    """从 OpenAI 兼容的 SSE 行中提取文本增量。

    每行形如 `data: {...}`，以 `data: [DONE]` 结束。
    不完整的 JSON 或没有 content 的块会被跳过。
    """
    async for line in lines:
        line = line.strip()
        if not line or not line.startswith("data:"):
            continue

        data = line[5:].strip()
        if data == "[DONE]":
            break

        try:
            chunk = json.loads(data)
            delta = chunk["choices"][0]["delta"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError):
            continue

        text = delta.get("content")
        if text:
            yield text


async def stream_chat_completion(messages: list[dict]):
    """流式调用模型，逐段产出文本增量。"""
    settings = get_llm_settings()
    url = settings["base_url"].rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings['api_key']}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings["model"],
        "messages": messages,
        "temperature": 0.2,
        "stream": True,
    }

    async with httpx.AsyncClient(timeout=settings["timeout"]) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            resp.raise_for_status()
            #yield会数据返回给正在遍历他的代码，在这里是上一级代码（也就是调用他的函数），并记住这个位置，下次调用直接从这个位置往下执行
            #parse_sse_deltas从模型返回的数据中提取回复
            async for text in parse_sse_deltas(resp.aiter_lines()):
                yield text
