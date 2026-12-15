# GET /schedule/teacher/mine：个人空间「我的课程」（路由登记见 schedule/router.py）

from fastapi import Depends

from app.agent.schedule import service
from app.agent.schedule.routes.deps import current_user


def my_courses(user: dict | None = Depends(current_user)):
    """当前教师任教的课程（契约 5.16）：只对教师角色开放。

    按登录用户名（= 工号）查课程表里关联到自己的课程，返回上课时段与选课人数。
    """
    if user is None:
        return {"code": 1002, "message": "未登录或登录已过期", "data": None}
    if user.get("role") != "teacher":
        return {"code": 1003, "message": "只有教师账号可以查看我的课程", "data": None}

    return {"code": 0, "message": "ok", "data": service.teacher_courses(user["username"])}
