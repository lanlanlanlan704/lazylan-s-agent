# 文档模块的全部路由：一行一条，实现分别在 routes/ 各文件里。
# 新增接口 = 在 routes/ 写一个处理函数，再在下面加一行。
# 业务逻辑都在 service.py，这里只管"哪个地址交给哪个函数"。

from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse

from app.agent.documents import service
from app.agent.documents.routes.delete import delete_file
from app.agent.documents.routes.download import download_file
from app.agent.documents.routes.edit import edit_file
from app.agent.documents.routes.files import list_files
from app.agent.documents.routes.generate import generate_file
from app.agent.documents.routes.upload import upload_file

router = APIRouter(prefix="/api/v1/agent", tags=["agent-files"])

router.add_api_route("/files", upload_file, methods=["POST"])
router.add_api_route("/files", list_files, methods=["GET"])
router.add_api_route("/files/generate", generate_file, methods=["POST"])
router.add_api_route("/files/{file_id}", delete_file, methods=["DELETE"])
router.add_api_route("/files/{file_id}/download", download_file, methods=["GET"])
router.add_api_route("/files/{file_id}/edit", edit_file, methods=["POST"])


def register_error_handlers(app: FastAPI) -> None:
    """把 DocumentError 统一翻译成 {code, message, data} 响应。

    注册一次之后，各接口里就不用再写 try/except —— 能力层照常抛码，
    这里统一决定前端看到什么。
    """

    @app.exception_handler(service.DocumentError)
    async def document_error_handler(request, exc: service.DocumentError):
        return JSONResponse(
            status_code=200,
            content={"code": exc.code, "message": exc.message, "data": None},
        )
