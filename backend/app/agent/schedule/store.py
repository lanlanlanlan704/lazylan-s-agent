# 排课的存储层：课程与排课记录的读写，以及教室/教师冲突检查。

import time

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from app.agent.schedule.models import (
    ScheduleChoice,
    ScheduleCourse,
    ScheduleEnrollment,
    ScheduleEntry,
)
from app.auth import departments
from app.auth import store as auth_store
from app.database import get_session

MAX_PERIOD = 12
MAX_WEEKDAY = 7


_schema_checked: set[str] = set()


def ensure_schema() -> None:
    """给旧库补列、删列和迁移（项目没有迁移工具，只处理 SQLite）。

    - 补 `schedule_courses.capacity` / `teacher_id` / `department_id`
    - 删 `schedule_courses.class_name`
    - 把排课学生表里的学分上限搬进 `student_profiles.credit_cap`，然后删表
    """
    from app.database import database_url, get_engine

    url = database_url()
    if url in _schema_checked:
        return
    _schema_checked.add(url)
    if not url.startswith("sqlite"):
        return

    with get_engine().connect() as conn:
        columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(schedule_courses)")}
        if columns and "capacity" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE schedule_courses ADD COLUMN capacity INTEGER NOT NULL DEFAULT 60"
            )
            conn.commit()
        if columns and "teacher_id" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE schedule_courses ADD COLUMN teacher_id TEXT NOT NULL DEFAULT ''"
            )
            conn.commit()
        if columns and "department_id" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE schedule_courses ADD COLUMN department_id TEXT NOT NULL DEFAULT ''"
            )
            conn.commit()

        # 排课学生表不再单独存在：学分上限搬到 student_profiles
        tables = {
            row[0]
            for row in conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        # 开课学院：旧库按任课教师的学院回填
        if "teacher_profiles" in tables:
            conn.exec_driver_sql(
                "UPDATE schedule_courses SET department_id = ("
                "SELECT department_id FROM teacher_profiles "
                "WHERE teacher_profiles.teacher_id = schedule_courses.teacher_id"
                ") WHERE department_id = '' AND teacher_id != ''"
            )
            conn.commit()

        old_tables = [
            name
            for name in ("schedule_students", "schedule_student_limits")
            if name in tables
        ]
        if old_tables:
            profile_columns = {
                row[1] for row in conn.exec_driver_sql("PRAGMA table_info(student_profiles)")
            }
            if profile_columns and "credit_cap" not in profile_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE student_profiles "
                    "ADD COLUMN credit_cap REAL NOT NULL DEFAULT 25.0"
                )
            for old in old_tables:
                conn.exec_driver_sql(
                    "INSERT OR IGNORE INTO student_profiles "
                    "(student_id, name, grade, department, department_id, credit_cap, created_at) "
                    "SELECT student_id, name, '', COALESCE(major, ''), '', "
                    f"COALESCE(credit_cap, 25.0), ? FROM {old}",
                    (time.time(),),
                )
                conn.exec_driver_sql(
                    "UPDATE student_profiles SET credit_cap = ("
                    f"SELECT COALESCE(credit_cap, 25.0) FROM {old} "
                    f"WHERE {old}.student_id = student_profiles.student_id"
                    ") WHERE student_id IN (SELECT student_id FROM " + old + ")"
                )
                conn.exec_driver_sql(f"DROP TABLE {old}")
            conn.commit()

        # 去掉课程上的班级列
        course_columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(schedule_courses)")
        }
        if "class_name" in course_columns:
            conn.exec_driver_sql("ALTER TABLE schedule_courses DROP COLUMN class_name")
            conn.commit()

        # 选课记录不允许同一学生同一课程出现两条：并发下也挡住
        try:
            conn.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_schedule_enrollments_student_course "
                "ON schedule_enrollments(student_id, course_id)"
            )
            conn.commit()
        except Exception:
            # 表还不存在（极少数初始化顺序）时跳过，建表后下次启动会补上
            pass


class ScheduleConflict(Exception):
    """排课冲突：同一时段被教室或教师占用。"""

    def __init__(self, message: str, conflicts: list[dict] | None = None):
        super().__init__(message)
        self.message = message
        self.conflicts = conflicts or []


