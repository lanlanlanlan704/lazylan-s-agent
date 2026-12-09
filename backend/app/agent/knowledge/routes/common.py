# 知识库管理接口的公共部分：管理员鉴权与统一响应壳。

from fastapi import Request

from app.auth import security
from app.auth.service import AuthError


def current_admin(request: Request) -> dict:
    """当前登录的管理员；未登录抛 1002，非管理员抛 1003。

    交给全局 AuthError 处理器翻译，接口里不用自己判断。
    """
    user = security.get_current_user(request)
    if user is None:
        raise AuthError(1002, "未登录或登录已过期")
    if user.get("role") != "admin":
        raise AuthError(1003, "无权限")
    return user


def ok(data=None) -> dict:
    """成功响应壳。"""
    return {"code": 0, "message": "ok", "data": data}
