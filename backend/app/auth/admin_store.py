# 管理员用户管理的存储层：账号列表、档案读写、删除账号时的级联清理。
# 只做数据库 / 磁盘操作，规则校验放在 admin_service.py。

import time
from pathlib import Path

from sqlalchemy import func

from app.agent.chat.models import AgentChatRecord, AgentSession
from app.agent.documents.models import AgentFile
from app.agent.documents.store import workspace_root
from app.agent.memory.models import AgentUserMemory
from app.agent.schedule.models import ScheduleChoice, ScheduleEnrollment
from app.auth import settings, store
from app.auth.models import (
    AccessToken,
    RefreshToken,
    StudentProfile,
    TeacherProfile,
    User,
    UserAvatar,
    Visitor,
)
from app.database import get_session

# 列表排序：管理员 → 教师 → 学生 → 游客
ROLE_ORDER = {"admin": 0, "teacher": 1, "student": 2, "visitor": 3}


def _profile_fields(role: str, profile) -> dict:
    """把学生 / 教师档案拆成列表项需要的字段；没有档案时全部为 None。"""
    if profile is None:
        return {"name": None, "grade": None, "title": None, "department": None, "department_id": None}
    return {
        "name": profile.name,
        "grade": getattr(profile, "grade", None),
        "title": getattr(profile, "title", None),
        "department": profile.department,
        "department_id": getattr(profile, "department_id", None),
    }


def _user_item(row, student_profiles: dict, teacher_profiles: dict) -> dict:
    profile = None
    if row.role == "student":
        profile = student_profiles.get(row.username)
    elif row.role == "teacher":
        profile = teacher_profiles.get(row.username)
    return {
        "user_id": row.user_id,
        "username": row.username,
        "role": row.role,
        "status": "normal",
        "created_at": row.created_at,
        **_profile_fields(row.role, profile),
    }


def _visitor_item(row) -> dict:
    return {
        "user_id": row.visitor_id,
        "username": row.phone,
        "role": "visitor",
        "name": None,
        "grade": None,
        "title": None,
        "department": None,
        "department_id": None,
        "status": row.status,
        "created_at": row.created_at,
    }


def count_accounts() -> dict:
    """四种类型的账号总数，供列表返回和前端页签显示。"""
    counts = {"admin": 0, "teacher": 0, "student": 0, "visitor": 0}
    with get_session() as db:
        for role, number in (
            db.query(User.role, func.count(User.user_id)).group_by(User.role).all()
        ):
            if role in counts:
                counts[role] = int(number)
        counts["visitor"] = int(db.query(func.count(Visitor.visitor_id)).scalar() or 0)
    return counts


def list_accounts(role: str | None, offset: int, limit: int) -> list[dict]:
    """按类型取账号；role=None 时返回全部类型。

    先在内存里按「类型 + 账号」排序再切片，账号量级很小（课程项目），
    不需要给两种表做 UNION 查询。
    """
    with get_session() as db:
        users = []
        visitors = []
        if role != "visitor":
            query = db.query(User)
            if role:
                query = query.filter(User.role == role)
            users = query.all()
        if role in (None, "visitor"):
            visitors = db.query(Visitor).all()

        student_profiles = {
            row.student_id: row for row in db.query(StudentProfile).all()
        }
        teacher_profiles = {
            row.teacher_id: row for row in db.query(TeacherProfile).all()
        }
        items = [_user_item(row, student_profiles, teacher_profiles) for row in users]
        items += [_visitor_item(row) for row in visitors]

    items.sort(key=lambda item: (ROLE_ORDER.get(item["role"], 9), item["username"]))
    return items[offset : offset + limit]


def get_account(user_id: str) -> dict | None:
    """按 user_id 取账号（校内账号或游客），带档案字段；不存在返回 None。"""
    with get_session() as db:
        row = db.get(User, user_id)
        if row is not None:
            profile = None
            if row.role == "student":
                profile = db.get(StudentProfile, row.username)
            elif row.role == "teacher":
                profile = db.get(TeacherProfile, row.username)
            return {
                "user_id": row.user_id,
                "username": row.username,
                "role": row.role,
                "status": "normal",
                "created_at": row.created_at,
                **_profile_fields(row.role, profile),
            }
        visitor = db.get(Visitor, user_id)
        return _visitor_item(visitor) if visitor is not None else None


def _next_user_id(db) -> str:
    """生成没被占用的 user_id；与 auth/store.py 的口径保持一致。"""
    return store._next_user_id(db)


def create_account(
    role: str,
    username: str,
    name: str,
    grade: str,
    title: str,
    department: str,
    department_id: str,
    password_hash: str,
) -> dict:
    """新建账号；学生 / 教师同时建档案。

    用户名已存在时抛 ValueError，由能力层翻译成 1001。
    """
    now = time.time()

    with get_session() as db:
        if db.query(User).filter(User.username == username).first() is not None:
            raise ValueError(f"用户名已存在：{username}")

        user = User(
            user_id=_next_user_id(db),
            username=username,
            password_hash=password_hash,
            role=role,
            created_at=now,
        )
        db.add(user)

        if role == "student":
            db.add(
                StudentProfile(
                    student_id=username,
                    name=name,
                    grade=grade,
                    department=department,
                    department_id=department_id,
                    credit_cap=25.0,
                    created_at=now,
                )
            )
        elif role == "teacher":
            db.add(
                TeacherProfile(
                    teacher_id=username,
                    name=name,
                    title=title,
                    department=department,
                    department_id=department_id,
                    created_at=now,
                )
            )

        db.commit()
        return {
            "user_id": user.user_id,
            "username": user.username,
            "role": user.role,
            "status": "normal",
            "created_at": user.created_at,
            "name": name or None,
            "grade": grade or None,
            "title": title or None,
            "department": department or None,
            "department_id": department_id or None,
        }