def _teacher_map() -> dict[str, dict]:
    """工号 → 教师档案；课程里的 teacher_id 靠它解析姓名 / 职称 / 学院。"""
    return {item["teacher_id"]: item for item in auth_store.list_teacher_profiles()}


def _teacher_info(course: ScheduleCourse | None, teachers: dict[str, dict] | None) -> dict:
    if course is None:
        return {}
    mapping = teachers if teachers is not None else _teacher_map()
    return mapping.get((course.teacher_id or "").strip()) or {}


def _teacher_name(course: ScheduleCourse | None, teachers: dict[str, dict] | None) -> str:
    """教师姓名：优先取教师档案，旧数据没有关联时回退 teacher 文本字段。"""
    if course is None:
        return ""
    return _teacher_info(course, teachers).get("name") or course.teacher or ""


def _course_dict(row: ScheduleCourse, teachers: dict[str, dict] | None = None) -> dict:
    info = _teacher_info(row, teachers)
    return {
        "course_id": row.course_id,
        "name": row.name,
        "teacher_id": row.teacher_id or "",
        "teacher": info.get("name") or row.teacher,
        "teacher_title": info.get("title", ""),
        "teacher_college": info.get("department", ""),
        "department_id": row.department_id or "",
        "department_name": departments.name_for(row.department_id),
        "credits": row.credits,
        "weeks": row.weeks,
        "periods_per_week": row.periods_per_week,
        "capacity": row.capacity,
    }


def _entry_dict(
    entry: ScheduleEntry,
    course: ScheduleCourse | None,
    teachers: dict[str, dict] | None = None,
) -> dict:
    return {
        "entry_id": entry.entry_id,
        "course_id": entry.course_id,
        "course_name": course.name if course else entry.course_id,
        "teacher": _teacher_name(course, teachers),
        "weekday": entry.weekday,
        "start_period": entry.start_period,
        "end_period": entry.end_period,
        "room": entry.room,
    }


def upsert_course(
    course_id: str,
    name: str,
    teacher: str,
    credits: float = 3.0,
    weeks: str = "1-16",
    periods_per_week: int = 1,
    capacity: int = 60,
    teacher_id: str = "",
    department_id: str = "",
) -> dict:
    """新增或更新一门课程（seed 与调试用）。

    `teacher_id` 是任课教师工号，关联教师档案；传入时姓名以档案为准，
    `teacher` 只作为旧库 / 未关联课程的回退显示。
    `department_id` 是开课学院，留空时继承任课教师的学院。
    """
    ensure_schema()
    teacher_id = (teacher_id or "").strip()
    department_id = (department_id or "").strip()
    if not department_id and teacher_id:
        profile = auth_store.get_teacher_profile(teacher_id) or {}
        department_id = profile.get("department_id", "")
    if teacher_id and not teacher:
        teacher = _teacher_map().get(teacher_id, {}).get("name", "")
    with get_session() as db:
        row = db.get(ScheduleCourse, course_id)
        if row is None:
            row = ScheduleCourse(course_id=course_id)
            db.add(row)
        row.name = name
        row.teacher = teacher
        row.teacher_id = teacher_id
        row.department_id = department_id
        row.credits = credits
        row.weeks = weeks
        row.periods_per_week = periods_per_week
        row.capacity = capacity
        db.commit()
        db.refresh(row)
        return _course_dict(row)


def set_course_teacher(course_id: str, teacher_id: str, teacher_name: str = "") -> dict | None:
    """只改课程的任课教师关联，不动名称 / 学分等其它字段（旧库回填用）。"""
    ensure_schema()
    with get_session() as db:
        row = db.get(ScheduleCourse, course_id)
        if row is None:
            return None
        row.teacher_id = (teacher_id or "").strip()
        if teacher_name:
            row.teacher = teacher_name
        if not row.department_id and row.teacher_id:
            profile = auth_store.get_teacher_profile(row.teacher_id) or {}
            row.department_id = profile.get("department_id", "")
        db.commit()
        db.refresh(row)
        return _course_dict(row)


def get_course(course_id: str) -> dict | None:
    ensure_schema()
    with get_session() as db:
        row = db.get(ScheduleCourse, course_id)
        if row is None:
            return None
        return _course_dict(row, _teacher_map())


