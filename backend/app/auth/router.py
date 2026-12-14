# 登录鉴权接口：注册、登录、续期、登出与游客找回密码。
# 对应契约 docs/api/接口契约.md 第 6 节：
#   POST /api/v1/auth/login    账号密码换 token
#   POST /api/v1/auth/refresh  用 refresh Cookie 换新的 access token
#   POST /api/v1/auth/logout   作废会话
#   GET  /api/v1/auth/me       查询当前登录用户
#
# 双 token 设计：
#   - access token 短期有效，前端只放内存，通过 Authorization 头传递
#   - refresh token 长期有效，放 HttpOnly Cookie，页面刷新后用它换新 token
#   - 会话存 SQLite，后端重启后登录态不丢

import logging
from pathlib import Path

from fastapi import APIRouter, FastAPI, File, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from app.auth import security, settings, store
from app.auth.routes.admin_users import router as admin_users_router
from app.auth.routes.departments import router as departments_router
from app.auth.service import (
    AVATAR_EXTS,
    AuthError,
    authenticate,
    authenticate_visitor,
    avatar_file,
    change_password,
    register_visitor,
    reset_visitor_password,
    save_avatar,
    send_visitor_code,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# 管理员用户管理（6.12–6.16）：实现放在 routes/ 子包，这里只挂载
router.include_router(admin_users_router)

# 学院列表（6.17）
router.include_router(departments_router)

# 默认头像：教师 / 学生 / 游客各一张，放在模块的 assets/ 下
AVATAR_DIR = Path(__file__).resolve().parent / "assets"
AVATAR_FILES = {
    "teacher": "teacher_default.png",
    "student": "student_default.png",
    "visitor": "visitor_default.png",
}


#定义了前端传过来的json请求体格式
class LoginRequest(BaseModel):
    username: str
    password: str
    # user = 校内账号（学号/工号/admin），visitor = 游客手机号
    login_type: str = "user"


class RegisterRequest(BaseModel):
    phone: str
    password: str
    code: str = ""


class SendCodeRequest(BaseModel):
    phone: str


class PasswordRequest(BaseModel):
    old_password: str
    new_password: str


class ResetPasswordRequest(BaseModel):
    phone: str
    code: str = ""
    new_password: str


#下划线开头，定义一个内部私有函数，不对外暴露
def _public_user(user: dict) -> dict:  #输入的用户是个字典格式，输出也是
    return {
        "user_id": user["user_id"],
        "username": user["username"],
        "role": user["role"],
    }


@router.post("/login")
def login(req: LoginRequest, response: Response):
    """账号密码换取访问令牌。

    契约约定：
      - 成功 code=0，data 含 token、expires_in、user
      - login_type=visitor 时查 visitors 表（username 字段填手机号），默认查 users
      - 账号或密码错误返回 code=1003（无权限）
      - 缺少字段由 pydantic 校验，返回 code=1001（参数错误）

    登录成功同时下发 refresh Cookie（HttpOnly），前端无需也不应读取它。
    """
    account = (
        authenticate_visitor(req.username, req.password)
        if req.login_type == "visitor"
        else authenticate(req.username, req.password)
    )
    if account is None:
        logger.info("login failed username=%s type=%s", req.username, req.login_type)
        message = "手机号或密码错误" if req.login_type == "visitor" else "账号或密码错误"
        return {"code": 1003, "message": message, "data": None}

    access, refresh = store.create_session(account)
    security.set_refresh_cookie(response, refresh)
    logger.info("login ok username=%s", req.username)

    return {
        "code": 0,
        "message": "ok",
        "data": {
            "token": access,
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_SECONDS,
            "user": _public_user(account),
        },
    }


@router.post("/visitor/code")
def send_code(req: SendCodeRequest):
    """给游客手机号发送注册验证码。

    契约约定（见接口契约 6.5）：
      - 成功 code=0，data 含 expires_in、cooldown
      - 当前是模拟通道，data 里额外带 mock_code，方便演示；接真实短信后不再返回
      - 手机号格式不对或 60 秒内重复请求返回 code=1001
    """
    return {"code": 0, "message": "ok", "data": send_visitor_code(req.phone)}


@router.post("/register")
def register(req: RegisterRequest, response: Response):
    """自助注册游客账号，成功后与登录一致：下发 access token 和 refresh Cookie。

    契约约定（见接口契约 6.6）：
      - 成功 code=0，data 含 token、expires_in、user，role 固定 visitor
      - 手机号不合规、已注册、验证码不正确或过期返回 code=1001
    """
    account = register_visitor(req.phone, req.password, req.code)
    access, refresh = store.create_session(account)
    security.set_refresh_cookie(response, refresh)
    logger.info("register ok username=%s", account["username"])
    return {
        "code": 0,
        "message": "ok",
        "data": {
            "token": access,
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_SECONDS,
            "user": _public_user(account),
        },
    }


@router.post("/refresh")
def refresh(request: Request, response: Response):
    """用 refresh Cookie 换新的 access token。

    refresh token 每次使用后轮换（旧的立即删除），降低被重放的风险。
    """
    raw = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    rotated = store.rotate_refresh_token(raw)
    if rotated is None:
        security.clear_refresh_cookie(response)
        return {"code": 1002, "message": "未登录或登录已过期", "data": None}

    access, new_refresh, user = rotated
    security.set_refresh_cookie(response, new_refresh)
    return {
        "code": 0,
        "message": "ok",
        "data": {
            "token": access,
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_SECONDS,
            "user": _public_user(user),
        },
    }


@router.post("/logout")
def logout(request: Request, response: Response):
    """登出：作废 refresh token 和当前 access token，并清掉 Cookie。"""
    store.revoke_refresh_token(request.cookies.get(settings.REFRESH_COOKIE_NAME))
    store.revoke_access_token(security.get_bearer_token(request))
    security.clear_refresh_cookie(response)
    return {"code": 0, "message": "ok", "data": None}


@router.get("/me")
def me(request: Request):
    """查询当前登录用户，供前端启动时判断登录态。

    额外带 `profile`：学生查学生档案、教师查教师档案（姓名/学院等），
    没有档案（管理员、游客）时为 null。个人空间用它显示姓名而不是学号/工号。
    """
    user = security.get_current_user(request)
    if user is None:
        return {"code": 1002, "message": "未登录或登录已过期", "data": None}
    return {
        "code": 0,
        "message": "ok",
        "data": {**_public_user(user), "profile": store.get_profile_for(user)},
    }


@router.post("/password")
def change_password_endpoint(req: PasswordRequest, request: Request):
    """修改当前账号密码（契约 6.8）。教师 / 学生 / 游客通用。

    需要登录；原密码不对或新密码不合规返回 code=1001。
    """
    user = security.get_current_user(request)
    if user is None:
        return {"code": 1002, "message": "未登录或登录已过期", "data": None}

    change_password(user, req.old_password, req.new_password)
    return {"code": 0, "message": "ok", "data": None}


@router.post("/password/reset")
def reset_password_endpoint(req: ResetPasswordRequest):
    """游客忘记密码：手机号 + 短信验证码重置密码（契约 6.11）。

    不需要登录；验证码先调 6.5 获取。只支持游客账号（手机号），
    校内师生没有绑定手机号，目前只能联系管理员。
    验证码缺失/过期/错误、手机号未注册、新密码不合规都返回 code=1001。
    """
    account = reset_visitor_password(req.phone, req.code, req.new_password)
    logger.info("password reset ok username=%s", account["username"])
    return {"code": 0, "message": "ok", "data": None}


@router.post("/avatar")
async def upload_avatar(request: Request, file: UploadFile = File(...)):
    """上传当前账号头像（契约 6.9），multipart 字段名 file。"""
    user = security.get_current_user(request)
    if user is None:
        return {"code": 1002, "message": "未登录或登录已过期", "data": None}

    content = await file.read()
    return {"code": 0, "message": "ok", "data": save_avatar(user, file.filename, content)}


@router.get("/avatar/me")
def my_avatar(request: Request):
    """取当前账号头像（契约 6.10）；没上传过就回退角色默认图。

    注意必须定义在 /avatar/{role} 之前，否则 "me" 会被当成角色名。
    """
    user = security.get_current_user(request)
    if user is None:
        return {"code": 1002, "message": "未登录或登录已过期", "data": None}

    path = avatar_file(user)
    if path is None:
        default = AVATAR_FILES.get(user.get("role") or "")
        path = AVATAR_DIR / default if default else None
    if path is None or not path.exists():
        return {"code": 1004, "message": "头像不存在", "data": None}

    media = AVATAR_EXTS.get(path.suffix.lstrip(".").lower(), "image/png")
    return FileResponse(path, media_type=media, headers={"Cache-Control": "no-cache"})


@router.get("/avatar/{role}")
def avatar(role: str):
    """返回角色的默认头像 PNG（契约 6.7）。

    前端个人空间菜单用来显示头像。只有三张通用默认图、不涉及个人信息，
    所以不校验登录；将来接用户自定义头像时要改成鉴权接口。
    """
    name = AVATAR_FILES.get(role)
    path = AVATAR_DIR / name if name else None
    if path is None or not path.exists():
        return {"code": 1004, "message": "头像不存在", "data": None}
    return FileResponse(path, media_type="image/png")


def register_error_handlers(app: FastAPI) -> None:
    """把 AuthError 统一翻译成 {code, message, data}，接口里不用写 try/except。"""

    @app.exception_handler(AuthError)
    async def auth_error_handler(request, exc: AuthError):
        return JSONResponse(
            status_code=200,
            content={"code": exc.code, "message": exc.message, "data": None},
        )
