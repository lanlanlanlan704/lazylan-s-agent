# 管理员用户管理接口测试（契约 6.12–6.16）。
# 每个用例使用独立的临时库、头像目录和文档工作区，避免互相污染。

import time

import pytest
from fastapi.testclient import TestClient

from app.agent.chat.models import AgentChatRecord, AgentSession
from app.agent.documents import store as doc_store
from app.agent.documents.models import AgentFile
from app.agent.memory.models import AgentUserMemory
from app.agent.schedule.models import (
    ScheduleChoice,
    ScheduleCourse,
    ScheduleEnrollment,
)
from app.auth import settings
from app.auth.models import (
    AccessToken,
    RefreshToken,
    StudentProfile,
    TeacherProfile,
    User,
    UserAvatar,
    Visitor,
)
from app.auth import store
from app.database import dispose_engines, get_session, init_db
from app.main import app


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    # 独立临时库 + 独立头像 / 文档目录
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("AVATAR_DIR", str(tmp_path / "avatars"))
    monkeypatch.setenv("DOC_WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("DEFAULT_RESET_PASSWORD", "123456")
    init_db()
    yield
    dispose_engines()


@pytest.fixture
def client():
    return TestClient(app)


def _login(client, username="admin", password="123456", login_type="user"):
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password, "login_type": login_type},
    )


def _headers(client, username="admin", password="123456", login_type="user") -> dict:
    """登录并返回带 Authorization 头的请求头。"""
    body = _login(client, username, password, login_type).json()
    return {"Authorization": f"Bearer {body['data']['token']}"}


def _list(client, headers, **params):
    return client.get("/api/v1/auth/admin/users", headers=headers, params=params)


def _create(client, headers, **payload):
    return client.post("/api/v1/auth/admin/users", headers=headers, json=payload)


def _find(items, username):
    return next(item for item in items if item["username"] == username)


# ---------------------------------------------------------------- 鉴权


def test_list_requires_login(client):
    body = client.get("/api/v1/auth/admin/users").json()
    assert body["code"] == 1002


def test_list_forbidden_for_non_admin(client):
    headers = _headers(client, "222608854005")  # 初始学生账号
    assert _list(client, headers).json()["code"] == 1003


def test_list_forbidden_for_visitor(client):
    store.create_visitor("13800138000", "123456")
    headers = _headers(client, "13800138000", "123456", login_type="visitor")
    assert _list(client, headers).json()["code"] == 1003


# ---------------------------------------------------------------- 列表


def test_list_groups_roles_and_profiles(client):
    headers = _headers(client)
    _create(
        client,
        headers,
        role="teacher",
        username="t100",
        name="王老师",
        title="副教授",
        department="计算机科学与技术学院",
    )
    _create(
        client,
        headers,
        role="student",
        username="222608854006",
        name="张三",
        grade="2026级",
        department="计算机科学与技术学院",
    )
    store.create_visitor("13800138000", "123456")

    body = _list(client, headers, page_size=100).json()
    assert body["code"] == 0
    data = body["data"]
    assert data["counts"] == {"admin": 1, "teacher": 1, "student": 2, "visitor": 1}

    teacher = _find(data["items"], "t100")
    assert teacher["role"] == "teacher"
    assert teacher["name"] == "王老师"
    assert teacher["title"] == "副教授"
    assert teacher["department"] == "计算机科学与技术学院"

    student = _find(data["items"], "222608854006")
    assert student["name"] == "张三"
    assert student["grade"] == "2026级"

    visitor = next(item for item in data["items"] if item["role"] == "visitor")
    assert visitor["username"] == "13800138000"
    assert visitor["status"] == "normal"

    # 排序：管理员 → 教师 → 学生 → 游客
    roles = [item["role"] for item in data["items"]]
    assert roles == sorted(roles, key=lambda r: ["admin", "teacher", "student", "visitor"].index(r))


def test_list_filters_by_role_and_keeps_counts(client):
    headers = _headers(client)
    _create(client, headers, role="teacher", username="t100", name="王老师")

    body = _list(client, headers, role="teacher").json()
    assert body["code"] == 0
    assert [item["role"] for item in body["data"]["items"]] == ["teacher"]
    assert body["data"]["counts"]["student"] == 1