def list_courses() -> list[dict]:
    from sqlalchemy import func

    ensure_schema()

    with get_session() as db:
        rows = db.query(ScheduleCourse).order_by(ScheduleCourse.course_id).all()
        counts = dict(
            db.query(ScheduleEntry.course_id, func.count(ScheduleEntry.entry_id))
            .group_by(ScheduleEntry.course_id)
            .all()
        )
    teachers = _teacher_map()
    items = []
    for row in rows:
        data = _course_dict(row, teachers)
        data["entry_count"] = counts.get(row.course_id, 0)
        items.append(data)
    return items


def list_entries(
    teacher: str | None = None,
    weekday: int | None = None,
    course: str | None = None,
    course_id: str | None = None,
) -> list[dict]:
    """按条件查排课记录，按星期与节次排序。

    `course` 是按课程名模糊匹配，`course_id` 是按课程号精确匹配，两个可以同时用。
    """
    with get_session() as db:
        query = db.query(ScheduleEntry, ScheduleCourse).join(
            ScheduleCourse, ScheduleCourse.course_id == ScheduleEntry.course_id, isouter=True
        )
        if weekday is not None:
            query = query.filter(ScheduleEntry.weekday == weekday)
        if teacher:
            # 既能按教师姓名查，也能按工号查；姓名可能刚在教师表里改过
            teacher_ids = [
                teacher_id
                for teacher_id, profile in _teacher_map().items()
                if teacher in profile.get("name", "") or teacher == teacher_id
            ]
            conditions = [ScheduleCourse.teacher.like(f"%{teacher}%")]
            if teacher_ids:
                conditions.append(ScheduleCourse.teacher_id.in_(teacher_ids))
            query = query.filter(or_(*conditions))
        if course:
            query = query.filter(ScheduleCourse.name.like(f"%{course}%"))
        if course_id:
            query = query.filter(ScheduleEntry.course_id == course_id)

        rows = query.order_by(ScheduleEntry.weekday, ScheduleEntry.start_period).all()

    teachers = _teacher_map()
    return [_entry_dict(entry, course_row, teachers) for entry, course_row in rows]


def overlaps(start_a: int, end_a: int, start_b: int, end_b: int) -> bool:
    """两个节次区间是否重叠；端点相接（1-2 与 3-4）不算冲突。"""
    return start_a <= end_b and start_b <= end_a


def find_conflicts(
    course_id: str,
    weekday: int,
    start_period: int,
    end_period: int,
    room: str,
) -> list[dict]:
    """找出与给定时段冲突的已有排课（教室 / 教师）。"""
    course = get_course(course_id)
    if course is None:
        raise ValueError(f"课程不存在：{course_id}")

    with get_session() as db:
        rows = (
            db.query(ScheduleEntry, ScheduleCourse)
            .join(ScheduleCourse, ScheduleCourse.course_id == ScheduleEntry.course_id, isouter=True)
            .filter(ScheduleEntry.weekday == weekday)
            .all()
        )

    conflicts = []
    for entry, other in rows:
        if not overlaps(start_period, end_period, entry.start_period, entry.end_period):
            continue
        reasons = []
        if entry.room == room:
            reasons.append("教室")
        if other is not None:
            same_teacher = False
            if course.get("teacher_id") and other.teacher_id:
                # 两门课都关联了教师档案：按工号判断
                same_teacher = course["teacher_id"] == other.teacher_id
            else:
                # 旧数据没有关联时退回按姓名判断
                same_teacher = bool(course["teacher"]) and other.teacher == course["teacher"]
            if same_teacher:
                reasons.append("教师")
        if reasons:
            data = _entry_dict(entry, other)
            data["reasons"] = reasons
            conflicts.append(data)
    return conflicts


