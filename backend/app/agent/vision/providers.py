# 视觉模型调用：OpenAI 兼容的多模态 /chat/completions。

import httpx

from app.agent.config import vision_settings
from app.agent.llm.client import parse_sse_deltas


def is_configured() -> bool:
    """视觉模型是否可用（VISION_* 留空时看 LLM_*）。"""
    settings = vision_settings()
    return bool(settings["base_url"] and settings["api_key"])


async def stream_chat_completion(messages: list[dict]):
    """流式调用视觉模型，逐段产出文本增量。"""
    settings = vision_settings()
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
            async for text in parse_sse_deltas(resp.aiter_lines()):
                yield text
