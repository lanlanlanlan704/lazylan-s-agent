# 联网搜索：调用 DeepSeek 官方 Search API，复用现有的 LLM_BASE_URL / LLM_API_KEY。
# 只负责把关键词变成结构化结果；是否调用由 service 层决定。

import logging

import httpx

from app.agent.config import (
    get_llm_settings,
    web_search_enabled,
    web_search_max_results,
    web_search_timeout,
)

#为当前模块创建（或获取）一个专属的 logger 对象，名字就是当前模块的完整路径名，之后用它来打日志
logger = logging.getLogger(__name__)

#这个参数是定义搜索引擎返回的每条摘要截取多少字符，这里是前800，目的是为了让发送给大模型的少一点
SUMMARY_MAX_LENGTH = 800


def is_enabled() -> bool:
    """联网开关；未配置模型地址或密钥时也视为不可用。"""
    settings = get_llm_settings()
    return (
        web_search_enabled()
        and bool(settings["base_url"])
        and bool(settings["api_key"])
    )

#ds官方的联网搜索接口
async def search_web(query: str, original_question: str | None = None) -> list[dict]:
    """搜索网页，返回 [{title, url, summary, snippet}]。

    用户问题在本地知识库中没有答案时使用。
    网络失败、接口报错或没有结果时返回空列表，不向上抛异常。
    """
    settings = get_llm_settings()
    url = settings["base_url"].rstrip("/") + "/tools/search"
    headers = {
        "Authorization": f"Bearer {settings['api_key']}",
        "Content-Type": "application/json",
    }
    payload = {
        "query": query,   # 问题，搜什么
        "count": web_search_max_results(),  # 搜索数量
        "need_content": False,  # 是否需要全文，这里只要摘要
    }
    if original_question:
        payload["ori_question"] = original_question

    try:
        async with httpx.AsyncClient(timeout=web_search_timeout()) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            body = resp.json()
    except Exception:
        logger.warning("web search failed query=%s", query, exc_info=True)
        return []

    results = body.get("results") or []
    items = []
    # results存放所有相关网址
    for result in results:
        # 获取链接一方面是为了在前端展示引用来源，同时避免用户打不开链接，看到无法求证的内容
        link = (result.get("url") or "").strip()
        if not link:
            continue

        summary = (result.get("summary") or "").strip()
        snippet = (result.get("snippet") or "").strip()
        text = (summary or snippet)[:SUMMARY_MAX_LENGTH]

        items.append(
            {
                "title": (result.get("title") or link).strip(),
                "url": link,
                "summary": text,
                "snippet": snippet,
                "score": result.get("rerank_score") or 0,  # 分数是ds搜索引擎给的
            }
        )

    items.sort(key=lambda item: item["score"], reverse=True)
    return items