def add_entry(
    course_id: str,
    weekday: int,
    start_period: int,
    end_period: int,
    room: str,
    force: bool = False,
) -> dict:
    """新增一条排课；冲突或参数非法时抛异常。

    force=True 时跳过冲突检查，只给 seed 写"演示冲突数据"用——
    正常排课（工具、接口）一律走默认的冲突检查。
    """
    if not 1 <= weekday <= MAX_WEEKDAY:
        raise ValueError(f"weekday 必须在 1～{MAX_WEEKDAY} 之间")
    if not 1 <= start_period <= end_period <= MAX_PERIOD:
        raise ValueError(f"节次必须在 1～{MAX_PERIOD} 之间，且开始不大于结束")
    room = (room or "").strip()
    if not room:
        raise ValueError("教室不能为空")

    if not force:
        conflicts = find_conflicts(course_id, weekday, start_period, end_period, room)
        if conflicts:
            detail = "、".join(
                f"{item['course_name']}（{'/'.join(item['reasons'])}）" for item in conflicts
            )
            raise ScheduleConflict(f"该时段已被占用：{detail}", conflicts)

    now = time.time()
    with get_session() as db:
        entry = ScheduleEntry(
            course_id=course_id,
            weekday=weekday,
            start_period=start_period,
            end_period=end_period,
            room=room,
            created_at=now,
        )
        db.add(entry)
        db.commit()
        db.refresh(entry)

    course = get_course(course_id)
    return _entry_dict(entry, None) | {"course_name": course["name"], "teacher": course["teacher"]}


def delete_entry(entry_id: int) -> bool:
    with get_session() as db:
        row = db.get(ScheduleEntry, entry_id)
        if row is None:
            return False
        db.delete(row)
        db.commit()
    return True


def delete_course(course_id: str) -> dict | None:
    """删除一门课，连同它的排课记录、选课意愿和选课结果。

    课程不存在返回 None；返回各表删除数量，便于调用方核对。
    """
    ensure_schema()
    with get_session() as db:
        row = db.get(ScheduleCourse, course_id)
        if row is None:
            return None
        counts = {
            "entries": db.query(ScheduleEntry)
            .filter(ScheduleEntry.course_id == course_id)
            .delete(synchronize_session=False),
            "choices": db.query(ScheduleChoice)
            .filter(ScheduleChoice.course_id == course_id)
            .delete(synchronize_session=False),
            "enrollments": db.query(ScheduleEnrollment)
            .filter(ScheduleEnrollment.course_id == course_id)
            .delete(synchronize_session=False),
        }
        db.delete(row)
        db.commit()
    return counts


def count_entries() -> int:
    from sqlalchemy import func

    with get_session() as db:
        return int(db.query(func.count(ScheduleEntry.entry_id)).scalar() or 0)


def count_entries_for_course(course_id: str) -> int:
    """某门课已经排了几次；自动排课据此扣减还需要排的次数。"""
    from sqlalchemy import func

    ensure_schema()

    with get_session() as db:
        return int(
            db.query(func.count(ScheduleEntry.entry_id))
            .filter(ScheduleEntry.course_id == course_id)
            .scalar()
            or 0
        )


# ---------------------------------------------------------------- 学生与选课意愿


def get_student(student_id: str) -> dict | None:
    """排课用的学生信息统一从 `auth.student_profiles` 取。"""
    return auth_store.get_student_profile(student_id)


def list_students() -> list[dict]:
    return auth_store.list_student_profiles()


def upsert_student(
    student_id: str,
    name: str,
    major: str = "",
    credit_cap: float | None = None,
) -> dict:
    """新增或更新学生档案；排课不再单独维护学生表。"""
    return auth_store.upsert_student_profile(
        student_id, name, department=major, credit_cap=credit_cap
    )


def upsert_choice(student_id: str, course_id: str, priority: int = 1) -> dict:
    """记录一个学生对一门课的意愿；同一学生同一课程重复导入时更新志愿顺序。"""
    if get_student(student_id) is None:
        raise ValueError(f"学生不存在：{student_id}")
    if get_course(course_id) is None:
        raise ValueError(f"课程不存在：{course_id}")

    now = time.time()
    with get_session() as db:
        row = (
            db.query(ScheduleChoice)
            .filter(ScheduleChoice.student_id == student_id, ScheduleChoice.course_id == course_id)
            .first()
        )
        if row is None:
            row = ScheduleChoice(student_id=student_id, course_id=course_id, created_at=now)
            db.add(row)
        row.priority = priority
        db.commit()
        db.refresh(row)
        return {
            "choice_id": row.choice_id,
            "student_id": row.student_id,
            "course_id": row.course_id,
            "priority": row.priority,
        }


