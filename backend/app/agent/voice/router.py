# 语音输入接口（契约 5.17）：上传一段录音，返回转写文本。
# 路由只做鉴权、参数读取与响应包装；校验和推理在 service / providers。

from fastapi import APIRouter, Depends, File, Request, UploadFile

from app.agent import config
from app.agent.voice import service
from app.auth import security

router = APIRouter(prefix="/voice", tags=["agent-voice"])


def current_user(request: Request) -> dict:
    """当前登录用户；未登录抛 1002，由全局 VoiceError 处理器翻译。"""
    user = security.get_current_user(request)
    if user is None:
        raise service.VoiceError(1002, "未登录或登录已过期")
    return user


@router.post("/transcribe")
def transcribe(
    file: UploadFile = File(...),
    user: dict = Depends(current_user),
):
    """把一段录音转成文字（契约 5.17）。

    同步路由：FastAPI 会放到线程池执行，模型推理不会阻塞事件循环。
    最多读取「大小上限 + 1」字节，超限由 service 统一拒绝。
    """
    limit = config.asr_max_mb() * 1024 * 1024
    content = file.file.read(limit + 1)
    data = service.transcribe(content, file.filename or "")
    return {"code": 0, "message": "ok", "data": data}
