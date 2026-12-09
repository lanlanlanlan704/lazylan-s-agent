# 知识库管理接口（契约 5.20–5.30）：全部路由清单，实现放在 routes/ 子包。
# 新增接口 = 新建 routes/xxx.py + 这里加一行。

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

from app.agent.knowledge.errors import KnowledgeError
from app.agent.knowledge.routes.audit_logs import audit_logs
from app.agent.knowledge.routes.batch_upload import batch_upload
from app.agent.knowledge.routes.delete_file import delete_file
from app.agent.knowledge.routes.list_files import list_files
from app.agent.knowledge.routes.list_groups import list_groups
from app.agent.knowledge.routes.metrics import search_metrics
from app.agent.knowledge.routes.rebuild import rebuild_status, start_rebuild
from app.agent.knowledge.routes.retry_file import retry_failed_files, retry_file
from app.agent.knowledge.routes.update_file import update_file
from app.agent.knowledge.routes.upload_file import upload_file

router = APIRouter(prefix="/api/v1/agent/knowledge", tags=["agent-knowledge"])

router.add_api_route("/files", upload_file, methods=["POST"], summary="上传知识库文件")
router.add_api_route("/files/batch", batch_upload, methods=["POST"], summary="批量上传知识库文件")
router.add_api_route("/files", list_files, methods=["GET"], summary="知识库文件列表")
router.add_api_route("/groups", list_groups, methods=["GET"], summary="知识库文档族与版本时间线")
router.add_api_route(
    "/files/retry-failed", retry_failed_files, methods=["POST"], summary="批量重试失败文件"
)
router.add_api_route(
    "/files/{doc_id}/retry", retry_file, methods=["POST"], summary="重试单篇知识库文件"
)
router.add_api_route("/files/{doc_id}", update_file, methods=["PATCH"], summary="修改知识库文件可见范围")
router.add_api_route("/files/{doc_id}", delete_file, methods=["DELETE"], summary="删除知识库文件")
router.add_api_route("/audit", audit_logs, methods=["GET"], summary="知识库审计日志")
router.add_api_route("/rebuild", start_rebuild, methods=["POST"], summary="启动后台重建")
router.add_api_route("/rebuild/{task_id}", rebuild_status, methods=["GET"], summary="查看重建进度")
router.add_api_route("/metrics", search_metrics, methods=["GET"], summary="知识库检索指标")


def register_error_handlers(app: FastAPI) -> None:
    """KnowledgeError → 统一响应壳。"""

    @app.exception_handler(KnowledgeError)
    async def knowledge_error_handler(request: Request, exc: KnowledgeError):
        return JSONResponse(
            status_code=200,
            content={"code": exc.code, "message": exc.message, "data": None},
        )
