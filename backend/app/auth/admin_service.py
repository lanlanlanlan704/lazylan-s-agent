# 管理员用户管理能力层：列表、新增、修改、重置密码、删除。
# 不依赖 Web 框架，参数和返回值都是可 JSON 序列化的普通类型；
# 规则校验失败统一抛 AuthError，由路由层的异常处理器翻译成 {code, message}。

import re

from app.auth import admin_store, departments, settings, store
from app.auth.service import AuthError

# 账号：2–32 位字母 / 数字 / 下划线 / 短横线（学号、工号、admin 都满足）
USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{2,32}$")

# 可新增的类型；游客只能自助注册
CREATE_ROLES = ("admin", "teacher", "student")
# 列表支持的全部类型
ALL_ROLES = ("admin", "teacher", "student", "visitor")
VISITOR_STATUSES = ("normal", "disabled")
NAME_MAX_LENGTH = 64


def list_users(role: str = "", page: int = 1, page_size: int = 20) -> dict:
    """按类型分页列出全部账号（管理员 / 教师 / 学生 / 游客）。

    管理员在个人空间管理用户时使用；返回账号、姓名、年级或职称、学院、状态，
    以及四种类型的全量计数（供页签显示）。role 为空时返回全部类型。
    """
    value = (role or "").strip()
    if value and value not in ALL_ROLES:
        raise AuthError(1001, "用户类型不正确")

    try:
        page = max(1, int(page))
        page_size = min(max(1, int(page_size)), 100)
    except (TypeError, ValueError):
        raise AuthError(1001, "分页参数不正确")

    counts = admin_store.count_accounts()
    items = admin_store.list_accounts(value or None, (page - 1) * page_size, page_size)
    total = counts[value] if value else sum(counts.values())
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "counts": counts,
        "items": items,
    }


def _clean(value) -> str:
    return (value or "").strip()


def create_user(payload: dict) -> dict:
    """新增一个管理员 / 教师 / 学生账号，并建好对应档案。

    管理员开通账号时使用；学生 / 教师必须提供姓名，学生同时补一条排课名单。
    初始密码统一取默认密码（DEFAULT_RESET_PASSWORD，默认 123456）。
    类型非法、账号为空 / 重复 / 格式不对、缺少姓名时抛 AuthError（code=1001）。
    """
    role = _clean(payload.get("role"))
    if role not in CREATE_ROLES:
        raise AuthError(1001, "只能新增管理员、教师或学生账号")

    username = _clean(payload.get("username"))
    if not USERNAME_RE.match(username):
        raise AuthError(1001, "账号需为 2–32 位字母、数字、下划线或短横线")

    name = _clean(payload.get("name"))
    if role in ("student", "teacher") and not name:
        raise AuthError(1001, "姓名不能为空")
    if len(name) > NAME_MAX_LENGTH:
        raise AuthError(1001, f"姓名不能超过 {NAME_MAX_LENGTH} 个字符")

    # 游客手机号也是登录名，避免出现「学生账号 = 某个游客手机号」
    if store.get_visitor_by_phone(username) is not None:
        raise AuthError(1001, "该账号已存在")

    grade = _clean(payload.get("grade")) if role == "student" else ""
    title = _clean(payload.get("title")) if role == "teacher" else ""
    department, department_id = _resolve_department(payload.get("department"))

    try:
        return admin_store.create_account(
            role=role,
            username=username,
            name=name,
            grade=grade,
            title=title,
            department=department,
            department_id=department_id,
            password_hash=store.hash_password(settings.default_reset_password()),
        )
    except ValueError:
        raise AuthError(1001, "该账号已存在")


def _resolve_department(value) -> tuple[str, str]:
    """学院名称 → (官方名称, department_id)；空值允许，未知名称报 1001。"""
    name = _clean(value)
    if not name:
        return "", ""
    try:
        department_id = departments.resolve(name)
    except departments.DepartmentError:
        raise AuthError(1001, f"未知学院：{name}")
    return departments.name_for(department_id), department_id


def update_user(user_id: str, payload: dict) -> dict:
    """修改账号档案：学生改姓名 / 年级 / 学院，教师改姓名 / 职称 / 学院，游客改启停状态。

    管理员在用户管理里编辑资料时使用；账号本身（学号 / 工号 / 手机号）不可改，
    管理员账号没有档案。目标不存在抛 AuthError(1004)，字段不合法抛 1001。
    """
    account = admin_store.get_account(user_id)
    if account is None:
        raise AuthError(1004, "账号不存在")

    role = account["role"]

    if role == "visitor":
        status = _clean(payload.get("status"))
        if status not in VISITOR_STATUSES:
            raise AuthError(1001, "状态只能是 normal 或 disabled")
        if not admin_store.update_visitor_status(user_id, status):
            raise AuthError(1004, "账号不存在")
        return admin_store.get_account(user_id)

    if role == "admin":
        raise AuthError(1001, "管理员账号没有可修改的档案信息")

    name = _clean(payload.get("name"))
    if not name:
        raise AuthError(1001, "姓名不能为空")
    if len(name) > NAME_MAX_LENGTH:
        raise AuthError(1001, f"姓名不能超过 {NAME_MAX_LENGTH} 个字符")

    if role == "student":
        department, department_id = _resolve_department(payload.get("department"))
        admin_store.update_student_profile(
            account["username"],
            name=name,
            grade=_clean(payload.get("grade")),
            department=department,
            department_id=department_id,
        )
    else:  # teacher
        department, department_id = _resolve_department(payload.get("department"))
        admin_store.update_teacher_profile(
            account["username"],
            name=name,
            title=_clean(payload.get("title")),
            department=department,
            department_id=department_id,
        )

    updated = admin_store.get_account(user_id)
    if updated is None:
        raise AuthError(1004, "账号不存在")
    return updated


def reset_user_password(user_id: str, current_user_id: str) -> dict:
    """把指定账号的密码重置为默认密码，并作废该账号全部登录态。

    管理员处理师生忘记密码时使用。不能重置自己的密码：
    管理员改自己的密码请走「修改个人信息」。
    目标不存在抛 AuthError(1004)，重置自己抛 1001。
    """
    if user_id == current_user_id:
        raise AuthError(1001, "不能重置自己的密码，请用「修改个人信息」")

    account = admin_store.get_account(user_id)
    if account is None:
        raise AuthError(1004, "账号不存在")

    new_password = settings.default_reset_password()
    if not store.update_password(
        user_id, account["role"], store.hash_password(new_password)
    ):
        raise AuthError(1004, "账号不存在")

    # 旧 token 全部作废：其它设备需要重新登录
    store.revoke_user_tokens(user_id)
    return {
        "user_id": user_id,
        "username": account["username"],
        "new_password": new_password,
    }


def delete_user(user_id: str, current_user_id: str) -> dict:
    """删除账号，并彻底清理会话、文档、选课记录、token、头像等关联数据。

    管理员在用户管理里删除账号时使用，删除后不可恢复。
    不能删除自己；目标不存在抛 AuthError(1004)，删自己抛 1001。
    返回各表的删除数量，便于调用方核对。
    """
    if user_id == current_user_id:
        raise AuthError(1001, "不能删除当前登录的账号")

    counts = admin_store.delete_account(user_id)
    if counts is None:
        raise AuthError(1004, "账号不存在")
    return {"user_id": user_id, "deleted": counts}
