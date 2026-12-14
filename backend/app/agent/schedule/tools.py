# 排课工具：供模型调用。全部只操作本地课程表，不访问外部系统。

from app.agent.documents.registry import (
    ToolError,
    current_role,
    current_user,
    current_username,
    tool,
)
from app.agent.hitl import service as hitl
from app.agent.schedule import service, store
from app.agent.ui import service as widget_service

# 聊天里命中排课意图时只暴露这几个工具
SCHEDULE_TOOL_NAMES = [
    "schedule_list_courses",
    "schedule_query",
    "schedule_my_teaching",
    "schedule_add_entry",
    "schedule_auto_plan",
    "schedule_export_excel",
    "schedule_import_students",
    "schedule_import_choices",
    "schedule_student_info",
    "schedule_course_demand",
    "schedule_my_timetable",
    "schedule_my_courses",
    "schedule_enroll",
    "schedule_enroll_many",
    "schedule_drop",
]


# 写操作的角色白名单：权限在工具层校验，不靠提示词让模型自己拒绝
STAFF_ROLES = {"admin", "teacher"}
ADMIN_ROLES = {"admin"}

ROLE_LABELS = {"admin": "管理员", "teacher": "教师", "student": "学生", "visitor": "游客"}


def _role_label(role: str) -> str:
    if not role:
        return "未识别身份"
    return f"{ROLE_LABELS.get(role, role)}账号"


def _require_role(allowed: set[str], action: str) -> str:
    """当前角色不在白名单里就拒绝；拿不到身份时同样拒绝（默认不放行）。

    错误信息会回灌给模型，写明「没有权限」，让它如实告诉用户，不要换别的工具绕过。
    """
    role = current_role()
    if role not in allowed:
        order = ["admin", "teacher", "student", "visitor"]
        who = "、".join(ROLE_LABELS[item] for item in order if item in allowed)
        raise ToolError(
            f"没有权限{action}：只有{who}可以操作，当前是{_role_label(role)}。"
            "请如实告诉用户没有这个权限，不要改用其它工具绕过"
        )
    return role


def _require_course(course_id: str) -> dict:
    """参数前置校验：课程号不能为空且必须存在。

    写操作在挂起审批之前调用——不存在的课程号属于参数错误，应当直接拒绝，
    不要生成一张注定执行失败的审批卡片。
    """
    course_id = (course_id or "").strip()
    if not course_id:
        raise ToolError("course_id 不能为空，请先调 schedule_list_courses 查课程号")
    course = store.get_course(course_id)
    if course is None:
        raise ToolError(f"没有这门课：{course_id}")
    return course


def _validate_entry_args(
    course_id: str,
    weekday: int,
    start_period: int,
    end_period: int,
    room: str,
) -> None:
    """新增排课的参数前置校验：课程存在、周几/节次合法、教室非空。

    这些是参数本身的非法组合，与冲突检测无关，应在挂起审批前就拒绝。
    """
    _require_course(course_id)
    try:
        weekday = int(weekday)
        start_period = int(start_period)
        end_period = int(end_period)
    except (TypeError, ValueError):
        raise ToolError("weekday、start_period、end_period 必须是整数") from None
    if not 1 <= weekday <= 7:
        raise ToolError(f"weekday 必须是 1～7（周一～周日），收到 {weekday}")
    if start_period < 1 or end_period < start_period:
        raise ToolError(
            f"节次不合法：第 {start_period}-{end_period} 节，需满足 1 ≤ 起始节 ≤ 结束节"
        )
    if not (room or "").strip():
        raise ToolError("room 不能为空，请指定教室")


def _current_student_id() -> str:
    """学生账号的用户名就是学号，选课/我的课表都按它来找学生档案。

    非学生角色直接说明原因，不要报成"没有学生档案"——那是档案缺失，不是一个意思。
    """
    role = current_role()
    if role and role != "student":
        label = {"admin": "管理员", "teacher": "教师", "visitor": "游客"}.get(role, role)
        raise ToolError(
            f"「我的课表」和「选课」只对学生账号开放，当前登录的是{label}账号"
        )

    username = current_username()
    if not username:
        raise ToolError("当前没有用户上下文，无法识别你的学号")
    return username


@tool
def schedule_list_courses() -> dict:
    """列出全部课程的完整清单：学分、每周课时、容量与剩余名额、上课时段（周几/节次/教室）。

    学生问"有哪些课""按我的意愿该选什么"时，先调它拿到全量清单，
    再结合学生自己说的话（想上什么方向、要避开哪天、想凑多少学分）判断该推荐哪些课，
    不需要预设固定的筛选条件。
    学生账号调用时，还会返回我已选的课程与学分、每门课是否已选、
    以及每门课与我已选课程的时间冲突，可直接据此排除不能选的课。
    """
    student_id = current_username() if current_role() == "student" else None
    catalog = service.course_catalog(student_id)
    # 顺带产出选课候选卡片（最多 20 门，卡片只是摘要，完整清单仍在返回文本里）
    widget = widget_service.course_picker_widget(
        catalog["items"],
        title="可选课程" if student_id else "课程清单",
        hint=(
            f"共 {len(catalog['items'])} 门，已选 {catalog['enrolled_count']} 门、"
            f"{catalog['credits_total']}/{catalog['credit_cap']} 学分"
            if student_id
            else ""
        ),
    )
    return widget_service.attach({"total": len(catalog["items"]), **catalog}, widget)


@tool
def schedule_query(
    teacher: str = "",
    weekday: int = 0,
    course: str = "",
) -> dict:
    """查询课表，可按教师、星期（1=周一 … 7=周日）、课程名过滤，参数留空表示不限。

    用户问"周三有什么课""张老师的课在哪"时使用。
    教师账号不传教师、不传课程时，默认只查自己的课表；要找别人的课必须显式传教师名或课程名。
    """
    role = current_role()
    # 教师问"我的课表"时不能退化成全校课表：不传参数就按登录工号过滤
    self_only = False
    if role == "teacher" and not (teacher or course):
        teacher = current_username()
        self_only = True
        if not teacher:
            raise ToolError("当前没有用户上下文，无法识别你的工号")

    result = service.query_timetable(
        teacher=teacher or None,
        weekday=weekday or None,
        course=course or None,
    )
    if result["total"] == 0:
        if self_only:
            raise ToolError("你的名下没有查到排课记录，可能是教务处还没有为你排课")
        raise ToolError("没有查到符合条件的排课记录，可能这位教师还没有排课")
    # 顺带产出课表网格卡片；构建失败只是没有卡片，不影响原有返回文本
    if self_only:
        title = "我的课表"
    elif not (teacher or course):
        title = "课表"
    else:
        title = f"{course or teacher} 课表"
    widget = widget_service.timetable_widget(
        result["days"],
        title=title,
        total=result["total"],
    )
    return widget_service.attach(result, widget)


@tool
def schedule_my_teaching() -> dict:
    """查"我的任教课程"：当前登录教师任教的课程、上课时段、选课人数与课表周视图。

    教师问"我的课表""我教哪些课""我什么时候上课"时使用，不需要报工号。
    只有教师账号可以调用；名下没有课程时返回空清单与说明，不报错。
    """
    _require_role({"teacher"}, "查看任教课程")
    username = current_username()
    if not username:
        raise ToolError("当前没有用户上下文，无法识别你的工号")

    result = service.teacher_timetable(username)
    if result["total"] == 0:
        return {
            "summary": "你的名下还没有任课课程，可能是教务处还没有为你排课",
            **result,
        }
    name = result["teacher"].get("name") or username
    slots = sum(len(item["slots"]) for item in result["items"])
    widget = widget_service.timetable_widget(
        result["days"],
        title="我的课程",
        total=result["total"],
        footer=f"任教 {result['total']} 门，共 {slots} 个上课时段",
    )
    return widget_service.attach(
        {
            "summary": f"你名下共 {result['total']} 门任课课程、{slots} 个上课时段（{name}）",
            **result,
        },
        widget,
    )


@tool
def schedule_add_entry(
    course_id: str,
    weekday: int,
    start_period: int,
    end_period: int,
    room: str,
) -> dict:
    """给某门课新增一次排课。weekday 用 1～7（周一～周日），节次从 1 开始。

    会检查教室、教师两类冲突；冲突时返回失败与冲突详情，需要换时段或换教室。
    这是改全校课表的操作，只有管理员和教师能用；学生想加课、调课时如实说明没有权限。
    """
    _require_role(STAFF_ROLES, "修改课表")
    # 参数前置校验：课程不存在、周几/节次非法、教室为空都直接拒绝
    _validate_entry_args(course_id, weekday, start_period, end_period, room)
    # 人工审批：权限与参数校验通过后才挂起，避免非法请求被包装成"待确认"
    pending = hitl.maybe_suspend(
        "schedule_add_entry",
        {
            "course_id": course_id,
            "weekday": weekday,
            "start_period": start_period,
            "end_period": end_period,
            "room": room,
        },
    )
    if pending is not None:
        return pending
    try:
        entry = store.add_entry(course_id, weekday, start_period, end_period, room)
    except store.ScheduleConflict as exc:
        detail = "；".join(
            f"{item['course_name']} 周{item['weekday']} 第{item['start_period']}-{item['end_period']}节 "
            f"{item['room']}（占用：{'/'.join(item['reasons'])}）"
            for item in exc.conflicts
        )
        raise ToolError(f"{exc.message}。{detail}")
    except ValueError as exc:
        raise ToolError(str(exc))

    return {
        "summary": f"已排课：{entry['course_name']} 周{weekday} 第{start_period}-{end_period}节 {room}",
        "entry": entry,
    }


@tool
def schedule_auto_plan(
    course_ids: list[str] | None = None,
    rooms: list[str] | None = None,
    weekdays: list[int] | None = None,
) -> dict:
    """自动排课：按 course_ids 的顺序给每门课找空教室和空时段，跳过冲突组合。

    用户说"帮我排课""排一下课""把没排的课排上"时，参数全部留空即可：
    course_ids 留空表示排所有还没排满的课，rooms 留空表示用系统默认教室池，
    weekdays 不传默认周一到周五。每门课排几次由课程的每周上课次数决定。
    排不下的课会出现在 failed 里。
    这是改全校课表的操作，只有管理员和教师能用。
    """
    _require_role(STAFF_ROLES, "自动排课")
    pending = hitl.maybe_suspend(
        "schedule_auto_plan",
        {
            "course_ids": list(course_ids or []),
            "rooms": list(rooms or []),
            "weekdays": list(weekdays or []),
        },
    )
    if pending is not None:
        return pending
    if not course_ids:
        courses = store.list_courses()
        if not courses:
            raise ToolError("当前没有课程，请先导入课程再排课")
        course_ids = [
            item["course_id"]
            for item in courses
            if (item.get("entry_count") or 0) < max(1, int(item.get("periods_per_week") or 1))
        ]
        if not course_ids:
            return {
                "summary": f"全部 {len(courses)} 门课都已排满，无需再排",
                "planned": [],
                "failed": [],
            }
    rooms = rooms or list(service.DEFAULT_ROOMS)

    result = service.plan_courses(course_ids, rooms, weekdays)
    planned = len(result["planned"])
    failed = len(result["failed"])
    return {
        "summary": f"自动排课完成：成功 {planned} 条，失败 {failed} 门",
        **result,
    }


@tool
def schedule_export_excel(teacher: str = "", mine: bool = False) -> dict:
    """把课表导出成 Excel 文件，用户可在「我的文件」里下载。

    用户说「导出我的课表 / 我的课程」时，mine=True；不传教师时，
    学生默认导出自己的已选课表，教师默认导出自己的任课表，保证和
    「我的课表」页面一致。按教师导出时，传 teacher。
    """
    user_id = current_user()
    if not user_id:
        raise ToolError("当前没有用户上下文，无法导出文件")

    role = current_role()
    use_mine = mine or (not teacher and role in {"student", "teacher"})
    # 导出前先确认名下有课：空表导出来只会得到一份没有任何条目的文件，
    # 还容易被说成"已为您导出"，与页面显示的"没有课程"相互矛盾。
    if use_mine:
        if role == "teacher":
            if service.teacher_courses(current_username() or "")["total"] == 0:
                raise ToolError("你的名下还没有任课课程，导出的课表会是空的，暂不导出")
        elif role == "student":
            try:
                if not service.my_courses(current_username() or "")["items"]:
                    raise ToolError("你还没有选课，导出的课表会是空的，暂不导出")
            except service.EnrollError as exc:
                raise ToolError(exc.message) from exc
    try:
        info = service.export_excel(
            user_id,
            teacher=teacher or None,
            mine=use_mine,
            username=current_username(),
            role=role,
        )
    except service.EnrollError as exc:
        raise ToolError(exc.message) from exc
    return {
        "summary": f"已导出 {info['original_name']}，可在「我的文件」里下载",
        "file_id": info["file_id"],
        "name": info["original_name"],
    }


@tool
def schedule_import_students(file_id: str = "", filename: str = "") -> dict:
    """从用户已上传的 Excel 导入学生档案，表头需要：学号、姓名（可选 专业、学分上限）。

    file_id 留空时取用户最近上传的 xlsx；也可以传 filename 按文件名找。
    重复导入会覆盖同名学生的信息。只有管理员能用。
    """
    _require_role(ADMIN_ROLES, "导入学生档案")
    user_id = current_user()
    if not user_id:
        raise ToolError("当前没有用户上下文，无法导入")
    try:
        target = service.resolve_import_file(user_id, file_id, filename)
    except ValueError as exc:
        raise ToolError(str(exc))
    # 文件确认存在后才挂起审批
    pending = hitl.maybe_suspend(
        "schedule_import_students", {"file_id": target, "filename": filename}
    )
    if pending is not None:
        return pending
    try:
        result = service.import_students(user_id, target)
    except ValueError as exc:
        raise ToolError(str(exc))
    return {
        "summary": f"导入完成：成功 {result['imported']} 人，跳过 {len(result['skipped'])} 行",
        **result,
    }


@tool
def schedule_import_choices(file_id: str = "", filename: str = "") -> dict:
    """从用户已上传的 Excel 导入选课意愿，表头需要：学号、课程号（可选 志愿，1=最想上）。

    file_id 留空时取用户最近上传的 xlsx；也可以传 filename 按文件名找。
    学生或课程不存在的那一行会被跳过，并在 skipped 里说明原因。只有管理员能用。
    """
    _require_role(ADMIN_ROLES, "导入选课意愿")
    user_id = current_user()
    if not user_id:
        raise ToolError("当前没有用户上下文，无法导入")
    try:
        target = service.resolve_import_file(user_id, file_id, filename)
    except ValueError as exc:
        raise ToolError(str(exc))
    # 文件确认存在后才挂起审批
    pending = hitl.maybe_suspend(
        "schedule_import_choices", {"file_id": target, "filename": filename}
    )
    if pending is not None:
        return pending
    try:
        result = service.import_choices(user_id, target)
    except ValueError as exc:
        raise ToolError(str(exc))
    return {
        "summary": f"导入完成：成功 {result['imported']} 条意愿，跳过 {len(result['skipped'])} 行",
        **result,
    }


@tool
def schedule_student_info(student_id: str) -> dict:
    """查一个学生的专业/学院、学分上限、已报的选课意愿与学分小计。

    用户问"张三选了多少学分""这个学生还能选几门"时使用。
    管理员和教师可以查任意学生；学生只能查自己（查自己的课更适合用 schedule_my_courses）。
    """
    role = current_role()
    if role == "student":
        if (student_id or "").strip() != current_username():
            raise ToolError(
                "没有权限查看其他同学的档案：学生账号只能查自己。"
                "请如实告诉用户没有这个权限，不要改用其它工具绕过"
            )
    else:
        _require_role(STAFF_ROLES, "查看学生档案")
    try:
        return service.student_profile(student_id)
    except ValueError as exc:
        raise ToolError(str(exc))


@tool
def schedule_course_demand() -> dict:
    """看每门课的容量、报意愿人数、剩余名额与是否报满。

    用户问"哪些课报满了""这门课还有名额吗"时使用。
    """
    items = service.course_demand()
    full = [item["name"] for item in items if item["full"]]
    return {
        "summary": f"共 {len(items)} 门课，其中 {len(full)} 门已报满",
        "items": items,
    }


# ---------------------------------------------------------------- 选课与我的课表


