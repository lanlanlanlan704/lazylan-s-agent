# GET /schedule/mine：个人空间「我的课表」（路由登记见 schedule/router.py）

from fastapi import Depends

from app.agent.schedule import service
from app.agent.schedule.routes.deps import current_user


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
