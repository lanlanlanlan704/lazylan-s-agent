# 鉴权辅助：Cookie 读写、Bearer token 解析、当前用户获取。
# 其他模块以后要加鉴权时，直接复用 get_current_user。

from fastapi import Request, Response

from app.auth import settings, store


def set_refresh_cookie(response: Response, token: str) -> None:
    """refresh token 写入 HttpOnly Cookie：frontend JS 读不到，降低 XSS 泄露风险。"""
    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=token,
        max_age=settings.REFRESH_TOKEN_EXPIRE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure(),
        path=settings.REFRESH_COOKIE_PATH,
    )


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        path=settings.REFRESH_COOKIE_PATH,
    )


def get_bearer_token(request: Request) -> str | None:
    """从 Authorization: Bearer <token> 中取出 access token。"""
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return None


def get_current_user(request: Request) -> dict | None:
    """校验当前请求的 access token，未登录或失效返回 None。"""
    return store.verify_access_token(get_bearer_token(request))
