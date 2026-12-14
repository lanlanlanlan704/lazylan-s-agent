# 视觉模型调用：OpenAI 兼容的多模态 /chat/completions。

import httpx

from app.agent import config
from app.agent.config import vision_settings
from app.agent.llm.client import iter_sse_events, record_usage


def is_configured() -> bool:
    """视觉模型是否可用（VISION_* 留空时看 LLM_*）。"""
    settings = vision_settings()
    return bool(settings["base_url"] and settings["api_key"])


async def stream_chat_completion(messages: list[dict]):
    """流式调用视觉模型，逐段产出文本增量；尾包带 usage 时同样采集。"""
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
    # 与文本链路共用同一个兼容开关：不认这个字段的厂商可用
    # LLM_STREAM_INCLUDE_USAGE=0 一并关掉，避免图片问答 400
    include_usage = config.llm_stream_include_usage()
    if include_usage:
        payload["stream_options"] = {"include_usage": True}

    async with httpx.AsyncClient(timeout=settings["timeout"]) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            resp.raise_for_status()
            async for event in iter_sse_events(resp.aiter_lines(), include_usage=include_usage):
                if event["type"] == "text":
                    yield event["text"]
                elif event["type"] == "usage":
                    record_usage(event["usage"])