def list_choices(student_id: str | None = None, course_id: str | None = None) -> list[dict]:
    with get_session() as db:
        query = (
            db.query(ScheduleChoice, ScheduleCourse)
            .join(ScheduleCourse, ScheduleCourse.course_id == ScheduleChoice.course_id, isouter=True)
        )
        if student_id:
            query = query.filter(ScheduleChoice.student_id == student_id)
        if course_id:
            query = query.filter(ScheduleChoice.course_id == course_id)
        rows = query.order_by(ScheduleChoice.student_id, ScheduleChoice.priority).all()

    return [
        {
            "student_id": choice.student_id,
            "course_id": choice.course_id,
            "course_name": course.name if course else choice.course_id,
            "credits": course.credits if course else 0,
            "capacity": course.capacity if course else 0,
            "priority": choice.priority,
        }
        for choice, course in rows
    ]


def choice_counts() -> dict[str, int]:
    """每门课有多少人报了意愿。"""
    from sqlalchemy import func

    with get_session() as db:
        return dict(
            db.query(ScheduleChoice.course_id, func.count(ScheduleChoice.choice_id))
            .group_by(ScheduleChoice.course_id)
            .all()
        )


def count_students() -> int:
    return auth_store.count_student_profiles()


# ---------------------------------------------------------------- 选课结果


def is_enrolled(student_id: str, course_id: str) -> bool:
    """这个学生是否已经选上这门课。"""
    with get_session() as db:
        row = (
            db.query(ScheduleEnrollment)
            .filter(
                ScheduleEnrollment.student_id == student_id,
                ScheduleEnrollment.course_id == course_id,
            )
            .first()
        )
        return row is not None


def add_enrollment(student_id: str, course_id: str) -> dict:
    """写入一条选课结果；学生或课程不存在时抛 ValueError。"""
    if get_student(student_id) is None:
        raise ValueError(f"学生不存在：{student_id}")
    if get_course(course_id) is None:
        raise ValueError(f"课程不存在：{course_id}")

    now = time.time()
    with get_session() as db:
        row = ScheduleEnrollment(
            student_id=student_id, course_id=course_id, created_at=now
        )
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            # 唯一索引挡住并发重复选课
            db.rollback()
            raise ValueError("已经选过这门课")
        db.refresh(row)
        return {
            "enroll_id": row.enroll_id,
            "student_id": row.student_id,
            "course_id": row.course_id,
            "created_at": row.created_at,
        }


def list_enrollments(student_id: str) -> list[dict]:
    """某个学生已选的课程（带课程名、教师、学分、容量）。"""
    with get_session() as db:
        rows = (
            db.query(ScheduleEnrollment, ScheduleCourse)
            .join(
                ScheduleCourse,
                ScheduleCourse.course_id == ScheduleEnrollment.course_id,
                isouter=True,
            )
            .filter(ScheduleEnrollment.student_id == student_id)
            .order_by(ScheduleEnrollment.created_at)
            .all()
        )

    items = []
    teachers = _teacher_map()
    for enroll, course in rows:
        items.append(
            {
                "course_id": enroll.course_id,
                "course_name": course.name if course else enroll.course_id,
                "teacher": _teacher_name(course, teachers),
                "credits": course.credits if course else 0,
                "capacity": course.capacity if course else 0,
                "enrolled_at": enroll.created_at,
            }
        )
    return items


def count_enrollments_for_course(course_id: str) -> int:
    """这门课已经有多少人选上（用于容量判断）。"""
    from sqlalchemy import func

    with get_session() as db:
        return int(
            db.query(func.count(ScheduleEnrollment.enroll_id))
            .filter(ScheduleEnrollment.course_id == course_id)
            .scalar()
            or 0
        )


def delete_enrollment(student_id: str, course_id: str) -> bool:
    """退掉一门已选课程；没选过返回 False。"""
    with get_session() as db:
        row = (
            db.query(ScheduleEnrollment)
            .filter(
                ScheduleEnrollment.student_id == student_id,
                ScheduleEnrollment.course_id == course_id,
            )
            .first()
        )
        if row is None:
            return False
        db.delete(row)
        db.commit()
        return True


def count_choices() -> int:
    from sqlalchemy import func

    with get_session() as db:
        return int(db.query(func.count(ScheduleChoice.choice_id)).scalar() or 0)
