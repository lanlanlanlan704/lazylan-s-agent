# 会话存储：SQLAlchemy + 公共数据库（backend/data/campus.db）。
# 只存 token 的 SHA-256 哈希，数据库泄露也拿不到可用的 token。

import hashlib
import secrets
import time

from app.auth import settings
from app.auth.models import (
    AccessToken,
    RefreshToken,
    StudentProfile,
    TeacherProfile,
    User,
    UserAvatar,
    Visitor,
    VisitorCode,
)
from app.database import get_session


def hash_token(raw: str) -> str:
    """token 入库前统一做 SHA-256，库里不存明文。"""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def _insert_access(db, user: dict, now: float) -> str:
    """生成 access token，存哈希，返回明文给调用方。"""
    token = new_token()
    db.add(
        AccessToken(
            token_hash=hash_token(token),
            user_id=user["user_id"],
            username=user["username"],
            role=user["role"],
            created_at=now,
            expires_at=now + settings.ACCESS_TOKEN_EXPIRE_SECONDS,
        )
    )
    return token


def _insert_refresh(db, user: dict, now: float) -> str:
    """生成 refresh token，存哈希，返回明文给调用方。"""
    token = new_token()
    db.add(
        RefreshToken(
            token_hash=hash_token(token),
            user_id=user["user_id"],
            username=user["username"],
            role=user["role"],
            created_at=now,
            expires_at=now + settings.REFRESH_TOKEN_EXPIRE_SECONDS,
        )
    )
    return token


def _user_dict(row) -> dict:
    return {"user_id": row.user_id, "username": row.username, "role": row.role}


def create_session(user: dict) -> tuple[str, str]:
    """登录成功：创建一对 access / refresh token。"""
    now = time.time()
    with get_session() as db:
        # 顺手清理过期记录，避免表无限增长
        db.query(AccessToken).filter(AccessToken.expires_at < now).delete()
        db.query(RefreshToken).filter(RefreshToken.expires_at < now).delete()
        access = _insert_access(db, user, now)
        refresh = _insert_refresh(db, user, now)
        db.commit()
    return access, refresh


def verify_access_token(raw: str | None) -> dict | None:
    """校验 access token，有效则返回用户信息。"""
    if not raw:
        return None

    now = time.time()
    token_hash = hash_token(raw)
    with get_session() as db:
        row = db.get(AccessToken, token_hash)
        if row is None:
            return None
        if row.expires_at < now:
            db.delete(row)
            db.commit()
            return None
        return _user_dict(row)


def rotate_refresh_token(raw: str | None) -> tuple[str, str, dict] | None:
    """用 refresh token 换新的一对 token（轮换：旧 refresh 立即删除）。"""
    if not raw:
        return None

    now = time.time()
    token_hash = hash_token(raw)
    with get_session() as db:
        row = db.get(RefreshToken, token_hash)
        if row is None or row.expires_at < now:
            return None

        user = _user_dict(row)
        db.delete(row)
        access = _insert_access(db, user, now)
        refresh = _insert_refresh(db, user, now)
        db.commit()

    return access, refresh, user


def revoke_refresh_token(raw: str | None) -> None:
    """登出：删除 refresh token，使其立即失效。"""
    if not raw:
        return
    with get_session() as db:
        row = db.get(RefreshToken, hash_token(raw))
        if row is not None:
            db.delete(row)
            db.commit()


def revoke_access_token(raw: str | None) -> None:
    """登出：立即作废当前 access token，不用等它自然过期。"""
    if not raw:
        return
    with get_session() as db:
        row = db.get(AccessToken, hash_token(raw))
        if row is not None:
            db.delete(row)
            db.commit()


def revoke_user_tokens(user_id: str) -> None:
    """作废某个账号的全部会话：重置密码后，其它设备上的登录态一并失效。"""
    if not user_id:
        return
    with get_session() as db:
        db.query(AccessToken).filter(AccessToken.user_id == user_id).delete()
        db.query(RefreshToken).filter(RefreshToken.user_id == user_id).delete()
        db.commit()


# ---------------------------------------------------------------- 学生档案


# 演示学生：库里没有任何档案时写入一条，方便直接用学号登录后看扉页效果
DEMO_STUDENT = {
    "student_id": "222608854005",
    "name": "牛旭东",
    "grade": "2026级",
    "department": "计算机科学与技术学院",
    "department_id": "c03",
}


def ensure_demo_student() -> None:
    """表里一条学生档案都没有时，写入演示学生（幂等）。"""
    with get_session() as db:
        if db.query(StudentProfile).count():
            return
        db.add(StudentProfile(created_at=time.time(), **DEMO_STUDENT))
        db.commit()


