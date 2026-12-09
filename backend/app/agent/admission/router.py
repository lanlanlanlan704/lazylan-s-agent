# 录取分数查询接口：GET /api/v1/agent/admission（路由登记见 main.py）。
# 只对游客开放：招生分数是给校外考生看的，校内账号不提供。

from fastapi import APIRouter, Depends, Query, Request

from app.agent.admission import service
from app.auth import security

router = APIRouter(prefix="/api/v1/agent", tags=["agent-admission"])


def current_user(request: Request) -> dict | None:
    """取当前登录用户；未登录返回 None，由接口翻译成 1002。"""
    return security.get_current_user(request)


@router.get("/admission")
def admission(
    province: str = Query("", description="省份简称，如 浙江"),
    year: int = Query(0, description="年份，如 2024"),
    major: str = Query("", description="专业名，如 计算机科学与技术"),
    user: dict | None = Depends(current_user),
):
    """浙江科技大学近年各省录取分数线（仅游客可查）。

    不传 major 只返回院校最低分；传了则返回该专业的分专业记录。
    """
    if user is None:
        return {"code": 1002, "message": "未登录或登录已过期", "data": None}
    if user.get("role") != "visitor":
        return {"code": 1003, "message": "录取分数查询只对游客开放", "data": None}

    try:
        payload = service.query(province, year, major)
    except ValueError as exc:
        return {"code": 1004, "message": str(exc), "data": None}
    return {"code": 0, "message": "ok", "data": payload}
