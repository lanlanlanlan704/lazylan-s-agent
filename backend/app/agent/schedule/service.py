# 排课能力层：课表查询、自动排课、导出 Excel。
# 不依赖 Web 框架；路由或工具层负责鉴权与响应包装。

import io
import logging

from app.agent.schedule import store
from app.auth import store as auth_store

logger = logging.getLogger(__name__)

WEEKDAY_NAMES = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
SESSION_LENGTH = 2  # 自动排课时每次占两节

# 提到某门课、又带这些字眼时，认为是在说选课/上课，而不是问概念
COURSE_ACTION_WORDS = ("选", "上", "报", "退", "换", "学", "课", "时间", "冲突", "排")

# 没指定教室时的默认教室池：覆盖演示数据用到的教室，外加几个空教室备用
DEFAULT_ROOMS = [
    "A1-205",
    "A1-206",
    "A1-207",
    "A1-208",
    "A2-101",
    "A2-102",
    "B2-101",
    "B2-102",
    "C1-442",
]


# 节次 → 时段：回答"上午/下午/晚上"这类偏好时用（系统没有钟点，只到节次）
PERIOD_DAYPARTS = ((1, 4, "上午"), (5, 8, "下午"), (9, 12, "晚上"))


def daypart_of(start_period: int) -> str:
    """节次属于哪个时段：1-4 上午、5-8 下午、9-12 晚上。"""
    for low, high, name in PERIOD_DAYPARTS:
        if low <= start_period <= high:
            return name
    return "其他"


def _slot_text(entry: dict) -> str:
    """一条排课的中文描述：周几 + 时段 + 节次 + 教室。"""
    return (
        f"周{entry['weekday']} {daypart_of(entry['start_period'])} "
        f"第{entry['start_period']}-{entry['end_period']}节 {entry['room']}"
    )


def query_timetable(
    teacher: str | None = None,
    weekday: int | None = None,
    course: str | None = None,
) -> dict:
    """按条件查课表，返回按星期分组的周视图。

    用户问"周三有什么课""张老师的课在哪"时使用。
    """
    entries = store.list_entries(teacher=teacher, weekday=weekday, course=course)

    days: dict[int, list[dict]] = {}
    for item in entries:
        days.setdefault(item["weekday"], []).append(item)

    view = []
    for day in sorted(days):
        view.append(
            {
                "weekday": day,
                "weekday_name": WEEKDAY_NAMES[day - 1] if 1 <= day <= 7 else str(day),
                "items": days[day],
            }
        )

    return {
        "total": len(entries),
        "filter": {
            "teacher": teacher,
            "weekday": weekday,
            "course": course,
        },
        "days": view,
    }


def mentions_course_action(question: str) -> bool:
    """问题里提到了某门具体课程，并且带选课/上课之类的动词。

    用来补关键词的漏：像"选数据结构""我想上操作系统"这种说法不带"选课""课表"，
    只靠关键词会漏掉，模型就只能空口回答、选不了课。
    单纯问概念（"数据结构是什么"）不算——没有动词信号时不挂工具。
    """
    text = (question or "").strip()
    if not text:
        return False
    if not any(word in text for word in COURSE_ACTION_WORDS):
        return False

    lowered = text.lower()
    for course in store.list_courses():
        if course["name"] and course["name"] in text:
            return True
        if course["course_id"] and course["course_id"].lower() in lowered:
            return True
    return False


