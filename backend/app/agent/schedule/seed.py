# 排课演示数据：8 门课 + 12 条排课记录，另加一组"故意冲突"的演示课程。
# 重复执行不会重复插入；需要重置时用 reset=True。

from app.agent.schedule import store
from app.auth import settings as auth_settings
from app.auth import store as auth_store

# 演示教师：课程里的教师姓名会关联到这些档案（工号），并自动补登录账号。
# 工号、姓名、职称、学院；t001 是原有的演示教师，保留。
DEMO_TEACHERS = [
    ("t001", "王老师", "副教授", "计算机科学与技术学院"),
    ("t1001", "张伟", "教授", "计算机科学与技术学院"),
    ("t1002", "李娜", "副教授", "计算机科学与技术学院"),
    ("t1003", "王强", "副教授", "计算机科学与技术学院"),
    ("t1004", "刘洋", "讲师", "计算机科学与技术学院"),
    ("t1005", "陈静", "副教授", "计算机科学与技术学院"),
    ("t1006", "赵敏", "教授", "人工智能与信息工程学院"),
    ("t1007", "孙杰", "讲师", "理学院"),
    ("t1008", "周琳", "副教授", "人文与外国语学院"),
]

COURSES = [
    # course_id, 名称, 教师, 学分, 周次, 每周次数
    ("C-001", "数据结构", "张伟", 4.0, "1-16", 2),
    ("C-002", "操作系统", "李娜", 3.5, "1-16", 2),
    ("C-003", "计算机网络", "王强", 3.0, "1-16", 1),
    ("C-004", "数据库原理", "刘洋", 3.5, "1-16", 2),
    ("C-005", "软件工程", "陈静", 3.0, "1-16", 1),
    ("C-006", "机器学习", "赵敏", 3.5, "1-16", 2),
    ("C-007", "高等数学", "孙杰", 5.0, "1-16", 2),
    ("C-008", "大学英语", "周琳", 2.0, "1-16", 1),
]

ENTRIES = [
    # course_id, weekday, start, end, room
    ("C-001", 1, 1, 2, "A1-205"),
    ("C-001", 3, 3, 4, "A1-205"),
    ("C-002", 2, 1, 2, "A1-206"),
    ("C-002", 4, 1, 2, "A1-206"),
    ("C-003", 5, 3, 4, "A1-207"),
    ("C-004", 1, 3, 4, "B2-101"),
    ("C-004", 3, 1, 2, "B2-101"),
    ("C-005", 2, 3, 4, "B2-102"),
    ("C-006", 2, 5, 6, "C1-442"),
    ("C-006", 4, 5, 6, "C1-442"),
    ("C-007", 1, 5, 6, "A2-101"),
    ("C-008", 5, 1, 2, "A2-102"),
]


# 早期为了演示冲突检测，seed 曾写入 C-009～C-012 四门「故意冲突」的课。
# 现在排课以「避开冲突」为准，不再生成这些数据；启动时顺手清掉旧库里残留的演示课。
LEGACY_CONFLICT_COURSES = ("C-009", "C-010", "C-011", "C-012")


def _ensure_teachers() -> dict[str, str]:
    """确保演示教师有档案和账号，返回「姓名 → 工号」。

    已有同名教师时沿用原工号，不重复建号；账号由 `sync_teachers` 统一补齐，
    已经存在的账号不会被覆盖。
    """
    by_name = {item["name"]: item["teacher_id"] for item in auth_store.list_teacher_profiles()}
    name_to_id: dict[str, str] = {}
    for teacher_id, name, title, department in DEMO_TEACHERS:
        if name in by_name:
            name_to_id[name] = by_name[name]
            continue
        profile = auth_store.ensure_teacher_profile(teacher_id, name, title, department)
        name_to_id[name] = profile["teacher_id"]
        by_name[name] = profile["teacher_id"]

    auth_store.sync_teachers(auth_settings.teacher_default_password())
    return name_to_id


def _remove_legacy_conflict_courses() -> int:
    """清掉旧库里残留的「演示冲突课」，返回删除门数。

    只删课程名以「演示·」开头的 C-009～C-012，避免误删同名 id 的正常课程；
    排课记录、选课意愿和选课结果由 `store.delete_course` 一并清理。
    """
    removed = 0
    for course_id in LEGACY_CONFLICT_COURSES:
        course = store.get_course(course_id)
        if course is None or not course["name"].startswith("演示·"):
            continue
        store.delete_course(course_id)
        removed += 1
    return removed


def seed(reset: bool = False) -> dict:
    """写入演示数据；已有数据时默认跳过，reset=True 时先清空排课再写。"""
    if reset:
        for entry in store.list_entries():
            store.delete_entry(entry["entry_id"])

    # 旧库清理：早期故意冲突的演示课不再保留
    _remove_legacy_conflict_courses()

    # 先保证教师档案 / 账号存在，再把课程的教师姓名关联成工号
    teacher_ids = _ensure_teachers()
    for course in store.list_courses():
        if course.get("teacher_id"):
            continue
        teacher_id = teacher_ids.get(course.get("teacher", ""))
        if teacher_id:
            store.set_course_teacher(course["course_id"], teacher_id, course["teacher"])

    existing = {course["course_id"] for course in store.list_courses()}
    created_courses = 0
    for course_id, name, teacher, credits, weeks, per_week in COURSES:
        if course_id in existing:
            continue
        store.upsert_course(
            course_id,
            name,
            teacher,
            credits,
            weeks,
            per_week,
            teacher_id=teacher_ids.get(teacher, ""),
        )
        created_courses += 1

    created_entries = 0
    if store.count_entries() == 0:
        for course_id, weekday, start, end, room in ENTRIES:
            try:
                store.add_entry(course_id, weekday, start, end, room)
                created_entries += 1
            except Exception:
                # 演示数据之间不应冲突；真冲突了就跳过，保证 seed 不中断
                continue

    return {
        "courses_total": len(store.list_courses()),
        "courses_created": created_courses,
        "entries_total": store.count_entries(),
        "entries_created": created_entries,
    }


def main() -> None:
    from app.database import init_db

    init_db()  # 单独运行本脚本时先把表建好
    result = seed()
    print(
        f"课程 {result['courses_total']} 门（新增 {result['courses_created']}），"
        f"排课 {result['entries_total']} 条（新增 {result['entries_created']}）"
    )


if __name__ == "__main__":
    main()