def get_student_profile(student_id: str) -> dict | None:
    """按学号取学生档案；没有就返回 None。"""
    if not student_id:
        return None
    ensure_demo_student()
    with get_session() as db:
        row = db.get(StudentProfile, student_id)
        if row is None:
            return None
        return {
            "student_id": row.student_id,
            "name": row.name,
            "grade": row.grade,
            "department": row.department,
            "department_id": row.department_id,
            "credit_cap": row.credit_cap,
        }


def list_student_profiles() -> list[dict]:
    """全部学生档案；排课模块据此取学生姓名、学院和学分上限。"""
    ensure_demo_student()
    with get_session() as db:
        rows = db.query(StudentProfile).order_by(StudentProfile.student_id).all()
        return [
            {
                "student_id": row.student_id,
                "name": row.name,
                "grade": row.grade,
                "department": row.department,
                "department_id": row.department_id,
                "credit_cap": row.credit_cap,
            }
            for row in rows
        ]


def upsert_student_profile(
    student_id: str,
    name: str,
    grade: str = "",
    department: str = "",
    department_id: str = "",
    credit_cap: float | None = None,
) -> dict:
    """新增或更新学生档案；`credit_cap` 为 None 时保留原值。"""
    with get_session() as db:
        row = db.get(StudentProfile, student_id)
        if row is None:
            row = StudentProfile(student_id=student_id, created_at=time.time())
            db.add(row)
        row.name = name
        if grade:
            row.grade = grade
        if department:
            row.department = department
        if department_id:
            row.department_id = department_id
        if credit_cap is not None:
            row.credit_cap = credit_cap
        db.commit()
        db.refresh(row)
        return {
            "student_id": row.student_id,
            "name": row.name,
            "grade": row.grade,
            "department": row.department,
            "department_id": row.department_id,
            "credit_cap": row.credit_cap,
        }


def count_student_profiles() -> int:
    ensure_demo_student()
    with get_session() as db:
        return int(db.query(StudentProfile).count())


# ---------------------------------------------------------------- 教师档案


# 演示教师：库里没有任何档案时写入一条，先留个能查到的样本
DEMO_TEACHER = {
    "teacher_id": "t001",
    "name": "王老师",
    "title": "副教授",
    "department": "计算机科学与技术学院",
    "department_id": "c03",
}


def ensure_demo_teacher() -> None:
    """表里一条教师档案都没有时，写入演示教师（幂等）。"""
    with get_session() as db:
        if db.query(TeacherProfile).count():
            return
        db.add(TeacherProfile(created_at=time.time(), **DEMO_TEACHER))
        db.commit()


def get_teacher_profile(teacher_id: str) -> dict | None:
    """按工号取教师档案；没有就返回 None。"""
    if not teacher_id:
        return None
    ensure_demo_teacher()
    with get_session() as db:
        row = db.get(TeacherProfile, teacher_id)
        if row is None:
            return None
        return {
            "teacher_id": row.teacher_id,
            "name": row.name,
            "title": row.title,
            "department": row.department,
            "department_id": row.department_id,
        }


def list_teacher_profiles() -> list[dict]:
    """全部教师档案；用于与 users 表做关联同步。"""
    ensure_demo_teacher()
    with get_session() as db:
        rows = db.query(TeacherProfile).order_by(TeacherProfile.teacher_id).all()
        return [
            {
                "teacher_id": row.teacher_id,
                "name": row.name,
                "title": row.title,
                "department": row.department,
                "department_id": row.department_id,
            }
            for row in rows
        ]


def ensure_teacher_profile(
    teacher_id: str, name: str, title: str = "", department: str = ""
) -> dict:
    """教师档案不存在时补一条；已存在则不改（幂等，用于演示数据）。

    与 `sync_teachers` 的分工：这里只建档案，账号由 sync_teachers 统一补齐。
    """
    with get_session() as db:
        row = db.get(TeacherProfile, teacher_id)
        if row is None:
            from app.auth import departments

            try:
                department_id = departments.resolve(department)
            except departments.DepartmentError:
                department_id = ""
            row = TeacherProfile(
                teacher_id=teacher_id,
                name=name,
                title=title,
                department=department,
                department_id=department_id,
                created_at=time.time(),
            )
            db.add(row)
            db.commit()
            db.refresh(row)
        return {
            "teacher_id": row.teacher_id,
            "name": row.name,
            "title": row.title,
            "department": row.department,
            "department_id": row.department_id,
        }


