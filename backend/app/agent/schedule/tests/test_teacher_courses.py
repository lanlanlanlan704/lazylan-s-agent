# 教师表与课程表关联、教师「我的课程」的回归测试。

import pytest
from fastapi.testclient import TestClient

from app.agent.schedule import seed, service, store
from app.auth import store as auth_store
from app.auth.models import TeacherProfile
from app.database import get_session
from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


def _login(client, username, password="123456"):
    return client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )


def _headers(client, username, password="123456") -> dict:
    body = _login(client, username, password).json()
    return {"Authorization": f"Bearer {body['data']['token']}"}


# ---------------------------------------------------------------- 关联


def test_seed_links_courses_to_teacher_profiles():
    seed.seed()

    course = store.get_course("C-001")
    assert course["teacher_id"] == "t1001"
    assert course["teacher"] == "张伟"
    assert course["teacher_title"] == "教授"
    assert course["teacher_college"] == "计算机科学与技术学院"

    profile = auth_store.get_teacher_profile("t1001")
    assert profile is not None and profile["name"] == "张伟"

    # 档案自动补了登录账号，默认密码可登录
    account = auth_store.get_user_by_username("t1001")
    assert account is not None and account["role"] == "teacher"
    assert auth_store.verify_password("123456", account["password_hash"])


def test_all_demo_courses_are_linked():
    seed.seed()

    linked = {
        item["course_id"]: item["teacher_id"]
        for item in store.list_courses()
        if item["course_id"].startswith("C-0")
    }
    assert linked["C-001"] == "t1001"
    assert linked["C-002"] == "t1002"
    assert linked["C-003"] == "t1003"
    assert linked["C-004"] == "t1004"
    assert linked["C-005"] == "t1005"
    assert linked["C-006"] == "t1006"
    assert linked["C-007"] == "t1007"
    assert linked["C-008"] == "t1008"


def test_seed_removes_legacy_conflict_courses():
    """早期故意冲突的演示课不再保留，启动时清掉课程与排课记录。"""
    store.upsert_course("C-009", "演示·软件工程导论", "张伟", 3.0)
    store.add_entry("C-009", 1, 7, 8, "A1-205")

    seed.seed()

    assert store.get_course("C-009") is None
    assert store.list_entries(course_id="C-009") == []


def test_teacher_rename_reflects_in_course():
    seed.seed()

    with get_session() as db:
        row = db.get(TeacherProfile, "t1001")
        row.name = "张伟华"
        db.commit()

    course = store.get_course("C-001")
    assert course["teacher"] == "张伟华"
    assert store.list_entries(course_id="C-001")[0]["teacher"] == "张伟华"


def test_legacy_course_without_teacher_id_still_shows_name():
    """旧数据 / 未关联的课程回退显示 teacher 文本，不会变成空白。"""
    store.upsert_course("C-LEGACY", "旧课", "临时老师", 2.0)

    course = store.get_course("C-LEGACY")
    assert course["teacher_id"] == ""
    assert course["teacher"] == "临时老师"


def test_teacher_filter_accepts_name_and_id():
    seed.seed()

    by_name = store.list_entries(teacher="张伟")
    by_id = store.list_entries(teacher="t1001")
    assert by_name and len(by_name) == len(by_id)
    assert all(item["teacher"] == "张伟" for item in by_name)

    others = store.list_entries(teacher="李娜")
    assert others and all(item["course_id"] == "C-002" for item in others)


# ---------------------------------------------------------------- 我的课程


def test_teacher_courses_lists_own_courses():
    seed.seed()

    data = service.teacher_courses("t1001")
    assert data["teacher"]["name"] == "张伟"
    assert data["total"] == 1
    ids = {item["course_id"] for item in data["items"]}
    assert ids == {"C-001"}

    course = next(item for item in data["items"] if item["course_id"] == "C-001")
    assert course["name"] == "数据结构"
    assert course["slots"]
    assert course["entries"][0]["weekday_name"] in {"周一", "周三"}


def test_teacher_courses_counts_enrollments():
    seed.seed()
    student_id = "2022000001"
    store.upsert_student(student_id, "张明", "计算机", credit_cap=25.0)
    service.enroll(student_id, "C-001")

    data = service.teacher_courses("t1001")
    course = next(item for item in data["items"] if item["course_id"] == "C-001")
    assert course["enrolled_count"] == 1
    assert course["remaining"] == course["capacity"] - 1


def test_course_inherits_teacher_department():
    seed.seed()

    course = store.get_course("C-001")

    assert course["department_id"] == "c03"
    assert course["department_name"] == "计算机科学与技术学院"


def test_course_department_can_be_overridden():
    seed.seed()
    store.upsert_course(
        "C-DEPT", "跨院课", "张伟", 2.0, "1-16", 1,
        teacher_id="t1001", department_id="c06",
    )

    course = store.get_course("C-DEPT")

    assert course["department_id"] == "c06"


def test_teacher_courses_empty_for_unassigned_teacher():
    seed.seed()
    data = service.teacher_courses("t001")  # 王老师没有任课课程

    assert data["teacher"]["name"] == "王老师"
    assert data["items"] == []
    assert data["total"] == 0


# ---------------------------------------------------------------- 接口


def test_teacher_mine_api_requires_teacher(client):
    seed.seed()

    anonymous = client.get("/api/v1/agent/schedule/teacher/mine").json()
    assert anonymous["code"] == 1002

    student_headers = _headers(client, "222608854005")
    forbidden = client.get(
        "/api/v1/agent/schedule/teacher/mine", headers=student_headers
    ).json()
    assert forbidden["code"] == 1003


def test_teacher_mine_api_returns_courses(client):
    seed.seed()
    headers = _headers(client, "t1001")

    body = client.get("/api/v1/agent/schedule/teacher/mine", headers=headers).json()

    assert body["code"] == 0
    data = body["data"]
    assert data["teacher"]["name"] == "张伟"
    assert data["total"] == 1
    assert all(item["slots"] for item in data["items"])
