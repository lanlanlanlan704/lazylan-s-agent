# GET /schedule/mine/export：导出自己的课表 xlsx（路由登记见 schedule/router.py）

from urllib.parse import quote

from fastapi import Depends
from fastapi.responses import Response

from app.agent.schedule import service
from app.agent.schedule.routes.deps import current_user


def export_my_timetable(user: dict | None = Depends(current_user)):
    """导出当前用户自己的课表（契约 5.16.1）：学生 = 已选课程，教师 = 任教课程。

    返回 xlsx 本体（与「我的文件」下载同一套 RFC 5987 文件名编码），
    口径与页面展示、助手 `schedule_export_excel(mine=True)` 一致；
    名下没有课程时返回空的错误壳，不生成空文件。
    """
    if user is None:
        return {"code": 1002, "message": "未登录或登录已过期", "data": None}
    role = user.get("role")
    if role not in {"student", "teacher"}:
        return {"code": 1003, "message": "只有学生或教师可以导出自己的课表", "data": None}

    # 先确认名下有课：空表导出只会得到一份没有任何条目的文件，
    # 与页面显示的"没有课程"相互矛盾（与 schedule_export_excel 同一口径）。
    if role == "teacher":
        if service.teacher_courses(user["username"])["total"] == 0:
            return {"code": 1004, "message": "你的名下还没有任课课程，导出的课表会是空的", "data": None}
    else:
        try:
            if not service.my_courses(user["username"])["items"]:
                return {"code": 1004, "message": "你还没有选课，导出的课表会是空的", "data": None}
        except service.EnrollError as exc:
            return {"code": 1004, "message": exc.message, "data": None}

    # 名下有课才会走到这里，my_workbook 不会再抛 EnrollError
    name, content = service.my_workbook(user["username"], role)

    # HTTP 头只允许 ASCII，中文文件名先 percent-encode，再用 filename*=UTF-8'' 交给浏览器解码
    filename = quote(name)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )
