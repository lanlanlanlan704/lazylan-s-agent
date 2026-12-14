# 教师「我的课程」工具、教师查询口子收紧与空课表导出的回归测试。
# 背景：教师 t001 名下没有任课课程，在助手里说「我要看我的课表」时，
# 模型调用不带过滤的 schedule_query，拿到了全校课表并把别人的课展示了出来。

import pytest

from app.agent.documents import registry
from app.agent.schedule import seed, store, tools  # noqa: F401  导入即注册排课工具


@pytest.fixture(autouse=True)
def clear_identity():
    """每个用例结束后清空身份，避免 ContextVar 串到后面的用例。"""
    yield
    registry.set_current_user("")
    registry.set_current_username("")
    registry.set_current_role("")


def _login(role: str, username: str = "u1") -> None:
    registry.set_current_user(f"uid-{username}")
    registry.set_current_username(username)
    registry.set_current_role(role)


# ---------------------------------------------------------------- 教师自己的课程


def test_teacher_my_teaching_returns_own_courses():
    """教师按登录工号拿到自己的任课课程、时段与课表卡片。"""
    seed.seed()
    _login("teacher", "t1001")

    result = registry.execute("schedule_my_teaching", {})

    assert result["ok"] is True
    assert result["total"] == 1
    assert [item["name"] for item in result["items"]] == ["数据结构"]
    assert result["entry_count"] == 2
    assert result["days"]
    assert result["widget"]["type"] == "schedule_grid"


def test_teacher_my_teaching_empty_is_not_an_error():
    """名下没有任课课程时明确返回空结论，不抛错、不产生课表卡片。"""
    seed.seed()
    _login("teacher", "t001")

    result = registry.execute("schedule_my_teaching", {})

    assert result["ok"] is True
    assert result["total"] == 0
    assert result["items"] == []
    assert "没有任课课程" in result["summary"]
    assert "widget" not in result


@pytest.mark.parametrize("role", ["student", "visitor", "admin", ""])
def test_my_teaching_denied_for_non_teacher(role):
    """只有教师账号能查自己的任教课程；其它角色与无身份都拒绝。"""
    seed.seed()
    _login(role, "u1")

    result = registry.execute("schedule_my_teaching", {})

    assert result["ok"] is False
    assert "权限" in result["error"]


# ---------------------------------------------------------------- 教师查询默认只看自己


def test_teacher_query_without_filter_only_returns_own_schedule():
    seed.seed()
    _login("teacher", "t1001")

    result = registry.execute("schedule_query", {})

    assert result["ok"] is True
    assert result["total"] == 2
    names = {
        item["course_name"] for day in result["days"] for item in day["items"]
    }
    assert names == {"数据结构"}


def test_teacher_weekday_query_only_returns_own_schedule():
    seed.seed()
    _login("teacher", "t1001")

    result = registry.execute("schedule_query", {"weekday": 3})

    assert result["total"] == 1
    names = [
        item["course_name"] for day in result["days"] for item in day["items"]
    ]
    assert names == ["数据结构"]


def test_teacher_can_still_query_another_teacher_explicitly():
    seed.seed()
    _login("teacher", "t1001")

    result = registry.execute("schedule_query", {"teacher": "李娜"})

    assert result["ok"] is True
    assert result["total"] == 2
    names = {
        item["course_name"] for day in result["days"] for item in day["items"]
    }
    assert names == {"操作系统"}


def test_student_query_without_filter_still_sees_whole_school():
    """学生查「周三有什么课」仍是全校口径，不受教师默认过滤影响。"""
    seed.seed()
    _login("student", "2022000001")

    result = registry.execute("schedule_query", {})

    assert result["ok"] is True
    assert result["total"] == 12


# ---------------------------------------------------------------- 空课表不导出


def test_teacher_export_without_courses_is_refused():
    seed.seed()
    _login("teacher", "t001")

    result = registry.execute("schedule_export_excel", {"mine": True})

    assert result["ok"] is False
    assert "空" in result["error"]


def test_teacher_export_with_courses_succeeds():
    seed.seed()
    _login("teacher", "t1001")

    result = registry.execute("schedule_export_excel", {})

    assert result["ok"] is True
    assert result["file_id"]


def test_student_export_without_enrollment_is_refused():
    seed.seed()
    store.upsert_student("2022000001", "张明", "计算机", credit_cap=25.0)
    _login("student", "2022000001")

    result = registry.execute("schedule_export_excel", {})

    assert result["ok"] is False
    assert "空" in result["error"]
