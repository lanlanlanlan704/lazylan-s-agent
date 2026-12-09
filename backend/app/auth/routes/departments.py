# 学院列表（契约 6.17）：给下拉框用，登录后即可读取。

from fastapi import APIRouter, Request

from app.auth import departments, security
from app.auth.service import AuthError

router = APIRouter(prefix="/departments", tags=["auth"])


@router.get("")
def list_departments(request: Request):
    """返回启用中的学院，按学校现行顺序排列。"""
    user = security.get_current_user(request)
    if user is None:
        raise AuthError(1002, "未登录或登录已过期")
    return {"code": 0, "message": "ok", "data": {"items": departments.list_departments()}}
