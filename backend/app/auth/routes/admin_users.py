# 管理员用户管理接口（契约 6.12–6.16）。
# 路由只做参数解析、鉴权依赖与统一响应包装；规则在 admin_service.py。

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.auth import admin_service, security
from app.auth.service import AuthError

router = APIRouter(prefix="/admin/users", tags=["auth-admin"])


class UserCreateRequest(BaseModel):
    role: str
    username: str
    name: str = ""
    grade: str = ""
    title: str = ""
    department: str = ""


class UserUpdateRequest(BaseModel):
    name: str | None = None
    grade: str | None = None
    title: str | None = None
    department: str | None = None
    status: str | None = None


def current_admin(request: Request) -> dict:
    """当前登录的管理员；未登录抛 1002，非管理员抛 1003。

    由全局 AuthError 处理器翻译成统一响应壳，接口里不用自己判断。
    """
    user = security.get_current_user(request)
    if user is None:
        raise AuthError(1002, "未登录或登录已过期")
    if user.get("role") != "admin":
        raise AuthError(1003, "无权限")
    return user


def ok(data=None) -> dict:
    """成功响应壳。"""
    return {"code": 0, "message": "ok", "data": data}


@router.get("")
def list_users(
    role: str = "",
    page: int = 1,
    page_size: int = 20,
    admin: dict = Depends(current_admin),
):
    """管理员查看全部账号，按类型过滤并分页。"""
    return ok(admin_service.list_users(role, page, page_size))


@router.post("")
def create_user(req: UserCreateRequest, admin: dict = Depends(current_admin)):
    """新增管理员 / 教师 / 学生账号，密码为默认重置密码。"""
    return ok(admin_service.create_user(req.model_dump()))


@router.patch("/{user_id}")
def update_user(
    user_id: str,
    req: UserUpdateRequest,
    admin: dict = Depends(current_admin),
):
    """修改学生 / 教师档案，或启用停用游客账号。"""
    return ok(admin_service.update_user(user_id, req.model_dump()))


@router.post("/{user_id}/reset-password")
def reset_password(user_id: str, admin: dict = Depends(current_admin)):
    """把指定账号的密码重置为默认密码，并作废其全部登录态。"""
    return ok(admin_service.reset_user_password(user_id, admin["user_id"]))


@router.delete("/{user_id}")
def delete_user(user_id: str, admin: dict = Depends(current_admin)):
    """删除账号，并清理会话、文档、选课等关联数据。"""
    return ok(admin_service.delete_user(user_id, admin["user_id"]))
