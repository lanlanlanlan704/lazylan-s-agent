# 查询改写：第一轮检索为空时，让模型把问题换成 2 条同义问法再试。
# 只作为兜底，正常查询不触发，避免额外延迟和费用。

import json
import logging

import httpx

from app.agent import config
from app.agent.llm import is_llm_configured

logger = logging.getLogger(__name__)

MAX_VARIANTS = 2
MAX_QUESTION_LENGTH = 60
_cache: dict[str, list[str]] = {}


def enabled() -> bool:
    """开关打开且模型已配置时才改写。"""
    return config.knowledge_rewrite_enabled() and is_llm_configured()


def rewrite_question(question: str) -> list[str]:
    """把问题改写成若干同义问法；失败返回空列表，不影响原检索。"""
    text = (question or "").strip()
    if not text or not enabled():
        return []
    if text in _cache:
        return _cache[text]

    settings = config.get_llm_settings()
    base_url = settings.get("base_url", "").rstrip("/")
    api_key = settings.get("api_key", "")
    if not base_url or not api_key:
        return []

    payload = {
        "model": settings.get("model"),
        "temperature": 0,
        "stream": False,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是校园知识库的检索助手。把用户的问题改写成 2 条用于检索的查询词，"
                    "要求：口语词换成文档里的规范说法（例如 寝室→宿舍、洗衣服→洗衣机、"
                    "实验楼→实验大楼、图书馆→图书信息中心或 IC、行政楼→ADM、钟楼→CLK）；"
                    "保留原意和关键实体；不要输出问句以外的解释。"
                    "只输出 JSON 字符串数组。"
                ),
            },
            {"role": "user", "content": text},
        ],
    }

    try:
        timeout = min(float(settings.get("timeout", 30)), 8.0)
        with httpx.Client(timeout=timeout) as client:
            response = client.post(
                f"{base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        variants = _parse(content, text)
    except Exception:
        logger.warning("query rewrite failed question=%s", text, exc_info=True)
        return []

    _cache[text] = variants
    if len(_cache) > 200:  # 简单限长，避免长期运行无限增长
        _cache.pop(next(iter(_cache)))
    return variants


def _parse(content: str, original: str) -> list[str]:
    """从模型输出里取出问法列表；解析不了就按行拆。"""
    raw = (content or "").strip()
    items: list = []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = data.get("questions") or data.get("variants") or []
    except json.JSONDecodeError:
        start, end = raw.find("["), raw.rfind("]")
        if start >= 0 and end > start:
            try:
                items = json.loads(raw[start : end + 1])
            except json.JSONDecodeError:
                items = []
        if not items:
            items = [line.strip(" -0123456789.、") for line in raw.splitlines()]

    result: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        value = item.strip().strip('"').strip()
        if not value or value == original or value in result:
            continue
        result.append(value[:MAX_QUESTION_LENGTH])
    return result[:MAX_VARIANTS]
