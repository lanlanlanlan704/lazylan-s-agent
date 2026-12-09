# 鉴权能力层：账号校验等业务逻辑，不依赖 FastAPI。
# 账号存在 user 表（空库时写入初始账号），密码只存加盐哈希；
# 会话签发/校验在 store.py，Cookie 读写在 security.py，这里只放"能不能登录"。

import io
import logging
import re
import secrets
import time

from app.auth import settings, store

logger = logging.getLogger(__name__)

# 游客手机号：11 位、1 开头、第二位 3-9
PHONE_RE = re.compile(r"^1[3-9]\d{9}$")


class AuthError(Exception):
    """注册/账号相关的业务错误，由路由层统一翻译成 {code, message} 响应。"""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _password_rule_error(password: str, label: str = "密码") -> str | None:
    """密码规则（6-64 个字符）：不合规返回提示，合规返回 None。"""
    value = password or ""
    if len(value) < 6:
        return f"{label}至少 6 位"
    if len(value) > 64:
        return f"{label}不能超过 64 位"
    return None


def authenticate(username: str, password: str) -> dict | None:
    """校验账号密码，成功返回用户信息，失败返回 None。

    用户登录校园 IOC 系统、需要验证账号密码时使用。
    不区分"账号不存在"和"密码错误"，避免泄露账号是否存在。
    """
    row = store.get_user_by_username(username)
    if row is None or not store.verify_password(password, row["password_hash"]):
        return None
    return {"user_id": row["user_id"], "username": row["username"], "role": row["role"]}


def send_visitor_code(phone: str) -> dict:
    """给游客手机号发送验证码，返回有效期信息。

    注册页和忘记密码页点「获取验证码」时都用它：验证码不区分用途，
    但两条业务流程互斥（注册要求手机号未注册，重置要求已注册），
    所以共用一张 visitor_codes 表不会串用。
    当前发送通道是模拟的：验证码写日志，同时随响应返回，方便演示。
    手机号格式不对、同一号码冷却期内重复请求时抛 AuthError（code=1001）。
    """
    value = (phone or "").strip()
    if not PHONE_RE.match(value):
        raise AuthError(1001, "请输入 11 位手机号")

    now = time.time()
    # 顺手清掉所有已过期记录：发过码但没人再用的行不会一直堆在表里
    store.delete_expired_codes(now)
    existing = store.get_visitor_code(value)
    if existing is not None:
        wait = settings.VISITOR_CODE_COOLDOWN_SECONDS - (now - existing["sent_at"])
        if wait > 0:
            raise AuthError(1001, f"发送太频繁，请 {int(wait) + 1} 秒后再试")

    # 用 secrets 而不是 random：验证码是安全凭证，随机源必须不可预测
    code = f"{secrets.randbelow(1_000_000):06d}"
    expires_at = now + settings.VISITOR_CODE_TTL_SECONDS
    store.save_visitor_code(value, code, now, expires_at)
    _deliver_code(value, code)

    data = {
        "expires_in": settings.VISITOR_CODE_TTL_SECONDS,
        "cooldown": settings.VISITOR_CODE_COOLDOWN_SECONDS,
    }
    if settings.sms_mock():
        # 模拟通道：把码直接带回去，前端可以显示"演示验证码"，不用盯着后端日志
        data["mock_code"] = code
    return data


def _deliver_code(phone: str, code: str) -> None:
    """把验证码送到用户手上。

    现在走模拟通道：只写日志。用 warning 级别是为了在默认日志配置下也能看见
    （项目没配 basicConfig，info 会被吞掉）。
    接真实短信时在这里换成服务商 SDK 调用，冷却、过期、错误次数、用完作废都不用动。
    """
    logger.warning(
        "[验证码·模拟通道] 手机号 %s → %s（%d 分钟内有效）",
        phone,
        code,
        settings.VISITOR_CODE_TTL_SECONDS // 60,
    )


def _check_visitor_code(phone: str, code: str) -> None:
    """校验验证码；通过后由调用方负责作废。"""
    row = store.get_visitor_code(phone)
    if row is None:
        raise AuthError(1001, "请先获取验证码")
    if time.time() > row["expires_at"]:
        store.delete_visitor_code(phone)
        raise AuthError(1001, "验证码已过期，请重新获取")
    if row["attempts"] >= settings.VISITOR_CODE_MAX_ATTEMPTS:
        store.delete_visitor_code(phone)
        raise AuthError(1001, "验证码错误次数过多，请重新获取")
    if (code or "").strip() != row["code"]:
        store.increase_code_attempts(phone)
        raise AuthError(1001, "验证码不正确")


def register_visitor(phone: str, password: str, code: str = "") -> dict:
    """游客自助注册，返回统一身份 {user_id, username, role}。

    校外人员在注册页用手机号 + 验证码注册时使用；注册出来固定是 visitor 角色。
    老师和学生账号由管理员统一添加，不走这里。
    手机号或密码不合规、手机号已注册、验证码不对或过期时抛 AuthError（code=1001）。
    """
    value = (phone or "").strip()
    if not PHONE_RE.match(value):
        raise AuthError(1001, "请输入 11 位手机号")
    error = _password_rule_error(password)
    if error:
        raise AuthError(1001, error)
    # 先查重：已注册的手机号不必再验码，避免白白消耗一条验证码
    if store.get_visitor_by_phone(value) is not None:
        raise AuthError(1001, "该手机号已注册")

    _check_visitor_code(value, code)

    try:
        account = store.create_visitor(value, password)
    except ValueError:
        # 并发下可能刚好被别人抢先注册
        raise AuthError(1001, "该手机号已注册")

    store.delete_visitor_code(value)  # 用完即焚
    return account