def test_list_rejects_invalid_role(client):
    headers = _headers(client)
    body = _list(client, headers, role="root").json()
    assert body["code"] == 1001


def test_list_pagination(client):
    headers = _headers(client)
    for number in range(3):
        _create(client, headers, role="teacher", username=f"t20{number}", name=f"老师{number}")

    first = _list(client, headers, role="teacher", page=1, page_size=2).json()["data"]
    second = _list(client, headers, role="teacher", page=2, page_size=2).json()["data"]
    assert len(first["items"]) == 2
    assert len(second["items"]) >= 1
    assert first["total"] == 3  # 新增的 3 个教师
    assert {item["user_id"] for item in first["items"]}.isdisjoint(
        {item["user_id"] for item in second["items"]}
    )


# ---------------------------------------------------------------- 新增


def test_create_user_rejects_unknown_department(client):
    headers = _headers(client)

    body = _create(
        client,
        headers,
        role="teacher",
        username="t9001",
        name="测试教师",
        department="不存在学院",
    ).json()

    assert body["code"] == 1001
    assert store.get_user_by_username("t9001") is None


def test_create_student_creates_profile_and_schedule_student(client):
    headers = _headers(client)
    body = _create(
        client,
        headers,
        role="student",
        username="222608854006",
        name="张三",
        grade="2026级",
        department="计算机科学与技术学院",
    ).json()
    assert body["code"] == 0
    assert body["data"]["username"] == "222608854006"
    assert body["data"]["name"] == "张三"
    assert body["data"]["department_id"] == "c03"

    with get_session() as db:
        profile = db.get(StudentProfile, "222608854006")
        assert profile is not None and profile.name == "张三"
        assert profile.department_id == "c03"
    assert store.get_user_by_username("222608854006") is not None

    # 学生档案里带默认学分上限，排课模块直接读取
    assert _login(client, "222608854006", "123456").json()["code"] == 0

    from app.agent.schedule import store as schedule_store

    student = schedule_store.get_student("222608854006")
    assert student is not None and student["credit_cap"] == 25.0


def test_create_teacher_creates_profile(client):
    headers = _headers(client)
    body = _create(
        client,
        headers,
        role="teacher",
        username="t100",
        name="王老师",
        title="副教授",
        department="计算机科学与技术学院",
    ).json()
    assert body["code"] == 0

    with get_session() as db:
        profile = db.get(TeacherProfile, "t100")
        assert profile is not None
        assert (profile.name, profile.title, profile.department) == (
            "王老师",
            "副教授",
            "计算机科学与技术学院",
        )


def test_create_admin_has_no_profile(client):
    headers = _headers(client)
    body = _create(client, headers, role="admin", username="admin2").json()
    assert body["code"] == 0
    assert body["data"]["role"] == "admin"

    with get_session() as db:
        assert db.get(StudentProfile, "admin2") is None
        assert db.get(TeacherProfile, "admin2") is None


def test_create_rejects_invalid_input(client):
    headers = _headers(client)
    assert _create(client, headers, role="visitor", username="v100").json()["code"] == 1001
    assert _create(client, headers, role="student", username="", name="张三").json()["code"] == 1001
    assert _create(client, headers, role="student", username="bad name", name="张三").json()["code"] == 1001
    assert _create(client, headers, role="teacher", username="t100").json()["code"] == 1001

    # 重复账号
    assert _create(client, headers, role="student", username="dup", name="张三").json()["code"] == 0
    assert _create(client, headers, role="teacher", username="dup", name="李老师").json()["code"] == 1001


# ---------------------------------------------------------------- 修改


def test_update_student_profile_syncs_schedule_name(client):
    headers = _headers(client)
    created = _create(
        client, headers, role="student", username="222608854006", name="张三"
    ).json()["data"]

    body = client.patch(
        f"/api/v1/auth/admin/users/{created['user_id']}",
        headers=headers,
        json={"name": "张四", "grade": "2025级", "department": "理学院"},
    ).json()
    assert body["code"] == 0
    assert body["data"]["name"] == "张四"

    with get_session() as db:
        profile = db.get(StudentProfile, "222608854006")
        assert (profile.name, profile.grade, profile.department) == ("张四", "2025级", "理学院")

    from app.agent.schedule import store as schedule_store

    assert schedule_store.get_student("222608854006")["name"] == "张四"


