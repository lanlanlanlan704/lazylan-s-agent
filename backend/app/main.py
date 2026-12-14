# 后端主入口：挂载认证与办公 Agent 全部模块路由，本身不写业务逻辑。

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.database import init_db
from app.agent.chat.router import (
    register_error_handlers as register_agent_chat_errors,
)
from app.agent.admission.router import router as agent_admission_router
from app.agent.chat.router import router as agent_router
from app.agent.schedule.router import router as agent_schedule_router
from app.agent.documents.router import (
    register_error_handlers as register_agent_files_errors,
)
from app.agent.documents.router import router as agent_files_router
from app.agent.hitl.router import register_error_handlers as register_agent_hitl_errors
from app.agent.hitl.router import router as agent_hitl_router
from app.agent.knowledge.router import (
    register_error_handlers as register_knowledge_errors,
)
from app.agent.knowledge.router import router as agent_knowledge_router
from app.agent.vision.router import (
    register_error_handlers as register_vision_errors,
)
from app.agent.vision.router import router as agent_vision_router
from app.auth.router import register_error_handlers as register_auth_errors
from app.auth.router import router as auth_router

# 前端构建产物目录（frontend/dist）。存在时由后端同源提供页面，
# 前后端同端口就不会有跨域问题。
DIST_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动时确保数据库表存在，新环境首次运行也能直接使用
    init_db()

    # 排课演示数据：空库时写入，已有数据自动跳过
    from app.agent.schedule.seed import seed as seed_schedule

    seed_schedule()

    # 教师档案：空表时写入演示教师 t001
    from app.auth.store import ensure_demo_teacher

    ensure_demo_teacher()

    # 教师档案 ↔ 教师账号：按工号双向补齐（档案没有账号就建号，账号没有档案就补档案）
    from app.auth.settings import teacher_default_password
    from app.auth.store import sync_teachers

    sync_teachers(teacher_default_password())
    yield


app = FastAPI(title="智慧浙科 · 办公 Agent 系统", version="0.1.0", lifespan=lifespan)

# 挂载认证与办公 Agent 模块路由
app.include_router(auth_router)
app.include_router(agent_router)
app.include_router(agent_files_router)
app.include_router(agent_admission_router)
app.include_router(agent_schedule_router)
app.include_router(agent_knowledge_router)
app.include_router(agent_vision_router)
app.include_router(agent_hitl_router)

# 各模块的业务异常 → 统一响应壳（能力层只管抛码，翻译在这里各注册一次）
register_agent_chat_errors(app)
register_agent_files_errors(app)
register_auth_errors(app)
register_knowledge_errors(app)
register_vision_errors(app)
register_agent_hitl_errors(app)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    # 把 pydantic 参数校验错误统一转成契约里的 {code, message, data} 格式，
    # 前端就能统一判断 code=1001（参数错误），不用处理两套结构。
    return JSONResponse(
        status_code=200,
        content={"code": 1001, "message": "参数错误", "data": None},
    )


@app.get("/health")
def health():
    # 健康检查：确认服务起来了
    return {"status": "ok", "service": "campus-agent-backend"}


# 后端同源提供前端页面：/assets 挂静态资源，其余 GET 路径回退到 index.html，
# 这样 Vue Router 的 history 模式（/profile、/login 等）刷新也不会 404。
# 只认"真的构建过"的 dist：vite build 失败时会留下空壳 dist（只有 public 拷过来的
# models/refs），此时 mount /assets 会直接抛 RuntimeError 把整个后端带崩。
if (DIST_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST_DIR / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        # /api 下未匹配到的路径不能回退成页面，按契约返回资源不存在
        if full_path.startswith("api/"):
            return JSONResponse(
                status_code=404,
                content={"code": 1004, "message": "资源不存在", "data": None},
            )

        candidate = (DIST_DIR / full_path).resolve()
        if candidate.is_file() and DIST_DIR.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(DIST_DIR / "index.html")
else:
    @app.get("/", include_in_schema=False)
    def missing_dist():
        return JSONResponse(
            status_code=503,
            content={
                "code": 5000,
                "message": "前端尚未构建，请先在 frontend/ 执行 npm run build",
                "data": None,
            },
        )
