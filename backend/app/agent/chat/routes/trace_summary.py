# 对话链路 trace 汇总：GET /api/v1/agent/trace/summary（路由登记见 chat/router.py）
# 只读接口，返回首字/耗时/轮数/工具/ token 等聚合指标，不含任何聊天正文。

from fastapi import Depends, Query

from app.agent.chat import trace
from app.agent.chat.routes.deps import current_user, ok
from app.auth.service import AuthError


def trace_summary(
    user: dict = Depends(current_user),
    session_id: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    scope: str = Query("mine"),
):
    """汇总最近的对话链路指标：scope=mine 只统计自己，scope=all 仅限管理员。

    非管理员请求 scope=all 时返回 1003（统一由 AuthError 处理器翻译）。
    """
    if scope not in ("mine", "all"):
        raise AuthError(1001, "参数错误")
    if scope == "all" and user.get("role") != "admin":
        raise AuthError(1003, "无权限")
    return ok(
        trace.summarize_traces(
            user_id=user["user_id"],
            session_id=session_id,
            limit=limit,
            scope=scope,
        )
    )