def sync_teachers(default_password: str) -> dict:
    """把 `users`（role=teacher）与 `teacher_profiles` 按工号双向补齐。

    - 有教师账号、没有档案：补一条档案，姓名先用工号占位；
    - 有档案、没有账号：建一个教师账号，用户名就是工号，密码取默认值。

    两个方向都以「工号」为关联键，幂等；已存在的一边不会被覆盖。
    """
    ensure_initial_users()
    created_profiles = 0
    created_users = 0

    with get_session() as db:
        profiles = {row.teacher_id: row for row in db.query(TeacherProfile).all()}
        teachers = {
            row.username: row
            for row in db.query(User).filter(User.role == "teacher").all()
        }

        for username in teachers:
            if username not in profiles:
                db.add(
                    TeacherProfile(
                        teacher_id=username,
                        name=username,
                        title="",
                        department="",
                        created_at=time.time(),
                    )
                )
                created_profiles += 1

        for teacher_id, profile in profiles.items():
            if teacher_id in teachers:
                continue
            db.add(
                User(
                    user_id=_next_user_id(db),
                    username=teacher_id,
                    password_hash=hash_password(default_password),
                    role="teacher",
                    created_at=time.time(),
                )
            )
            created_users += 1

        db.commit()

    return {"profiles_created": created_profiles, "users_created": created_users}


def get_profile_for(user: dict) -> dict | None:
    """按账号角色取对应的档案：学生查 `student_profiles`，教师查 `teacher_profiles`。

    管理员、游客没有档案，返回 None。档案里的姓名用于个人空间显示。
    """
    role = (user or {}).get("role")
    username = (user or {}).get("username") or ""
    if role == "student":
        return get_student_profile(username)
    if role == "teacher":
        return get_teacher_profile(username)
    return None


# ---------------------------------------------------------------- 用户账号

# 首次启动写入的初始账号（密码都是 123456）：管理员、只读、学号学生
INITIAL_USERS = [
    {"user_id": "u-001", "username": "admin", "password": "123456", "role": "admin"},
    {"user_id": "u-003", "username": "222608854005", "password": "123456", "role": "student"},
]

_PBKDF2_ROUNDS = 120_000


