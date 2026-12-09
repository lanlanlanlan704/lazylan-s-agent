# 选课与「我的课表」测试：选课四类检查、周视图、接口权限、冲突演示数据。

import pytest
from fastapi.testclient import TestClient

from app.agent.schedule import seed, service, store
from app.auth import store as auth_store
from app.main import app

client = TestClient(app)

STUDENT = "2022000001"  # 种子里的第一个学生（计科2201）


def _course(course_id, name, teacher, credits=2.0, capacity=60):
    store.upsert_course(course_id, name, teacher, credits, "1-16", 1, capacity=capacity)


def _same_time_pair():
    """两门教师 / 教室都不同的课，排在同一个空时段（周六）。

    排课本身不冲突，但学生同时选两门会撞时间，用来测选课冲突。
    """
    _course("C-A", "测试课甲", "甲老师")
    _course("C-B", "测试课乙", "乙老师")
    store.add_entry("C-A", 6, 1, 2, "Z1-101")
    store.add_entry("C-B", 6, 1, 2, "Z1-102")


def _same_teacher_pair():
    """两门同教师的课，其中一门已排课，用来测排课冲突。"""
    _course("C-X", "测试课X", "同一老师")
    _course("C-Y", "测试课Y", "同一老师")
    store.add_entry("C-X", 7, 1, 2, "Z2-101")


@pytest.fixture
def seeded():
    auth_store.ensure_demo_student()
    seed.seed()
    store.upsert_student(STUDENT, "张明", "计算机", credit_cap=25.0)
    return STUDENT


# ---------------------------------------------------------------- 选课


def test_enroll_success(seeded):
    result = service.enroll(STUDENT, "C-003")  # 计算机网络，周五 3-4

    assert result["course_id"] == "C-003"
    assert result["credits_total"] == pytest.approx(3.0)
    assert store.is_enrolled(STUDENT, "C-003")


def test_enroll_duplicate(seeded):
    service.enroll(STUDENT, "C-003")

    with pytest.raises(service.EnrollError) as exc:
        service.enroll(STUDENT, "C-003")

    assert "已经选过" in exc.value.message


def test_duplicate_blocked_at_db_level(seeded):
    """不靠 service 的预检查也不该出现两条：唯一索引兜底。"""
    service.enroll(STUDENT, "C-003")

    with pytest.raises(ValueError):
        store.add_enrollment(STUDENT, "C-003")

    assert len([x for x in store.list_enrollments(STUDENT) if x["course_id"] == "C-003"]) == 1


def test_enroll_time_conflict(seeded):
    """两门课同一时段、不同教室，先选一门再选另一门必然时间冲突。"""
    _same_time_pair()
    service.enroll(STUDENT, "C-A")

    with pytest.raises(service.EnrollError) as exc:
        service.enroll(STUDENT, "C-B")

    assert "时间冲突" in exc.value.message
    assert exc.value.conflicts
    assert exc.value.conflicts[0]["course_name"] == "测试课甲"


def test_enroll_rejects_full_course(seeded):
    store.upsert_course("C-BUSY", "演示·满员课", "李娜", 1.0, "1-16", 0, capacity=1)
    store.upsert_student("2099000001", "占位同学", "软件工程", credit_cap=25)
    service.enroll("2099000001", "C-BUSY")

    with pytest.raises(service.EnrollError) as exc:
        service.enroll(STUDENT, "C-BUSY")

    assert "满员" in exc.value.message


def test_enroll_rejects_over_credit_cap(seeded):
    store.upsert_student("2099000002", "学分很小的同学", "软件工程", credit_cap=2)

    with pytest.raises(service.EnrollError) as exc:
        service.enroll("2099000002", "C-003")  # 3 学分，超过 2

    assert "超过上限" in exc.value.message


def test_enroll_requires_student_profile(seeded):
    with pytest.raises(service.EnrollError) as exc:
        service.enroll("2099999999", "C-003")

    assert "学生档案" in exc.value.message


def test_enroll_uses_student_profile(seeded):
    """学生档案存在即可选课，排课模块不再单独维护学生名单。"""
    service.enroll("222608854005", "C-003")

    assert store.is_enrolled("222608854005", "C-003")
    assert store.get_student("222608854005")["name"] == "牛旭东"


def test_enroll_unknown_course(seeded):
    with pytest.raises(service.EnrollError) as exc:
        service.enroll(STUDENT, "C-404")

    assert "没有这门课" in exc.value.message


# ---------------------------------------------------------------- 我的课表


def test_my_timetable_empty(seeded):
    data = service.my_timetable(STUDENT)

    assert data["days"] == []
    assert data["courses"] == []
    assert data["total_credits"] == 0


def test_my_timetable_after_enroll(seeded):
    service.enroll(STUDENT, "C-003")
    data = service.my_timetable(STUDENT)

    assert data["student"]["student_id"] == STUDENT
    assert [course["course_id"] for course in data["courses"]] == ["C-003"]
    assert data["days"]
    names = [item["course_name"] for day in data["days"] for item in day["items"]]
    assert names == ["计算机网络"]
    assert data["total_credits"] == pytest.approx(3.0)


