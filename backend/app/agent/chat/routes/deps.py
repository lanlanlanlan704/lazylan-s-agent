# 聊天模块路由的共用件：鉴权依赖、会话归属依赖、响应壳与 SSE 拼装。

import json

from fastapi import Depends, Request

from app.agent.chat import service, store
from app.auth import security

# SSE 需要的两个响应头：禁缓存、禁代理缓冲
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def current_user(request: Request) -> dict:
    """取当前登录用户；没登录抛 ChatError(1002)，由全局处理器翻译。"""
    user = security.get_current_user(request)
    if user is None:
        raise service.ChatError(1002, "未登录或登录已过期")
    return user


def owned_session(session_id: str, user: dict = Depends(current_user)) -> str:
    """会话必须属于当前用户；不属于时按"不存在"处理，不暴露存在性。"""
    owner = store.get_session_owner(session_id)
    if owner is None or owner != user["user_id"]:
        raise service.SessionNotFound()
    return session_id


def ok(data=None) -> dict:
    """成功响应壳。"""
    return {"code": 0, "message": "ok", "data": data}


def sse(event: str, data: dict) -> str:
    """拼一条 SSE 消息：event 名 + JSON 数据 + 两个换行（分隔符）。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
