# HITL 审批流路由清单：一行一条，实现分别在 routes/ 各文件里。
# 新增接口 = 在 routes/ 写一个处理函数，再在下面加一行。

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

from app.agent.hitl.routes.pending_list import list_pending
from app.agent.hitl.routes.resolve import resolve_action
from app.agent.hitl.service import HitlError

router = APIRouter(prefix="/api/v1/agent/hitl", tags=["agent-hitl"])

router.add_api_route("/pending", list_pending, methods=["GET"], summary="待处理审批列表")
router.add_api_route("/{action_id}/resolve", resolve_action, methods=["POST"], summary="处理审批")


def register_error_handlers(app: FastAPI) -> None:
    """HitlError → 统一响应壳 {code, message, data}。"""

    @app.exception_handler(HitlError)
    async def hitl_error_handler(request: Request, exc: HitlError):
        return JSONResponse(
            status_code=200,
            content={"code": exc.code, "message": exc.message, "data": None},
        )
