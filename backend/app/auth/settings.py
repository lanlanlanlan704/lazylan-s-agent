# 登录模块配置：双 token 有效期与 Cookie 属性。
# 数据库连接统一由 app/database.py 管理。

import os
from pathlib import Path

# access token：短期有效，由前端放在内存中，通过 Authorization 头传递
ACCESS_TOKEN_EXPIRE_SECONDS = 15 * 60

# refresh token：长期有效，放 HttpOnly Cookie，用于换新的 access token
REFRESH_TOKEN_EXPIRE_SECONDS = 7 * 24 * 3600

REFRESH_COOKIE_NAME = "campus_refresh"
# Cookie 只发给鉴权接口，减少被其他请求带出的机会
REFRESH_COOKIE_PATH = "/api/v1/auth"


def cookie_secure() -> bool:
    """通过 HTTPS 部署时设置 COOKIE_SECURE=1，本地 http 保持关闭。"""
    return os.getenv("COOKIE_SECURE", "0") == "1"


# ---------------------------------------------------------------- 游客验证码

# 验证码有效期、同一手机号重发间隔、连续输错上限
VISITOR_CODE_TTL_SECONDS = 5 * 60
VISITOR_CODE_COOLDOWN_SECONDS = 60
VISITOR_CODE_MAX_ATTEMPTS = 5


def sms_provider() -> str:
    """短信发送通道。mock = 不真发短信，验证码只写日志（开发/演示用）。

    接真实短信服务商时改成 aliyun / tencent 等，并在 send_sms() 里补对应实现。
    """
    return os.getenv("SMS_PROVIDER", "mock").strip().lower() or "mock"


def sms_mock() -> bool:
    """是否走模拟通道；模拟时验证码会随接口返回，方便演示。"""
    return sms_provider() == "mock"


# ---------------------------------------------------------------- 头像

def avatar_dir() -> Path:
    """头像文件目录，默认 backend/data/avatars。"""
    raw = os.getenv("AVATAR_DIR", "").strip()
    root = Path(raw) if raw else Path(__file__).resolve().parents[2] / "data" / "avatars"
    if not root.is_absolute():
        root = Path(__file__).resolve().parents[2] / root
    root.mkdir(parents=True, exist_ok=True)
    return root


def avatar_max_mb() -> int:
    """头像大小上限（MB）。"""
    try:
        value = int(os.getenv("AVATAR_MAX_MB", "2"))
    except ValueError:
        value = 2
    return max(1, min(10, value))


def teacher_default_password() -> str:
    """教师档案没有对应账号时，自动建号用的初始密码（演示用，正式环境应改为管理员设置）。"""
    return os.getenv("TEACHER_DEFAULT_PASSWORD", "123456").strip() or "123456"


def default_reset_password() -> str:
    """管理员新增账号、重置密码时使用的默认密码。

    管理员在个人空间里重置密码时固定用这个值；正式部署应改成一次性随机密码，
    并要求首次登录后修改。
    """
    return os.getenv("DEFAULT_RESET_PASSWORD", "123456").strip() or "123456"