def plan_courses(
    course_ids: list[str],
    rooms: list[str],
    weekdays: list[int] | None = None,
    periods_per_day: int = store.MAX_PERIOD,
) -> dict:
    """自动排课：按顺序给每门课安排教室与时段，跳过冲突组合。

    教室不够或时段排满时，把排不下的课放进 failed，不抛异常。
    """
    weekdays = weekdays or [1, 2, 3, 4, 5]
    planned: list[dict] = []
    failed: list[dict] = []

    for course_id in course_ids:
        course = store.get_course(course_id)
        if course is None:
            failed.append({"course_id": course_id, "reason": "课程不存在"})
            continue

        # 只补排还差的次数，已排满的课跳过，避免越排越多
        needed = max(1, int(course.get("periods_per_week") or 1))
        need = needed - store.count_entries_for_course(course_id)
        if need <= 0:
            continue

        placed = 0
        for _ in range(need):
            slot = _find_slot(course_id, rooms, weekdays, periods_per_day)
            if slot is None:
                break
            try:
                entry = store.add_entry(
                    course_id=course_id,
                    weekday=slot["weekday"],
                    start_period=slot["start_period"],
                    end_period=slot["end_period"],
                    room=slot["room"],
                )
                planned.append(entry)
                placed += 1
            except Exception:
                logger.exception("auto plan add failed course=%s slot=%s", course_id, slot)
                break

        if placed < need:
            failed.append(
                {
                    "course_id": course_id,
                    "course_name": course["name"],
                    "reason": f"只排下 {placed}/{need} 次，教室或时段不足",
                }
            )

    return {"planned": planned, "failed": failed}


def _find_slot(
    course_id: str,
    rooms: list[str],
    weekdays: list[int],
    periods_per_day: int,
) -> dict | None:
    last_start = min(periods_per_day, store.MAX_PERIOD) - SESSION_LENGTH + 1
    for weekday in weekdays:
        for start in range(1, last_start + 1):
            end = start + SESSION_LENGTH - 1
            for room in rooms:
                if not store.find_conflicts(course_id, weekday, start, end, room):
                    return {"weekday": weekday, "start_period": start, "end_period": end, "room": room}
    return None


def _group_days(entries: list[dict]) -> list[dict]:
    """把排课记录按星期分组并排序，供课表渲染使用。"""
    days: dict[int, list[dict]] = {}
    for entry in entries:
        days.setdefault(entry["weekday"], []).append(entry)
    return [
        {
            "weekday": day,
            "weekday_name": WEEKDAY_NAMES[day - 1] if 1 <= day <= 7 else str(day),
            "items": sorted(days[day], key=lambda item: item["start_period"]),
        }
        for day in sorted(days)
    ]


