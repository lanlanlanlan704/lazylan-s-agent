# 聊天模块的全部路由：一行一条，实现分别在 routes/ 各文件里。
# 新增接口 = 在 routes/ 写一个处理函数，再在下面加一行。
# 业务逻辑都在 service.py / store.py / memory/，这里只管"哪个地址交给哪个函数"。

from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse

from app.agent.chat import service
from app.agent.chat.routes.chat_stream import chat_stream
from app.agent.chat.routes.context_usage import context_usage
from app.agent.chat.routes.delete_session import delete_session
from app.agent.chat.routes.delete_user_memory import delete_user_memory
from app.agent.chat.routes.list_sessions import list_sessions
from app.agent.chat.routes.session_messages import session_messages
from app.agent.chat.routes.stop import stop_chat
from app.agent.chat.routes.trace_summary import trace_summary
from app.agent.chat.routes.update_session import update_session
from app.agent.chat.routes.user_memories import user_memories
from app.agent.voice import service as voice_service
from app.agent.voice.router import router as voice_router

router = APIRouter(prefix="/api/v1/agent", tags=["agent"])

router.add_api_route("/chat/stream", chat_stream, methods=["POST"])
router.add_api_route("/chat/stop", stop_chat, methods=["POST"])
router.add_api_route("/memories", user_memories, methods=["GET"])
router.add_api_route("/memories/{memory_id}", delete_user_memory, methods=["DELETE"])
router.add_api_route("/sessions", list_sessions, methods=["GET"])
router.add_api_route("/sessions/{session_id}/messages", session_messages, methods=["GET"])
router.add_api_route("/sessions/{session_id}/context-usage", context_usage, methods=["GET"])
router.add_api_route("/sessions/{session_id}", update_session, methods=["PATCH"])
router.add_api_route("/sessions/{session_id}", delete_session, methods=["DELETE"])
router.add_api_route("/trace/summary", trace_summary, methods=["GET"])

# 语音输入：录音转文字，挂在同一个 /api/v1/agent 前缀下
router.include_router(voice_router)


def register_error_handlers(app: FastAPI) -> None:
    """把 ChatError（含 SessionNotFound）和 VoiceError 统一翻译成 {code, message, data}。"""

    @app.exception_handler(service.ChatError)
    async def chat_error_handler(request, exc: service.ChatError):
        return JSONResponse(
            status_code=200,
            content={"code": exc.code, "message": exc.message, "data": None},
        )

    @app.exception_handler(voice_service.VoiceError)
    async def voice_error_handler(request, exc: voice_service.VoiceError):
        return JSONResponse(
            status_code=200,
            content={"code": exc.code, "message": exc.message, "data": None},
        )