@tool
def schedule_my_timetable() -> dict:
    """查"我的课表"：当前登录学生已选课程的周视图、课程列表与学分合计。

    学生问"我的课表""我周四有什么课"时使用，不需要让学生报学号。
    """
    try:
        result = service.my_timetable(_current_student_id())
    except service.EnrollError as exc:
        raise ToolError(exc.message)
    widget = widget_service.timetable_widget(
        result["days"],
        title="我的课表",
        total=len(result["courses"]),
        footer=f"已选 {len(result['courses'])} 门，共 {result['total_credits']} 学分",
    )
    return widget_service.attach(result, widget)


@tool
def schedule_my_courses() -> dict:
    """列出当前登录学生已选的课程与学分合计。

    学生问"我选了哪些课""我还差多少学分""我想退掉哪门课"时使用。
    卡片里的每门课都带「退这门」按钮，用户点一下就会预填一条退课指令。
    """
    try:
        result = service.my_courses(_current_student_id())
    except service.EnrollError as exc:
        raise ToolError(exc.message)
    widget = widget_service.course_picker_widget(
        result["items"],
        title="已选课程",
        intent="drop",
        hint=f"共 {len(result['items'])} 门，{result['total_credits']}/{result['credit_cap']} 学分",
    )
    return widget_service.attach(result, widget)


@tool
def schedule_enroll(course_id: str) -> dict:
    """给当前登录学生选一门课。course_id 形如 C-001，可以先调 schedule_list_courses 查课程号。

    会逐项检查：是否已选过、课程是否满员、是否超出学分上限、
    与已选课程是否时间冲突。任何一项不通过都会返回失败和具体原因，
    需要如实告诉学生是哪一类冲突，不要替他隐瞒或换个说法。
    """
    student_id = _current_student_id()
    # 参数前置校验：课程不存在属于参数错误，直接报错，不生成审批卡片
    _require_course(course_id)
    pending = hitl.maybe_suspend("schedule_enroll", {"course_id": course_id})
    if pending is not None:
        return pending
    try:
        result = service.enroll(student_id, course_id)
    except service.EnrollError as exc:
        raise ToolError(exc.message)

    slots = "、".join(result["slots"]) if result["slots"] else "这门课还没排课时段"
    return {
        "summary": (
            f"已选上「{result['course_name']}」（{slots}），"
            f"当前已选学分 {result['credits_total']}/{result['credits_cap']}"
        ),
        **result,
    }


@tool
def schedule_enroll_many(course_ids: list[str]) -> dict:
    """给当前登录学生一次提交多门课，逐门返回成功或失败原因，一门失败不影响其它门。

    学生确认选课方案后使用；course_ids 每次最多 20 门。
    失败原因必须如实转述（时间冲突 / 满员 / 超学分 / 已选过），不要隐瞒或换说法。
    """
    student_id = _current_student_id()
    ids = [str(item).strip() for item in (course_ids or []) if str(item).strip()]
    if not ids:
        raise ToolError("course_ids 不能为空")
    if len(ids) > 20:
        raise ToolError("一次最多提交 20 门课")

    pending = hitl.maybe_suspend("schedule_enroll_many", {"course_ids": ids})
    if pending is not None:
        return pending

    result = service.enroll_many(student_id, ids)
    return {
        "summary": (
            f"批量选课完成：成功 {result['ok_count']} 门，"
            f"失败 {result['failed_count']} 门"
        ),
        **result,
    }


@tool
def schedule_drop(course_id: str) -> dict:
    """退掉当前学生已选的一门课，释放名额和时段。

    学生说"退掉这门""换一门"时使用；退课后可以再选别的课。
    """
    student_id = _current_student_id()
    # 参数前置校验：课程不存在时退课必然失败，先拒绝再谈审批
    _require_course(course_id)
    pending = hitl.maybe_suspend("schedule_drop", {"course_id": course_id})
    if pending is not None:
        return pending
    try:
        result = service.drop(student_id, course_id)
    except service.EnrollError as exc:
        raise ToolError(exc.message)
    return {
        "summary": (
            f"已退掉「{result['course_name']}」，当前已选学分 {result['credits_total']}"
        ),
        **result,
    }
