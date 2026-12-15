# 「我的课表 / 我的课程」导出接口的回归测试：学生导已选课表、教师导任课表，
# 空课表与未选课不生成文件，角色与登录态按契约返回错误壳。

import io

import pytest
from fastapi.testclient import TestClient

from app.agent.schedule import seed, service, store
from app.auth import store as auth_store
from app.main import app

client = TestClient(app)

STUDENT = "2022000001"  # 测试用学生（种子之外，夹具里单独建号）
EXPORT_URL = "/api/v1/agent/schedule/mine/export"


def _headers(username: str, password: str = "abc12345") -> dict:
    body = client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    ).json()
    assert body["code"] == 0, body
    return {"Authorization": f"Bearer {body['data']['token']}"}


@pytest.fixture
def seeded():
    auth_store.ensure_demo_student()
    seed.seed()
    store.upsert_student(STUDENT, "张明", "计算机", credit_cap=25.0)
    auth_store.create_user(STUDENT, "abc12345", role="student")
    return STUDENT


def _workbook_text(content: bytes) -> str:
    """把导出的 xlsx 读成纯文本，用来断言课程与教师名确实写进去了。"""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(content))
    return "\n".join(
        str(cell.value)
        for row in wb.active.iter_rows()
        for cell in row
        if cell.value is not None
    )


# ---------------------------------------------------------------- 学生


def test_student_export_requires_login():
    body = client.get(EXPORT_URL).json()
    assert body["code"] == 1002


def test_export_rejects_other_roles(seeded):
    headers = _headers("admin", "123456")  # 管理员没有个人课表

    body = client.get(EXPORT_URL, headers=headers).json()
    assert body["code"] == 1003


def test_student_export_needs_courses(seeded):
    body = client.get(EXPORT_URL, headers=_headers(STUDENT)).json()

    assert body["code"] == 1004
    assert "选课" in body["message"]


def test_student_export_returns_selected_courses(seeded):
    service.enroll(STUDENT, "C-003")  # 计算机网络

    res = client.get(EXPORT_URL, headers=_headers(STUDENT))

    assert res.status_code == 200
    assert "spreadsheetml" in res.headers["content-type"]
    assert "filename*=UTF-8''" in res.headers["content-disposition"]
    text = _workbook_text(res.content)
    assert "计算机网络" in text
    assert "我的课表" in text


# ---------------------------------------------------------------- 教师


def test_teacher_export_requires_courses(seeded):
    headers = _headers("t001", "123456")  # 演示教师，名下没有任课课程

    body = client.get(EXPORT_URL, headers=headers).json()

    assert body["code"] == 1004
    assert "任课" in body["message"]


def test_teacher_export_returns_teaching_courses(seeded):
    headers = _headers("t1001", "123456")  # 张伟，任教数据结构

    res = client.get(EXPORT_URL, headers=headers)

    assert res.status_code == 200
    assert "filename*=UTF-8''" in res.headers["content-disposition"]
    text = _workbook_text(res.content)
    assert "数据结构" in text
    assert "张伟" in text
    assert "我的课程" in text


def test_teacher_export_does_not_include_other_teachers(seeded):
    headers = _headers("t1001", "123456")

    text = _workbook_text(client.get(EXPORT_URL, headers=headers).content)

    # t1002 的「操作系统」不能出现在张伟的导出里
    assert "操作系统" not in text