def test_my_courses_lists_credits(seeded):
    service.enroll(STUDENT, "C-003")
    data = service.my_courses(STUDENT)

    assert data["items"][0]["course_name"] == "计算机网络"
    assert data["credit_cap"] > 0


# ---------------------------------------------------------------- 冲突检测


def test_conflict_reasons_cover_room_and_teacher(seeded):
    """同教室、同教师时，两类原因都要命中。"""
    _same_teacher_pair()

    conflicts = store.find_conflicts("C-Y", 7, 1, 2, "Z2-101")

    reasons = {reason for item in conflicts for reason in item["reasons"]}
    assert {"教室", "教师"} <= reasons


def test_normal_add_entry_rejects_conflict(seeded):
    """正常排课会被冲突检查拦住，不会写进冲突时段。"""
    _same_teacher_pair()

    with pytest.raises(store.ScheduleConflict):
        store.add_entry("C-Y", 7, 1, 2, "Z2-101")


def test_mentions_course_action(seeded):
    """带了课程名和动作词才挂工具；纯问概念不挂。"""
    assert service.mentions_course_action("选数据结构")
    assert service.mentions_course_action("我想上操作系统")
    assert service.mentions_course_action("C-003 还能选吗")
    assert not service.mentions_course_action("数据结构是什么")
    assert not service.mentions_course_action("今天天气怎么样")


# ---------------------------------------------------------------- 课程清单（交给模型判断）


def test_course_catalog_for_student(seeded):
    """清单要能让模型自己判断：时段、余量、是否已选、与已选课程是否冲突。"""
    _same_time_pair()
    service.enroll(STUDENT, "C-A")
    catalog = service.course_catalog(STUDENT)
    by_id = {item["course_id"]: item for item in catalog["items"]}

    assert by_id["C-A"]["enrolled"] is True
    assert by_id["C-A"]["slots"]
    assert any(part in by_id["C-A"]["slots"][0] for part in ("上午", "下午", "晚上"))
    assert by_id["C-A"]["remaining"] == by_id["C-A"]["capacity"] - 1
    # C-B 与已选的 C-A 同时段，清单里要标出冲突
    assert by_id["C-B"]["conflicts_with_enrolled"]
    assert catalog["credits_total"] == pytest.approx(2.0)
    assert catalog["credit_cap"] > 0


def test_course_catalog_without_student(seeded):
    """管理员视角：只给课程信息，不带个人已选/冲突标记。"""
    catalog = service.course_catalog()

    assert catalog["student"] is None
    assert all(item["enrolled"] is False for item in catalog["items"])


def test_enroll_many_partial_failure(seeded):
    """批量选课一门失败不影响其它门，逐门返回原因。"""
    _same_time_pair()
    result = service.enroll_many(STUDENT, ["C-003", "C-A", "C-B"])

    assert result["ok_count"] == 2
    assert result["failed_count"] == 1
    failed = [item for item in result["results"] if not item["ok"]]
    assert failed[0]["course_id"] == "C-B"
    assert "冲突" in failed[0]["reason"]


def test_drop_course(seeded):
    service.enroll(STUDENT, "C-003")

    result = service.drop(STUDENT, "C-003")

    assert result["course_name"] == "计算机网络"
    assert result["credits_total"] == 0
    assert not store.is_enrolled(STUDENT, "C-003")


def test_drop_without_enrollment(seeded):
    with pytest.raises(service.EnrollError) as exc:
        service.drop(STUDENT, "C-003")

    assert "没有选" in exc.value.message


# ---------------------------------------------------------------- 接口权限


def _headers(username: str, password: str = "abc12345") -> dict:
    body = client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    ).json()
    assert body["code"] == 0, body
    return {"Authorization": f"Bearer {body['data']['token']}"}


def test_api_requires_login(seeded):
    body = client.get("/api/v1/agent/schedule/mine").json()

    assert body["code"] == 1002


def test_api_rejects_non_student(seeded):
    body = client.get(
        "/api/v1/agent/schedule/mine", headers=_headers("admin", "123456")
    ).json()

    assert body["code"] == 1003


def test_api_student_without_profile(seeded):
    """学生账号，但学号在学生档案里查不到（既没档案也没排课记录）。"""
    auth_store.create_user("2099999999", "abc12345", role="student")

    body = client.get(
        "/api/v1/agent/schedule/mine", headers=_headers("2099999999")
    ).json()

    assert body["code"] == 1004
    assert "学生档案" in body["message"]


def test_api_student_with_profile_gets_empty_timetable(seeded):
    """有学生档案、还没选课：返回空课表而不是报错。"""
    body = client.get(
        "/api/v1/agent/schedule/mine", headers=_headers("222608854005", "123456")
    ).json()

    assert body["code"] == 0
    assert body["data"]["days"] == []
    assert body["data"]["student"]["name"] == "牛旭东"


def test_api_returns_timetable(seeded):
    auth_store.create_user(STUDENT, "abc12345", role="student")
    service.enroll(STUDENT, "C-003")

    body = client.get(
        "/api/v1/agent/schedule/mine", headers=_headers(STUDENT)
    ).json()

    assert body["code"] == 0
    assert body["data"]["student"]["student_id"] == STUDENT
    assert body["data"]["courses"][0]["course_name"] == "计算机网络"
