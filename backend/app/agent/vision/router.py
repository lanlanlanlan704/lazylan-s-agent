# 图像接口：POST /agent/images 上传，GET /agent/images/{file_id} 读取。
# 游客也能用图片理解；文档上传的游客限制不适用于这里。

from pathlib import Path

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import JSONResponse, Response

from app.agent import config
from app.agent.documents import store as file_store
from app.agent.vision import service
from app.auth import security

router = APIRouter(prefix="/api/v1/agent", tags=["agent-vision"])


def current_user(request: Request) -> dict:
    """当前登录用户；未登录抛 1002，游客允许。"""
    user = security.get_current_user(request)
    if user is None:
        raise service.VisionError(1002, "未登录或登录已过期")
    return user


@router.post("/images")
async def upload_image(
    file: UploadFile = File(...),
    user: dict = Depends(current_user),
):
    """上传一张图片，返回 file_id 与尺寸。"""
    limit = config.vision_max_mb() * 1024 * 1024
    content = await file.read(limit + 1)
    return {
        "code": 0,
        "message": "ok",
        "data": service.upload(user, file.filename or "", content),
    }


@router.get("/images/{file_id}")
def read_image(file_id: str, user: dict = Depends(current_user)):
    """读取自己的图片二进制，供缩略图和大图预览。"""
    row = file_store.get_owned(file_id, user["user_id"])
    if row is None:
        raise service.VisionError(1003, "无权访问该图片")

    path = Path(row["path"])
    if not path.is_file():
        raise service.VisionError(1004, "图片不存在")

    return Response(
        content=path.read_bytes(),
        media_type=row.get("media_type") or "image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


def register_error_handlers(app) -> None:
    """把 VisionError 翻译成统一响应壳。"""

    @app.exception_handler(service.VisionError)
    async def vision_error_handler(request, exc: service.VisionError):
        return JSONResponse(
            status_code=200,
            content={"code": exc.code, "message": exc.message, "data": None},
        )
