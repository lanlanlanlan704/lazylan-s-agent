# 排课模块的 HTTP 接口：个人空间的「我的课表」。
# 业务逻辑都在 service.py，这里只做鉴权、角色判断和响应包装。

from fastapi import APIRouter, Depends, Request

from app.agent.schedule import service
from app.auth import security

router = APIRouter(prefix="/api/v1/agent/schedule", tags=["agent-schedule"])


def current_user(request: Request) -> dict | None:
    """取当前登录用户；未登录返回 None，由接口翻成 1002。"""
    return security.get_current_user(request)


@router.get("/mine")
def my_timetable(user: dict | None = Depends(current_user)):
    """当前学生的课表（契约 5.15）：只对学生角色开放。

    按登录用户名（= 学号）查学生档案，返回周视图、已选课程与学分合计。
    """
    if user is None:
        return {"code": 1002, "message": "未登录或登录已过期", "data": None}
    if user.get("role") != "student":
        return {"code": 1003, "message": "只有学生账号可以查看我的课表", "data": None}

    try:
        data = service.my_timetable(user["username"])
    except service.EnrollError as exc:
        return {"code": 1004, "message": exc.message, "data": None}
    return {"code": 0, "message": "ok", "data": data}


@router.get("/teacher/mine")
def my_courses(user: dict | None = Depends(current_user)):
    """当前教师任教的课程（契约 5.16）：只对教师角色开放。

    按登录用户名（= 工号）查课程表里关联到自己的课程，返回上课时段与选课人数。
    """
    if user is None:
        return {"code": 1002, "message": "未登录或登录已过期", "data": None}
    if user.get("role") != "teacher":
        return {"code": 1003, "message": "只有教师账号可以查看我的课程", "data": None}

    return {"code": 0, "message": "ok", "data": service.teacher_courses(user["username"])}