def test_update_teacher_profile(client):
    headers = _headers(client)
    created = _create(
        client, headers, role="teacher", username="t100", name="王老师"
    ).json()["data"]

    body = client.patch(
        f"/api/v1/auth/admin/users/{created['user_id']}",
        headers=headers,
        json={"name": "李老师", "title": "讲师", "department": "理学院"},
    ).json()
    assert body["code"] == 0

    with get_session() as db:
        profile = db.get(TeacherProfile, "t100")
        assert (profile.name, profile.title, profile.department) == ("李老师", "讲师", "理学院")


def test_update_visitor_status_blocks_login(client):
    visitor = store.create_visitor("13800138000", "123456")
    headers = _headers(client)

    body = client.patch(
        f"/api/v1/auth/admin/users/{visitor['user_id']}",
        headers=headers,
        json={"status": "disabled"},
    ).json()
    assert body["code"] == 0
    assert body["data"]["status"] == "disabled"
    assert _login(client, "13800138000", "123456", "visitor").json()["code"] == 1003

    body = client.patch(
        f"/api/v1/auth/admin/users/{visitor['user_id']}",
        headers=headers,
        json={"status": "normal"},
    ).json()
    assert body["code"] == 0
    assert _login(client, "13800138000", "123456", "visitor").json()["code"] == 0


def test_update_admin_profile_is_rejected(client):
    headers = _headers(client)
    me = client.get("/api/v1/auth/me", headers=headers).json()["data"]
    body = client.patch(
        f"/api/v1/auth/admin/users/{me['user_id']}",
        headers=headers,
        json={"name": "管理员甲"},
    ).json()
    assert body["code"] == 1001


def test_update_unknown_user(client):
    headers = _headers(client)
    body = client.patch(
        "/api/v1/auth/admin/users/u-999",
        headers=headers,
        json={"name": "张三"},
    ).json()
    assert body["code"] == 1004


# ---------------------------------------------------------------- 重置密码


def test_reset_password_revokes_old_tokens(client):
    headers = _headers(client)
    created = _create(
        client, headers, role="student", username="222608854006", name="张三"
    ).json()["data"]

    target_headers = _headers(client, "222608854006", "123456")
    assert client.get("/api/v1/auth/me", headers=target_headers).json()["code"] == 0

    body = client.post(
        f"/api/v1/auth/admin/users/{created['user_id']}/reset-password",
        headers=headers,
    ).json()
    assert body["code"] == 0

    # 旧 access token 立即失效，账号仍可用默认密码重新登录
    assert client.get("/api/v1/auth/me", headers=target_headers).json()["code"] == 1002
    assert _login(client, "222608854006", "123456").json()["code"] == 0


def test_reset_own_password_is_rejected(client):
    headers = _headers(client)
    me = client.get("/api/v1/auth/me", headers=headers).json()["data"]
    body = client.post(
        f"/api/v1/auth/admin/users/{me['user_id']}/reset-password",
        headers=headers,
    ).json()
    assert body["code"] == 1001


# ---------------------------------------------------------------- 删除


