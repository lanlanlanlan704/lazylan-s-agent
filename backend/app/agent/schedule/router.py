# 排课模块的全部路由：一行一条，实现分别在 routes/ 各文件里。
# 业务逻辑都在 service.py，这里只管"哪个地址交给哪个函数"。

from fastapi import APIRouter

from app.agent.schedule.routes.export import export_my_timetable
from app.agent.schedule.routes.mine import my_timetable
from app.agent.schedule.routes.teacher_mine import my_courses

router = APIRouter(prefix="/api/v1/agent/schedule", tags=["agent-schedule"])

router.add_api_route("/mine", my_timetable, methods=["GET"])
router.add_api_route("/mine/export", export_my_timetable, methods=["GET"])
router.add_api_route("/teacher/mine", my_courses, methods=["GET"])
