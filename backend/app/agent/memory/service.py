# 用户记忆能力层：校验并持久化跨会话用户记忆。
# 会话记忆与滚动摘要已下线（见开发文档第 1 节）。

import re

from app.agent.config import (
    memory_user_enabled,
    memory_user_limit,
    memory_user_max_items,
    memory_user_max_length,
)
from app.agent.memory import store

_SENSITIVE_PATTERNS = (
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),
    re.compile(r"(?:登录|支付|银行卡|账号)?密码(?:是|为|：|:)", re.IGNORECASE),
    re.compile(r"身份证(?:号|号码)?(?:是|为|：|:)", re.IGNORECASE),
    re.compile(r"银行卡(?:号|号码)?(?:是|为|：|:)", re.IGNORECASE),
)


def _contains_sensitive_information(content: str) -> bool:
    """阻止模型把常见的手机号、身份证号、密码或银行卡号写入长期记忆。"""
    return any(pattern.search(content) for pattern in _SENSITIVE_PATTERNS)


def remember_for_user(user_id: str, content: str) -> dict:
    """保存一条用户长期记忆；只接受稳定、非敏感的简短事实。"""
    if not memory_user_enabled():
        raise ValueError("用户长期记忆功能未开启")
    cleaned = content.strip()
    if not cleaned:
        raise ValueError("记忆内容不能为空")
    if len(cleaned) > memory_user_max_length():
        raise ValueError("记忆内容超过长度限制")
    if _contains_sensitive_information(cleaned):
        raise ValueError("记忆内容包含不应保存的敏感信息")
    return store.save_user_memory(user_id, cleaned, memory_user_max_items())


def list_user_memories(user_id: str, limit: int | None = None) -> list[dict]:
    """查看当前用户的长期记忆，按新到旧返回。"""
    actual_limit = memory_user_limit() if limit is None else max(1, min(100, limit))
    return store.list_user_memories(user_id, actual_limit)


def delete_user_memory(user_id: str, memory_id: int) -> bool:
    """删除当前用户的一条长期记忆。"""
    return store.delete_user_memory(user_id, memory_id)