def _seed_related_data(user_id: str, username: str, role: str = "student") -> dict:
    """给待删除账号造一套关联数据，返回磁盘路径用于断言。"""
    now = time.time()
    avatar_path = settings.avatar_dir() / f"{user_id}.png"
    avatar_path.write_bytes(b"fake-png")
    store.save_avatar(user_id, avatar_path.name)

    file_info = doc_store.save_bytes(user_id, "笔记.txt", "txt", b"hello")
    workspace_dir = doc_store.workspace_root() / user_id
    with get_session() as db:
        db.add(
            AgentSession(
                session_id="S-TEST-1",
                user_id=user_id,
                title="测试会话",
                pinned=False,
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            AgentChatRecord(
                session_id="S-TEST-1",
                user_id=user_id,
                username=username,
                user_message="你好",
                input="你好",
                output="你好",
                created_at=now,
            )
        )
        db.add(AgentUserMemory(user_id=user_id, content="用户偏好简洁回答", created_at=now))
        if role == "student":
            db.add(ScheduleChoice(student_id=username, course_id="C-001", priority=1, created_at=now))
            db.add(ScheduleEnrollment(student_id=username, course_id="C-001", created_at=now))
        db.commit()

    return {
        "avatar": avatar_path,
        "file_id": file_info["file_id"],
        "workspace_dir": workspace_dir,
    }


def test_delete_student_removes_all_related_data(client):
    headers = _headers(client)
    created = _create(
        client, headers, role="student", username="222608854006", name="张三"
    ).json()["data"]
    user_id = created["user_id"]
    paths = _seed_related_data(user_id, "222608854006")

    # 造一条登录 token
    _login(client, "222608854006", "123456")

    body = client.delete(f"/api/v1/auth/admin/users/{user_id}", headers=headers).json()
    assert body["code"] == 0

    with get_session() as db:
        assert db.get(User, user_id) is None
        assert db.get(StudentProfile, "222608854006") is None
        assert db.query(AccessToken).filter(AccessToken.user_id == user_id).count() == 0
        assert db.query(RefreshToken).filter(RefreshToken.user_id == user_id).count() == 0
        assert db.get(UserAvatar, user_id) is None
        assert db.query(AgentSession).filter(AgentSession.user_id == user_id).count() == 0
        assert db.query(AgentChatRecord).filter(AgentChatRecord.user_id == user_id).count() == 0
        assert db.query(AgentUserMemory).filter(AgentUserMemory.user_id == user_id).count() == 0
        assert db.query(AgentFile).filter(AgentFile.user_id == user_id).count() == 0
        assert db.query(StudentProfile).filter(StudentProfile.student_id == "222608854006").count() == 0
        assert db.query(ScheduleChoice).filter(ScheduleChoice.student_id == "222608854006").count() == 0
        assert (
            db.query(ScheduleEnrollment)
            .filter(ScheduleEnrollment.student_id == "222608854006")
            .count()
            == 0
        )

    # 磁盘：头像与文档都要删掉
    assert not paths["avatar"].exists()
    leftover = list(paths["workspace_dir"].glob("*")) if paths["workspace_dir"].exists() else []
    assert leftover == []


def test_delete_teacher_keeps_courses(client):
    headers = _headers(client)
    created = _create(
        client, headers, role="teacher", username="t100", name="王老师"
    ).json()["data"]

    with get_session() as db:
        db.add(
            ScheduleCourse(
                course_id="C-100",
                name="测试课",
                teacher="王老师",
                credits=3.0,
                weeks="1-16",
                periods_per_week=1,
                capacity=60,
            )
        )
        db.commit()

    body = client.delete(f"/api/v1/auth/admin/users/{created['user_id']}", headers=headers).json()
    assert body["code"] == 0

    with get_session() as db:
        assert db.get(User, created["user_id"]) is None
        assert db.get(TeacherProfile, "t100") is None
        assert db.get(ScheduleCourse, "C-100") is not None


def test_delete_visitor_removes_related_data(client):
    visitor = store.create_visitor("13800138000", "123456")
    _login(client, "13800138000", "123456", "visitor")
    _seed_related_data(visitor["user_id"], "13800138000", role="visitor")

    admin_headers = _headers(client)
    body = client.delete(
        f"/api/v1/auth/admin/users/{visitor['user_id']}", headers=admin_headers
    ).json()
    assert body["code"] == 0

    with get_session() as db:
        assert db.get(Visitor, visitor["user_id"]) is None
        assert db.query(AgentSession).filter(AgentSession.user_id == visitor["user_id"]).count() == 0


def test_delete_self_is_rejected(client):
    headers = _headers(client)
    me = client.get("/api/v1/auth/me", headers=headers).json()["data"]
    body = client.delete(f"/api/v1/auth/admin/users/{me['user_id']}", headers=headers).json()
    assert body["code"] == 1001


def test_delete_unknown_user(client):
    headers = _headers(client)
    body = client.delete("/api/v1/auth/admin/users/u-999", headers=headers).json()
    assert body["code"] == 1004