def hash_password(password: str) -> str:
    """加盐哈希，存成 "salt$hash"，库里不出现明文。"""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), _PBKDF2_ROUNDS
    ).hex()
    return f"{salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    """校验密码；格式不对一律当失败，不抛异常。"""
    try:
        salt, digest = stored.split("$", 1)
        expected = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt), _PBKDF2_ROUNDS
        ).hex()
    except (ValueError, AttributeError):
        return False
    return secrets.compare_digest(expected, digest)


def ensure_initial_users() -> None:
    """user 表为空时写入初始账号（幂等）。"""
    with get_session() as db:
        if db.query(User).count():
            return
        for item in INITIAL_USERS:
            db.add(
                User(
                    user_id=item["user_id"],
                    username=item["username"],
                    password_hash=hash_password(item["password"]),
                    role=item["role"],
                    created_at=time.time(),
                )
            )
        db.commit()


def get_user_by_username(username: str) -> dict | None:
    """按用户名取账号；空表时先写入初始账号。"""
    if not username:
        return None
    ensure_initial_users()
    with get_session() as db:
        row = db.query(User).filter(User.username == username).first()
        if row is None:
            return None
        return {
            "user_id": row.user_id,
            "username": row.username,
            "password_hash": row.password_hash,
            "role": row.role,
        }


def _next_user_id(db) -> str:
    """生成没被占用的 user_id：从 u-001 起取第一个空位。

    同一个会话里连续建多个账号时，未提交的新对象也要算进已占用，
    否则会拿到重复的 user_id（autoflush=False，查询看不到待插入的行）。
    """
    used = {row.user_id for row in db.query(User).all()}
    used |= {obj.user_id for obj in db.new if isinstance(obj, User)}
    number = 1
    while f"u-{number:03d}" in used:
        number += 1
    return f"u-{number:03d}"


def create_user(username: str, password: str, role: str = "student") -> dict:
    """新建账号；用户名已存在时抛 ValueError。"""
    ensure_initial_users()
    with get_session() as db:
        if db.query(User).filter(User.username == username).first() is not None:
            raise ValueError(f"用户名已存在：{username}")
        row = User(
            user_id=_next_user_id(db),
            username=username,
            password_hash=hash_password(password),
            role=role,
            created_at=time.time(),
        )
        db.add(row)
        db.commit()
        return {"user_id": row.user_id, "username": row.username, "role": row.role}


# ---------------------------------------------------------------- 游客账号
# 游客是校外人员，单独一张表管理，id 用 v- 前缀，和校内账号的 u- 不冲突。


def get_visitor_by_phone(phone: str) -> dict | None:
    """按手机号取游客账号；没有就返回 None。"""
    if not phone:
        return None
    with get_session() as db:
        row = db.query(Visitor).filter(Visitor.phone == phone).first()
        if row is None:
            return None
        return {
            "visitor_id": row.visitor_id,
            "phone": row.phone,
            "password_hash": row.password_hash,
            "status": row.status,
        }


def create_visitor(phone: str, password: str) -> dict:
    """新建游客账号，返回统一身份 {user_id, username, role}。

    手机号已存在时抛 ValueError。
    """
    with get_session() as db:
        if db.query(Visitor).filter(Visitor.phone == phone).first() is not None:
            raise ValueError(f"手机号已注册：{phone}")
        used = {r.visitor_id for r in db.query(Visitor).all()}
        number = 1
        while f"v-{number:03d}" in used:
            number += 1
        row = Visitor(
            visitor_id=f"v-{number:03d}",
            phone=phone,
            password_hash=hash_password(password),
            status="normal",
            created_at=time.time(),
        )
        db.add(row)
        db.commit()
        return {"user_id": row.visitor_id, "username": row.phone, "role": "visitor"}


# ---------------------------------------------------------------- 游客验证码


def save_visitor_code(phone: str, code: str, sent_at: float, expires_at: float) -> None:
    """写入或覆盖某个手机号的验证码（同一手机号只保留最新一条）。"""
    with get_session() as db:
        row = db.get(VisitorCode, phone)
        if row is None:
            db.add(
                VisitorCode(
                    phone=phone,
                    code=code,
                    attempts=0,
                    sent_at=sent_at,
                    expires_at=expires_at,
                )
            )
        else:
            row.code = code
            row.attempts = 0
            row.sent_at = sent_at
            row.expires_at = expires_at
        db.commit()


def get_visitor_code(phone: str) -> dict | None:
    """取某个手机号当前的验证码记录；没有就返回 None。"""
    with get_session() as db:
        row = db.get(VisitorCode, phone)
        if row is None:
            return None
        return {
            "phone": row.phone,
            "code": row.code,
            "attempts": row.attempts,
            "sent_at": row.sent_at,
            "expires_at": row.expires_at,
        }


def increase_code_attempts(phone: str) -> None:
    """记一次输错，用于限制爆破。

    用 SQL 原子自增，避免并发输错时"读出来 +1 再写回"丢次数。
    """
    with get_session() as db:
        db.query(VisitorCode).filter(VisitorCode.phone == phone).update(
            {VisitorCode.attempts: VisitorCode.attempts + 1},
            synchronize_session=False,
        )
        db.commit()


def delete_expired_codes(now: float | None = None) -> int:
    """删掉所有已过期的验证码记录，返回删除条数。

    发码时顺手清理，避免"发了码再也没人用"的记录一直堆在表里。
    不做定时任务：项目单机运行、量级小，每次发码扫一遍已经足够。
    """
    value = time.time() if now is None else now
    with get_session() as db:
        deleted = (
            db.query(VisitorCode)
            .filter(VisitorCode.expires_at < value)
            .delete(synchronize_session=False)
        )
        db.commit()
    return int(deleted)


def delete_visitor_code(phone: str) -> None:
    """作废验证码（注册成功或需要重发时）。"""
    with get_session() as db:
        row = db.get(VisitorCode, phone)
        if row is not None:
            db.delete(row)
            db.commit()


# ---------------------------------------------------------------- 个人信息


def get_avatar(user_id: str) -> dict | None:
    """取账号头像记录；没上传过返回 None。"""
    with get_session() as db:
        row = db.get(UserAvatar, user_id)
        if row is None:
            return None
        return {
            "user_id": row.user_id,
            "stored_path": row.stored_path,
            "updated_at": row.updated_at,
        }


def save_avatar(user_id: str, stored_path: str) -> float:
    """写入或覆盖账号头像记录，返回更新时间。"""
    now = time.time()
    with get_session() as db:
        row = db.get(UserAvatar, user_id)
        if row is None:
            db.add(UserAvatar(user_id=user_id, stored_path=stored_path, updated_at=now))
        else:
            row.stored_path = stored_path
            row.updated_at = now
        db.commit()
    return now


def update_password(user_id: str, role: str, password_hash: str) -> bool:
    """改写密码哈希：游客在 visitors 表，其余角色在 users 表。"""
    with get_session() as db:
        row = db.get(Visitor, user_id) if role == "visitor" else db.get(User, user_id)
        if row is None:
            return False
        row.password_hash = password_hash
        db.commit()
        return True