def authenticate_visitor(phone: str, password: str) -> dict | None:
    """校验游客手机号和密码，成功返回统一身份，失败返回 None。

    登录页勾选「游客登录」时使用；查的是 visitors 表，不是 users。
    不区分"手机号不存在"和"密码错误"，避免泄露手机号是否注册过。
    """
    row = store.get_visitor_by_phone((phone or "").strip())
    if row is None or not store.verify_password(password, row["password_hash"]):
        return None
    if row["status"] != "normal":
        return None
    return {"user_id": row["visitor_id"], "username": row["phone"], "role": "visitor"}


def reset_visitor_password(phone: str, code: str, new_password: str) -> dict:
    """游客忘记密码时，用手机号 + 短信验证码重置密码，返回统一身份。

    登录页点「忘记密码」、又不记得原密码时使用；只适用于游客（手机号账号），
    校内师生没有绑定手机号，目前只能联系管理员处理。
    手机号格式不对、验证码缺失/过期/错误、手机号未注册、账号被禁用、
    新密码不合规或与原密码相同时抛 AuthError（code=1001）。
    重置成功后作废该账号已签发的全部 token，其它设备需要重新登录。
    """
    value = (phone or "").strip()
    if not PHONE_RE.match(value):
        raise AuthError(1001, "请输入 11 位手机号")

    password = new_password or ""
    error = _password_rule_error(password, "新密码")
    if error:
        raise AuthError(1001, error)

    row = store.get_visitor_by_phone(value)
    # 先验码再报"未注册"：只有拿到短信验证码的人，才能知道这个号码有没有注册
    _check_visitor_code(value, code)

    if row is None:
        raise AuthError(1001, "该手机号未注册")
    if row["status"] != "normal":
        raise AuthError(1001, "账号已被禁用，请联系管理员")
    if store.verify_password(password, row["password_hash"]):
        raise AuthError(1001, "新密码不能和原密码相同")

    if not store.update_password(
        row["visitor_id"], "visitor", store.hash_password(password)
    ):
        raise AuthError(1001, "账号不存在，请重新获取验证码")

    store.delete_visitor_code(value)  # 用完即焚
    store.revoke_user_tokens(row["visitor_id"])
    return {"user_id": row["visitor_id"], "username": value, "role": "visitor"}


# ---------------------------------------------------------------- 个人信息

# 头像支持的格式：扩展名 -> MIME
AVATAR_EXTS = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}


def _safe_name(value: str) -> str:
    """把 user_id 变成可安全拼接进文件名的片段。"""
    return re.sub(r"[^A-Za-z0-9_-]", "_", value or "user")


def _current_password_hash(user: dict) -> str | None:
    """按角色取当前密码哈希：游客在 visitors 表，其余在 users 表。"""
    if user.get("role") == "visitor":
        row = store.get_visitor_by_phone(user.get("username", ""))
    else:
        row = store.get_user_by_username(user.get("username", ""))
    return row["password_hash"] if row else None


def change_password(user: dict, old_password: str, new_password: str) -> None:
    """修改当前账号的密码。

    用户在个人空间里改密码时使用，教师 / 学生 / 游客共用同一套逻辑。
    原密码不对、新密码不合规、新旧相同时抛 AuthError（code=1001）。
    """
    stored = _current_password_hash(user) or ""
    if not store.verify_password(old_password or "", stored):
        raise AuthError(1001, "原密码不正确")

    value = new_password or ""
    error = _password_rule_error(value, "新密码")
    if error:
        raise AuthError(1001, error)
    if old_password == value:
        raise AuthError(1001, "新密码不能和原密码相同")

    updated = store.update_password(
        user["user_id"], user.get("role", ""), store.hash_password(value)
    )
    if not updated:
        raise AuthError(1001, "账号不存在，请重新登录")


def save_avatar(user: dict, filename: str, content: bytes) -> dict:
    """保存账号头像，返回更新时间。

    用户在个人空间换头像时使用；只接受 jpg / png / webp，默认不超过 2 MB。
    会用 Pillow 真正打开一次，坏图直接拒绝（code=1005）。
    """
    name = (filename or "").strip()
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in AVATAR_EXTS:
        raise AuthError(1005, "只支持 jpg / png / webp 格式的头像")
    if not content:
        raise AuthError(1005, "图片内容为空")

    limit = settings.avatar_max_mb() * 1024 * 1024
    if len(content) > limit:
        raise AuthError(1005, f"头像不能超过 {settings.avatar_max_mb()}MB")

    try:
        from PIL import Image

        Image.open(io.BytesIO(content)).verify()
    except Exception:
        raise AuthError(1005, "图片无法解析，可能已损坏")

    directory = settings.avatar_dir()
    base = _safe_name(user["user_id"])
    stored = f"{base}.{ext}"
    (directory / stored).write_bytes(content)

    # 换了扩展名时把旧文件删掉，避免目录里越堆越多
    for old in directory.glob(f"{base}.*"):
        if old.name != stored:
            old.unlink(missing_ok=True)

    return {"updated_at": store.save_avatar(user["user_id"], stored)}


def avatar_file(user: dict):
    """取账号自定义头像的文件路径；没上传过或文件丢失返回 None。"""
    record = store.get_avatar(user["user_id"])
    if not record:
        return None
    path = settings.avatar_dir() / record["stored_path"]
    return path if path.exists() else None
