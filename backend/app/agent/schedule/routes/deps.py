# 排课路由的共用件：登录态依赖。

from fastapi import Request

from app.auth import security


def current_user(request: Request) -> dict | None:
    """取当前登录用户；未登录返回 None，由接口翻成 1002。"""
    return security.get_current_user(request)
