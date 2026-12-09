# 登录模块的数据模型：access token 和 refresh token。
# 表中只保存 token 的哈希，不保存明文。

from sqlalchemy import Float, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class _TokenColumns:
    """两个 token 表共有的字段定义。"""

    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    username: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False)


class AccessToken(_TokenColumns, Base):
    """短期访问令牌，前端只放内存。"""

    __tablename__ = "access_tokens"
    __table_args__ = (Index("idx_access_expires", "expires_at"),)


class RefreshToken(_TokenColumns, Base):
    """长期刷新令牌，通过 HttpOnly Cookie 传递。"""

    __tablename__ = "refresh_tokens"
    __table_args__ = (Index("idx_refresh_expires", "expires_at"),)


class StudentProfile(Base):
    """学生档案：学号、姓名、年级、学院、选课学分上限。"""

    __tablename__ = "student_profiles"

    student_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    grade: Mapped[str] = mapped_column(Text, nullable=False, default="")
    department: Mapped[str] = mapped_column(Text, nullable=False, default="")
    department_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    credit_cap: Mapped[float] = mapped_column(Float, nullable=False, default=25.0)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)


class TeacherProfile(Base):
    """教师档案：工号、姓名、职称、学院。"""

    __tablename__ = "teacher_profiles"

    teacher_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    department: Mapped[str] = mapped_column(Text, nullable=False, default="")
    department_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[float] = mapped_column(Float, nullable=False)


class User(Base):
    """登录账号：用户名唯一，库里只存加盐哈希，不存明文密码。"""

    __tablename__ = "users"

    __table_args__ = (Index("idx_users_username", "username", unique=True),)

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    username: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False, default="student")
    created_at: Mapped[float] = mapped_column(Float, nullable=False)


class Visitor(Base):
    """游客账号：校外人员自助注册，用手机号登录，与校内账号分表管理。"""

    __tablename__ = "visitors"

    __table_args__ = (Index("idx_visitors_phone", "phone", unique=True),)

    visitor_id: Mapped[str] = mapped_column(Text, primary_key=True)
    phone: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="normal")
    created_at: Mapped[float] = mapped_column(Float, nullable=False)


class UserAvatar(Base):
    """账号头像：每个账号最多一张，没有记录时用角色默认图。

    校内账号（u-xxx）和游客（v-xxx）共用这张表，按 user_id 关联。
    """

    __tablename__ = "user_avatars"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    stored_path: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)


class VisitorCode(Base):
    """游客注册验证码：一个手机号同时只保留一条，重新获取会覆盖旧的。"""

    __tablename__ = "visitor_codes"

    phone: Mapped[str] = mapped_column(Text, primary_key=True)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_at: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[float] = mapped_column(Float, nullable=False)


class Department(Base):
    """学院字典：20 条官方二级学院，供档案与知识文件引用。"""

    __tablename__ = "departments"

    department_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