def update_student_profile(
    student_id: str, name: str, grade: str, department: str, department_id: str = ""
) -> None:
    """改写学生档案；账号还没有档案时补一条。

    学分上限不在这个接口里改。
    """
    with get_session() as db:
        profile = db.get(StudentProfile, student_id)
        if profile is None:
            db.add(
                StudentProfile(
                    student_id=student_id,
                    name=name,
                    grade=grade,
                    department=department,
                    department_id=department_id,
                    created_at=time.time(),
                )
            )
        else:
            profile.name = name
            profile.grade = grade
            profile.department = department
            profile.department_id = department_id
        db.commit()


def update_teacher_profile(
    teacher_id: str, name: str, title: str, department: str, department_id: str = ""
) -> None:
    """改写教师档案；账号还没有档案时补一条。"""
    with get_session() as db:
        profile = db.get(TeacherProfile, teacher_id)
        if profile is None:
            db.add(
                TeacherProfile(
                    teacher_id=teacher_id,
                    name=name,
                    title=title,
                    department=department,
                    department_id=department_id,
                    created_at=time.time(),
                )
            )
        else:
            profile.name = name
            profile.title = title
            profile.department = department
            profile.department_id = department_id
        db.commit()


def update_visitor_status(visitor_id: str, status: str) -> bool:
    """启用 / 停用游客账号；不存在返回 False。"""
    with get_session() as db:
        row = db.get(Visitor, visitor_id)
        if row is None:
            return False
        row.status = status
        db.commit()
        return True


def delete_account(user_id: str) -> dict | None:
    """删除账号并清理全部关联数据；返回各表删除数量，账号不存在返回 None。

    磁盘文件在事务提交后删除：文档必须落在工作区根目录内才删，
    越界的记录只删库里的行（与 documents/store.py 的安全口径一致）。
    """
    with get_session() as db:
        user = db.get(User, user_id)
        visitor = None if user is not None else db.get(Visitor, user_id)
        if user is None and visitor is None:
            return None

        username = user.username if user is not None else visitor.phone
        role = user.role if user is not None else "visitor"

        file_rows = db.query(AgentFile).filter(AgentFile.user_id == user_id).all()
        stored_paths = [row.stored_path for row in file_rows]
        avatar = db.get(UserAvatar, user_id)
        avatar_name = Path(avatar.stored_path).name if avatar is not None else None

        counts = {
            "access_tokens": db.query(AccessToken)
            .filter(AccessToken.user_id == user_id)
            .delete(synchronize_session=False),
            "refresh_tokens": db.query(RefreshToken)
            .filter(RefreshToken.user_id == user_id)
            .delete(synchronize_session=False),
            "chat_records": db.query(AgentChatRecord)
            .filter(AgentChatRecord.user_id == user_id)
            .delete(synchronize_session=False),
            "sessions": db.query(AgentSession)
            .filter(AgentSession.user_id == user_id)
            .delete(synchronize_session=False),
            "user_memories": db.query(AgentUserMemory)
            .filter(AgentUserMemory.user_id == user_id)
            .delete(synchronize_session=False),
            "files": db.query(AgentFile)
            .filter(AgentFile.user_id == user_id)
            .delete(synchronize_session=False),
        }

        if avatar is not None:
            db.delete(avatar)

        if role == "student":
            counts["schedule_choices"] = (
                db.query(ScheduleChoice)
                .filter(ScheduleChoice.student_id == username)
                .delete(synchronize_session=False)
            )
            counts["schedule_enrollments"] = (
                db.query(ScheduleEnrollment)
                .filter(ScheduleEnrollment.student_id == username)
                .delete(synchronize_session=False)
            )
            profile = db.get(StudentProfile, username)
            if profile is not None:
                db.delete(profile)
        elif role == "teacher":
            profile = db.get(TeacherProfile, username)
            if profile is not None:
                db.delete(profile)

        if user is not None:
            db.delete(user)
        else:
            db.delete(visitor)
        db.commit()

    # 事务外删磁盘：文档 + 头像
    root = workspace_root().resolve()
    directories: set[Path] = set()
    for stored in stored_paths:
        candidate = (root / stored).resolve()
        if candidate != root and root in candidate.parents:
            candidate.unlink(missing_ok=True)
            directories.add(candidate.parent)
    for directory in directories:
        # 只清理变空的用户目录
        if directory.exists() and not any(directory.iterdir()):
            directory.rmdir()

    if avatar_name:
        (settings.avatar_dir() / avatar_name).unlink(missing_ok=True)

    counts["avatar"] = 1 if avatar_name else 0
    return counts
