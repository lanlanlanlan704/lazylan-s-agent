# 学院字典：20 个官方二级学院、名称解析、档案回填与用户学院查询。
# 英文用 department，避免 college 同时被理解成“大学”。

import logging

from app.auth import store
from app.auth.models import Department, StudentProfile, TeacherProfile
from app.database import Base, database_url, get_engine, get_session

logger = logging.getLogger(__name__)

DEFAULT_DEPARTMENTS = [
    "智能制造与能源工程学院",
    "自动化与电气工程学院",
    "计算机科学与技术学院",
    "人工智能与信息工程学院",
    "土木与建筑工程学院",
    "生物与化学工程学院",
    "环境与资源学院",
    "艺术设计与服装学院",
    "经济学院",
    "管理学院",
    "人文与外国语学院",
    "理学院",
    "中德学院",
    "中德工程师学院",
    "塞吉巴黎未来城市工程学院",
    "马克思主义学院",
    "体育部",
    "国际教育学院",
    "创新创业学院",
    "继续教育学院",
]

# 档案里可能出现的旧称；只映射能确认的，不猜
ALIASES = {
    "人工智能学院": "人工智能与信息工程学院",
    "外国语学院": "人文与外国语学院",
    # 排课演示数据里的旧写法，学校现行列表中没有独立学院
    "软件学院": "计算机科学与技术学院",
}

_schema_checked: set[str] = set()
_seeded: set[str] = set()


class DepartmentError(Exception):
    """学院名称无法识别。"""


def _columns(conn, table: str) -> set[str]:
    return {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}


def _has_table(conn, table: str) -> bool:
    row = conn.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def migrate_legacy() -> None:
    """升级旧库结构：档案的 college 列改名 department，并补 department_id。

    colleges 表 / college_id 列只在开发中间态出现过，没有进过任何提交，
    因此这里不处理它们。
    """
    url = database_url()
    if not url.startswith("sqlite"):
        return
    with get_engine().connect() as conn:
        for table in ("student_profiles", "teacher_profiles"):
            if not _has_table(conn, table):
                continue
            columns = _columns(conn, table)
            if "college" in columns and "department" not in columns:
                conn.exec_driver_sql(
                    f"ALTER TABLE {table} RENAME COLUMN college TO department"
                )
            columns = _columns(conn, table)
            if "department" not in columns:
                conn.exec_driver_sql(
                    f"ALTER TABLE {table} ADD COLUMN department TEXT NOT NULL DEFAULT ''"
                )
            if "department_id" not in columns:
                conn.exec_driver_sql(
                    f"ALTER TABLE {table} ADD COLUMN department_id TEXT NOT NULL DEFAULT ''"
                )
            if table == "student_profiles" and "credit_cap" not in columns:
                conn.exec_driver_sql(
                    "ALTER TABLE student_profiles "
                    "ADD COLUMN credit_cap REAL NOT NULL DEFAULT 25.0"
                )

        if _has_table(conn, "knowledge_files"):
            columns = _columns(conn, "knowledge_files")
            if "department_id" not in columns:
                conn.exec_driver_sql(
                    "ALTER TABLE knowledge_files ADD COLUMN department_id TEXT NOT NULL DEFAULT ''"
                )
        conn.commit()


def ensure_departments() -> None:
    """建表并写入缺失的学院（幂等），已有记录不改。"""
    url = database_url()
    if url not in _seeded:
        Base.metadata.create_all(bind=get_engine(), tables=[Department.__table__])
        with get_session() as session:
            existing = {row.name for row in session.query(Department).all()}
            for index, name in enumerate(DEFAULT_DEPARTMENTS, start=1):
                if name not in existing:
                    session.add(
                        Department(
                            department_id=f"c{index:02d}",
                            name=name,
                            sort_order=index,
                            active=1,
                        )
                    )
            session.commit()
        _seeded.add(url)


def ensure_profile_columns() -> None:
    """按名称 / 别名回填档案的 department_id，并统一官方名称。"""
    url = database_url()
    if url in _schema_checked:
        return
    _schema_checked.add(url)
    if not url.startswith("sqlite"):
        return

    with get_session() as session:
        _backfill(session, StudentProfile)
        _backfill(session, TeacherProfile)
        session.commit()


def _backfill(session, model) -> None:
    for row in session.query(model).all():
        name = (row.department or "").strip()
        if not name:
            continue
        try:
            department_id = resolve(name)
        except DepartmentError:
            logger.warning("unknown department in %s: %s", model.__tablename__, name)
            continue
        official = name_for(department_id)
        if row.department_id != department_id or row.department != official:
            row.department_id = department_id
            row.department = official or name


def resolve(value: str | None) -> str:
    """把学院 id 或名称（含旧称）解析成 department_id；不认识抛 DepartmentError。"""
    text = (value or "").strip()
    if not text:
        return ""
    ensure_departments()
    text = ALIASES.get(text, text)
    with get_session() as session:
        row = session.query(Department).filter(Department.department_id == text).first()
        if row is not None:
            return row.department_id
        row = session.query(Department).filter(Department.name == text).first()
        if row is not None:
            return row.department_id
    raise DepartmentError(f"未知学院：{text}")


def name_for(department_id: str | None) -> str:
    """department_id 转官方名称；空值或不存在返回空串。"""
    value = (department_id or "").strip()
    if not value:
        return ""
    ensure_departments()
    with get_session() as session:
        row = session.get(Department, value)
        return row.name if row is not None else ""


def list_departments() -> list[dict]:
    """启用中的学院，按 sort_order 排序。"""
    ensure_departments()
    with get_session() as session:
        rows = (
            session.query(Department)
            .filter(Department.active == 1)
            .order_by(Department.sort_order)
            .all()
        )
        return [{"department_id": row.department_id, "name": row.name} for row in rows]


def department_id_for_user(user: dict | None) -> str | None:
    """当前用户所属学院；管理员、游客或没有档案时返回 None。"""
    if not user:
        return None
    if user.get("role") in ("admin", "visitor"):
        return None
    profile = store.get_profile_for(user)
    if not profile:
        return None
    department_id = (profile.get("department_id") or "").strip()
    if department_id:
        return department_id
    try:
        return resolve(profile.get("department"))
    except DepartmentError:
        return None