def _workbook_from_days(days: list[dict], title: str) -> bytes:
    """把按星期分组的课表渲染成 xlsx：第一列节次，后面每列一天。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "课表"

    ws.append([title])
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=8)
    ws.cell(row=1, column=1).font = Font(bold=True, size=14)
    ws.cell(row=1, column=1).alignment = Alignment(horizontal="center")

    header = ["节次"] + WEEKDAY_NAMES
    ws.append(header)
    header_fill = PatternFill("solid", fgColor="1F4E79")
    for col, _ in enumerate(header, start=1):
        cell = ws.cell(row=2, column=col)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    # 收集每个 (weekday, period) 的课程
    slots: dict[tuple[int, int], list[str]] = {}
    for day in days:
        for item in day["items"]:
            text = f"{item['course_name']}\n{item['teacher']} · {item['room']}"
            for period in range(item["start_period"], item["end_period"] + 1):
                slots.setdefault((day["weekday"], period), []).append(text)

    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for period in range(1, store.MAX_PERIOD + 1):
        row = [f"第{period}节"]
        for weekday in range(1, 8):
            texts = slots.get((weekday, period))
            row.append("\n".join(texts) if texts else "")
        ws.append(row)

    for row in ws.iter_rows(min_row=2, max_row=2 + store.MAX_PERIOD, max_col=8):
        for cell in row:
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border

    ws.column_dimensions["A"].width = 10
    for letter in "BCDEFGH":
        ws.column_dimensions[letter].width = 22
    for index in range(3, 3 + store.MAX_PERIOD):
        ws.row_dimensions[index].height = 34

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def build_workbook(teacher: str | None = None) -> bytes:
    """按教师导出课表；不传时导出全部。"""
    data = query_timetable(teacher=teacher)

    title = "课程表"
    if teacher:
        title += f" · {teacher}"
    return _workbook_from_days(data["days"], title)


def build_my_workbook(username: str, role: str) -> bytes:
    """导出当前用户自己的课表：学生是已选课程，教师是任教课程。

    「我的课表」页面用的是同一个口径，导出不能再导全部课程。
    """
    if role == "student":
        data = my_timetable(username)
        name = data["student"].get("name") or username
        return _workbook_from_days(data["days"], f"我的课表 · {name}")

    if role == "teacher":
        data = teacher_courses(username)
        teacher_name = data["teacher"].get("name") or username
        entries = [
            {
                "course_name": item["name"],
                "teacher": teacher_name,
                "weekday": entry["weekday"],
                "start_period": entry["start_period"],
                "end_period": entry["end_period"],
                "room": entry["room"],
            }
            for item in data["items"]
            for entry in item["entries"]
        ]
        return _workbook_from_days(_group_days(entries), f"我的课程 · {teacher_name}")

    raise EnrollError("只有学生或教师可以导出自己的课表")


def teacher_timetable(teacher_id: str) -> dict:
    """教师「我的课表」：任课课程的周视图、课程列表与排课次数。

    与个人空间「我的课程」同一口径（`teacher_courses`），只是把每门课的
    上课时段摊平成按星期分组，供对话里的课表卡片与模型阅读。
    """
    data = teacher_courses(teacher_id)
    entries = [
        {
            "course_name": item["name"],
            "teacher": data["teacher"].get("name") or teacher_id,
            "weekday": entry["weekday"],
            "start_period": entry["start_period"],
            "end_period": entry["end_period"],
            "room": entry["room"],
        }
        for item in data["items"]
        for entry in item["entries"]
    ]
    return {
        "teacher": data["teacher"],
        "items": data["items"],
        "days": _group_days(entries),
        "total": data["total"],
        "entry_count": len(entries),
    }


def export_excel(
    user_id: str,
    teacher: str | None = None,
    mine: bool = False,
    username: str | None = None,
    role: str | None = None,
) -> dict:
    """生成课表 xlsx 并登记成系统文件，返回文件信息。

    `mine=True` 时导出当前用户自己的课表（学生 = 已选课程，教师 = 任教课程）；
    否则按教师 / 全部导出。
    """
    from app.agent.documents import store as file_store
    from app.agent.documents.registry import current_session

    if mine:
        if not username or not role:
            raise EnrollError("缺少当前用户身份，无法导出我的课表")
        content = build_my_workbook(username, role)
        name = f"课程表-{username}.xlsx"
    else:
        content = build_workbook(teacher=teacher)
        suffix = teacher or "全部"
        name = f"课程表-{suffix}.xlsx"

    info = file_store.save_bytes(
        user_id=user_id,
        original_name=name,
        ext="xlsx",
        content=content,
        source="generated",
        session_id=current_session(),
    )
    return info


# ---------------------------------------------------------------- Excel 导入


STUDENT_HEADERS = {
    "学号": "student_id",
    "姓名": "name",
    "专业": "major",
    "学分上限": "credit_cap",
}

CHOICE_HEADERS = {
    "学号": "student_id",
    "课程号": "course_id",
    "志愿": "priority",
}


def resolve_import_file(user_id: str, file_id: str = "", filename: str = "") -> str:
    """定位要导入的 xlsx：给了 file_id 就用它，否则按文件名/最近上传找。"""
    from app.agent.documents import store as file_store

    if file_id:
        return file_id

    items, _ = file_store.list_files(user_id, 50)
    candidates = [item for item in items if item["ext"] == "xlsx"]
    if filename:
        candidates = [item for item in candidates if filename in item["original_name"]]
    if not candidates:
        raise ValueError("没有找到可导入的 xlsx 文件，请先在输入框左边上传")
    return candidates[0]["file_id"]


def _read_sheet(user_id: str, file_id: str) -> list[dict]:
    """读取用户上传的 xlsx，返回以表头为键的行列表。"""
    from openpyxl import load_workbook

    from app.agent.documents import store as file_store

    row = file_store.get_owned(file_id, user_id)
    if row is None:
        raise ValueError("文件不存在或无权访问")
    if row["ext"] != "xlsx":
        raise ValueError("只支持导入 .xlsx 文件")

    wb = load_workbook(row["path"], read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    if not rows:
        return []

    header = [str(cell).strip() if cell is not None else "" for cell in rows[0]]
    items = []
    for values in rows[1:]:
        if not any(value is not None and str(value).strip() for value in values):
            continue
        items.append({header[i]: values[i] for i in range(min(len(header), len(values)))})
    return items


def import_students(user_id: str, file_id: str) -> dict:
    """从 Excel 导入学生档案。

    表头需要：学号、姓名，可选 专业、学分上限（默认 25）。
    """
    rows = _read_sheet(user_id, file_id)
    imported, skipped = 0, []

    for index, row in enumerate(rows, start=2):
        try:
            data = {STUDENT_HEADERS[key]: value for key, value in STUDENT_HEADERS.items() if key in row}
            student_id = str(row.get("学号") or "").strip()
            name = str(row.get("姓名") or "").strip()
            if not student_id or not name:
                raise ValueError("学号/姓名 不能为空")

            cap_raw = row.get("学分上限")
            try:
                credit_cap = float(cap_raw) if cap_raw not in (None, "") else 25.0
            except (TypeError, ValueError):
                raise ValueError(f"学分上限不是数字：{cap_raw}")

            store.upsert_student(
                student_id=student_id,
                name=name,
                major=str(row.get("专业") or "").strip(),
                credit_cap=credit_cap,
            )
            imported += 1
        except Exception as exc:
            skipped.append({"row": index, "reason": str(exc)})

    return {
        "imported": imported,
        "skipped": skipped,
        "students_total": store.count_students(),
    }


def import_choices(user_id: str, file_id: str) -> dict:
    """从 Excel 导入选课意愿。

    表头需要：学号、课程号，可选 志愿（1 = 最想上，默认 1）。
    """
    rows = _read_sheet(user_id, file_id)
    imported, skipped = 0, []

    for index, row in enumerate(rows, start=2):
        try:
            student_id = str(row.get("学号") or "").strip()
            course_id = str(row.get("课程号") or "").strip()
            if not student_id or not course_id:
                raise ValueError("学号/课程号 不能为空")

            priority_raw = row.get("志愿")
            try:
                priority = int(priority_raw) if priority_raw not in (None, "") else 1
            except (TypeError, ValueError):
                priority = 1

            store.upsert_choice(student_id, course_id, max(1, priority))
            imported += 1
        except Exception as exc:
            skipped.append({"row": index, "reason": str(exc)})

    return {
        "imported": imported,
        "skipped": skipped,
        "choices_total": store.count_choices(),
    }


def student_profile(student_id: str) -> dict:
    """查一个学生的学分上限、已报意愿与学分小计。"""
    student = store.get_student(student_id)
    if student is None:
        raise ValueError(f"学生不存在：{student_id}")

    choices = store.list_choices(student_id=student_id)
    credits = sum(float(item.get("credits") or 0) for item in choices)

    return {
        **student,
        "choices": choices,
        "choice_count": len(choices),
        "credits_total": round(credits, 2),
        "credits_left": round(float(student["credit_cap"]) - credits, 2),
        "over_cap": credits > float(student["credit_cap"]),
    }


def course_demand() -> list[dict]:
    """每门课的容量与报意愿人数，用来看哪些课报满了。"""
    counts = store.choice_counts()
    items = []
    for course in store.list_courses():
        wanted = counts.get(course["course_id"], 0)
        items.append(
            {
                "course_id": course["course_id"],
                "name": course["name"],
                "capacity": course["capacity"],
                "wanted": wanted,
                "left": course["capacity"] - wanted,
                "full": wanted >= course["capacity"],
            }
        )
    return items


# ---------------------------------------------------------------- 选课与我的课表


class EnrollError(Exception):
    """选课被拒：重复选课、时间冲突、满员、超学分。"""

    def __init__(self, message: str, conflicts: list[dict] | None = None):
        super().__init__(message)
        self.message = message
        self.conflicts = conflicts or []


def _require_student(student_id: str) -> dict:
    """取学生档案；没有档案不能选课。

    学生账号的用户名就是学号，姓名/学院/学分上限都在 `student_profiles`，
    排课不再单独维护学生表。
    """
    profile = auth_store.get_student_profile(student_id)
    if profile is None:
        raise EnrollError(
            f"学号 {student_id} 还没有学生档案，请联系管理员补录后再选课"
        )
    return profile


def _entries_of(course_id: str) -> list[dict]:
    """某门课的全部排课时段；没排课时返回空列表（选课不因此失败）。"""
    return store.list_entries(course_id=course_id)


def _time_conflicts(course_id: str, enrolled: list[dict]) -> list[dict]:
    """新课程与"我已选课程"的时段冲突，返回撞车的课程与时段。"""
    target = _entries_of(course_id)
    if not target:
        return []

    conflicts: list[dict] = []
    for other in enrolled:
        for entry in _entries_of(other["course_id"]):
            for mine in target:
                if entry["weekday"] != mine["weekday"]:
                    continue
                if store.overlaps(
                    int(entry["start_period"]),
                    int(entry["end_period"]),
                    int(mine["start_period"]),
                    int(mine["end_period"]),
                ):
                    conflicts.append(
                        {
                            "course_id": other["course_id"],
                            "course_name": other["course_name"],
                            "weekday": mine["weekday"],
                            "weekday_name": WEEKDAY_NAMES[mine["weekday"] - 1],
                            "start_period": mine["start_period"],
                            "end_period": mine["end_period"],
                        }
                    )
    return conflicts


def enroll(student_id: str, course_id: str) -> dict:
    """给一个学生选一门课，逐项检查重复、满员、学分上限与时间冲突。

    学生在 AI 助手里说"我想选某门课"时使用。
    通过检查就写入选课结果；任何一项不通过都抛 EnrollError，消息里说明原因。
    """
    student = _require_student(student_id)

    course = store.get_course(course_id)
    if course is None:
        raise EnrollError(f"没有这门课：{course_id}")

    if store.is_enrolled(student_id, course_id):
        raise EnrollError(f"你已经选过「{course['name']}」了")

    enrolled_count = store.count_enrollments_for_course(course_id)
    if enrolled_count >= int(course["capacity"]):
        raise EnrollError(
            f"「{course['name']}」已满员（{enrolled_count}/{course['capacity']}）"
        )

    enrolled = store.list_enrollments(student_id)
    used = sum(float(item.get("credits") or 0) for item in enrolled)
    cap = float(student["credit_cap"])
    if used + float(course["credits"]) > cap:
        raise EnrollError(
            f"选「{course['name']}」后学分会是 {round(used + float(course['credits']), 2)}，"
            f"超过上限 {cap}（当前已选 {round(used, 2)}）"
        )

    conflicts = _time_conflicts(course_id, enrolled)
    if conflicts:
        detail = "；".join(
            f"与「{c['course_name']}」周{c['weekday_name'][-1]} 第{c['start_period']}-{c['end_period']}节冲突"
            for c in conflicts
        )
        raise EnrollError(f"「{course['name']}」时间冲突：{detail}", conflicts)

    try:
        store.add_enrollment(student_id, course_id)
    except ValueError as exc:
        # 并发下刚被别人/自己抢着写入了同一条
        raise EnrollError(f"「{course['name']}」已经选过了（{exc}）")

    slots = [_slot_text(entry) for entry in _entries_of(course_id)]
    return {
        "course_id": course_id,
        "course_name": course["name"],
        "teacher": course["teacher"],
        "credits": course["credits"],
        "slots": slots,
        "scheduled": bool(slots),
        "credits_total": round(used + float(course["credits"]), 2),
        "credits_cap": cap,
    }


def drop(student_id: str, course_id: str) -> dict:
    """退掉一门已选课程，释放名额和时段。"""
    _require_student(student_id)
    course = store.get_course(course_id)
    if course is None:
        raise EnrollError(f"没有这门课：{course_id}")
    if not store.delete_enrollment(student_id, course_id):
        raise EnrollError(f"你没有选「{course['name']}」，不需要退课")

    remaining = store.list_enrollments(student_id)
    credits = sum(float(item.get("credits") or 0) for item in remaining)
    return {
        "course_id": course_id,
        "course_name": course["name"],
        "credits": course["credits"],
        "credits_total": round(credits, 2),
    }


def enroll_many(student_id: str, course_ids: list[str]) -> dict:
    """批量选课：逐门提交，返回每门的结果。

    学生说"这几门都帮我选上"时使用。一门失败不影响其它门，
    结果里逐门说明成功/失败原因，不允许整体静默失败。
    """
    _require_student(student_id)
    results: list[dict] = []
    for course_id in course_ids:
        try:
            result = enroll(student_id, course_id)
            results.append(
                {
                    "course_id": course_id,
                    "course_name": result["course_name"],
                    "ok": True,
                    "slots": result["slots"],
                }
            )
        except EnrollError as exc:
            results.append(
                {
                    "course_id": course_id,
                    "course_name": (store.get_course(course_id) or {}).get("name", course_id),
                    "ok": False,
                    "reason": exc.message,
                }
            )

    ok_count = sum(1 for item in results if item["ok"])
    return {
        "results": results,
        "ok_count": ok_count,
        "failed_count": len(results) - ok_count,
    }


def course_catalog(student_id: str | None = None) -> dict:
    """课程清单：每门课的学分、容量与余量、上课时段，以及（给学生时）是否已选、是否与已选课程冲突。

    模型拿到这份清单 + 学生用自然语言表达的意愿，自己判断该推荐/选哪些课，
    不需要把"避开周五""凑 20 学分"这类条件预先做成参数。
    真正的冲突、满员、学分上限仍由 enroll() 在提交时再校验一次。
    """
    student = None
    enrolled = []
    enrolled_ids: set[str] = set()
    busy: list[dict] = []

    if student_id:
        try:
            student = _require_student(student_id)
        except EnrollError:
            student = None
        if student:
            enrolled = store.list_enrollments(student_id)
            enrolled_ids = {item["course_id"] for item in enrolled}
            for item in enrolled:
                busy.extend(_entries_of(item["course_id"]))

    items = []
    for course in store.list_courses():
        entries = _entries_of(course["course_id"])
        taken = store.count_enrollments_for_course(course["course_id"])
        capacity = int(course["capacity"])

        conflicts = []
        if student and course["course_id"] not in enrolled_ids:
            for mine in entries:
                hit = next(
                    (
                        other
                        for other in busy
                        if mine["weekday"] == other["weekday"]
                        and store.overlaps(
                            int(mine["start_period"]),
                            int(mine["end_period"]),
                            int(other["start_period"]),
                            int(other["end_period"]),
                        )
                    ),
                    None,
                )
                if hit is not None:
                    conflicts.append(
                        {
                            "course_name": hit.get("course_name") or "",
                            "weekday": mine["weekday"],
                            "start_period": mine["start_period"],
                            "end_period": mine["end_period"],
                        }
                    )

        items.append(
            {
                "course_id": course["course_id"],
                "name": course["name"],
                "teacher_id": course.get("teacher_id", ""),
                "teacher": course["teacher"],
                "teacher_title": course.get("teacher_title", ""),
                "teacher_college": course.get("teacher_college", ""),
                "credits": course["credits"],
                "capacity": capacity,
                "enrolled_count": taken,
                "remaining": max(0, capacity - taken),
                "full": taken >= capacity,
                "scheduled": bool(entries),
                "slots": [_slot_text(entry) for entry in entries],
                "enrolled": course["course_id"] in enrolled_ids,
                "conflicts_with_enrolled": conflicts,
            }
        )

    credits = sum(float(item.get("credits") or 0) for item in enrolled)
    return {
        "items": items,
        "student": student,
        "enrolled_count": len(enrolled),
        "credits_total": round(credits, 2),
        "credit_cap": float(student["credit_cap"]) if student else None,
    }


def my_courses(student_id: str) -> dict:
    """学生已选的课程与学分合计（不含课表）。"""
    student = _require_student(student_id)
    items = store.list_enrollments(student_id)
    credits = sum(float(item.get("credits") or 0) for item in items)
    return {
        "student": student,
        "items": items,
        "total_credits": round(credits, 2),
        "credit_cap": float(student["credit_cap"]),
    }


def my_timetable(student_id: str) -> dict:
    """"我的课表"：已选课程对应的排课记录，按星期分组。"""
    student = _require_student(student_id)
    items = store.list_enrollments(student_id)

    entries: list[dict] = []
    for item in items:
        entries.extend(_entries_of(item["course_id"]))

    days: dict[int, list[dict]] = {}
    for entry in entries:
        days.setdefault(entry["weekday"], []).append(entry)

    view = []
    for day in sorted(days):
        view.append(
            {
                "weekday": day,
                "weekday_name": WEEKDAY_NAMES[day - 1] if 1 <= day <= 7 else str(day),
                "items": sorted(days[day], key=lambda e: e["start_period"]),
            }
        )

    credits = sum(float(item.get("credits") or 0) for item in items)
    return {
        "student": student,
        "days": view,
        "courses": items,
        "total_credits": round(credits, 2),
        "credit_cap": float(student["credit_cap"]),
    }


def teacher_courses(teacher_id: str) -> dict:
    """教师「我的课程」：按登录工号查任课课程、上课时段与选课人数。

    教师登录后想看"我教了哪些课、什么时候上、选了多少人"时使用。
    课程与教师档案按工号关联；没有档案时只返回工号，没有课程时 items 为空。
    """
    profile = auth_store.get_teacher_profile(teacher_id)
    courses = [item for item in store.list_courses() if item.get("teacher_id") == teacher_id]

    items = []
    for course in courses:
        entries = store.list_entries(course_id=course["course_id"])
        enrolled = store.count_enrollments_for_course(course["course_id"])
        capacity = int(course.get("capacity") or 0)
        items.append(
            {
                "course_id": course["course_id"],
                "name": course["name"],
                "credits": course["credits"],
                "capacity": capacity,
                "enrolled_count": enrolled,
                "remaining": max(0, capacity - enrolled),
                "slots": [_slot_text(entry) for entry in entries],
                "entries": [
                    {
                        "weekday": entry["weekday"],
                        "weekday_name": WEEKDAY_NAMES[entry["weekday"] - 1]
                        if 1 <= entry["weekday"] <= 7
                        else str(entry["weekday"]),
                        "start_period": entry["start_period"],
                        "end_period": entry["end_period"],
                        "room": entry["room"],
                    }
                    for entry in entries
                ],
            }
        )

    return {
        "teacher": profile
        or {"teacher_id": teacher_id, "name": teacher_id, "title": "", "department": ""},
        "items": items,
        "total": len(items),
    }


def my_workbook(username: str, role: str) -> tuple[str, bytes]:
    """当前用户自己的课表 xlsx：学生 = 已选课程，教师 = 任教课程。

    个人空间「我的课表 / 我的课程」的导出按钮走这里，口径与页面展示、
    与助手 `schedule_export_excel(mine=True)` 完全一致；返回 (文件名, 内容)。
    非学生/教师由 build_my_workbook 抛 EnrollError，空课表由路由层在导出前拦下。
    """
    return f"课程表-{username}.xlsx", build_my_workbook(username, role)
