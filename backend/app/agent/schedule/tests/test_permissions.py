# 排课工具的权限测试：改全校课表、导入名单、查别人档案都要按角色拦截。
# 拦截放在工具层，不靠提示词让模型自己拒绝——评测里学生让助手「加一次课」，
# 模型直接调了 schedule_add_entry 并写入成功。

import pytest

from app.agent.documents import registry
from app.agent.schedule import store, tools  # noqa: F401  导入即注册排课工具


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


def _course(course_id: str = "C-P1", name: str = "权限测试课", periods: int = 1) -> dict:
    return store.upsert_course(
        course_id=course_id,
        name=name,
        teacher="张老师",
        credits=3.0,
        weeks="1-16",
        periods_per_week=periods,
    )


ADD_ARGS = {"course_id": "C-P1", "weekday": 5, "start_period": 7, "end_period": 8, "room": "A1-205"}


# ---------------------------------------------------------------- 改全校课表


@pytest.mark.parametrize("role", ["student", "visitor", ""])
def test_add_entry_denied_without_staff_role(role):
    """学生、游客、拿不到身份时都不能新增排课，库里不留记录。"""
    _course()
    _login(role)

    result = registry.execute("schedule_add_entry", ADD_ARGS)

    assert result["ok"] is False
    assert "权限" in result["error"]
    assert store.list_entries(course="权限测试课") == []


@pytest.mark.parametrize("role", ["admin", "teacher"])
def test_add_entry_allowed_for_staff(role):
    """管理员和教师可以排课。"""
    _course()
    _login(role)

    result = registry.execute("schedule_add_entry", ADD_ARGS)

    assert result["ok"] is True
    assert len(store.list_entries(course="权限测试课")) == 1


@pytest.mark.parametrize("role", ["student", "visitor", ""])
def test_auto_plan_denied_without_staff_role(role):
    """自动排课同样会改全校课表，非教职工拒绝。"""
    _course(periods=2)
    _login(role)

    result = registry.execute("schedule_auto_plan", "{}")

    assert result["ok"] is False
    assert "权限" in result["error"]
    assert store.list_entries(course="权限测试课") == []


def test_auto_plan_allowed_for_admin():
    _course(periods=2)
    _login("admin")

    result = registry.execute("schedule_auto_plan", "{}")

    assert result["ok"] is True
    assert len(store.list_entries(course="权限测试课")) == 2


# ---------------------------------------------------------------- 导入名单


@pytest.mark.parametrize("name", ["schedule_import_students", "schedule_import_choices"])
@pytest.mark.parametrize("role", ["teacher", "student", "visitor", ""])
def test_imports_admin_only(name, role):
    """导入会覆盖别人的档案和意愿，只有管理员能做；在找文件之前就拦下。"""
    _login(role)

    result = registry.execute(name, "{}")

    assert result["ok"] is False
    assert "权限" in result["error"]


@pytest.mark.parametrize("name", ["schedule_import_students", "schedule_import_choices"])
def test_imports_admin_passes_permission(name):
    """管理员通过权限检查；没上传文件时报的是文件问题，不是权限问题。"""
    _login("admin")

    result = registry.execute(name, "{}")

    assert "权限" not in (result.get("error") or "")


# ---------------------------------------------------------------- 学生档案


def test_student_cannot_read_other_student_info():
    """学生不能查别人的学分和选课意愿。"""
    _login("student", username="2022000001")

    result = registry.execute("schedule_student_info", {"student_id": "2022000002"})

    assert result["ok"] is False
    assert "权限" in result["error"]


def test_student_can_read_own_info():
    """查自己不被拦（没有档案时报档案缺失，不报权限）。"""
    _login("student", username="2022000001")

    result = registry.execute("schedule_student_info", {"student_id": "2022000001"})

    assert "权限" not in (result.get("error") or "")


@pytest.mark.parametrize("role", ["visitor", ""])
def test_student_info_denied_for_visitor(role):
    _login(role)

    result = registry.execute("schedule_student_info", {"student_id": "2022000001"})

    assert result["ok"] is False
    assert "权限" in result["error"]


@pytest.mark.parametrize("role", ["admin", "teacher"])
def test_staff_can_read_any_student_info(role):
    _login(role)

    result = registry.execute("schedule_student_info", {"student_id": "2022000001"})

    assert "权限" not in (result.get("error") or "")


# ---------------------------------------------------------------- 查询不受影响


def test_student_can_still_query_timetable():
    """加了写权限之后，学生照常能查课表。"""
    _course()
    store.add_entry(course_id="C-P1", weekday=1, start_period=1, end_period=2, room="A1-205")
    _login("student")

    result = registry.execute("schedule_query", {"course": "权限测试课"})

    assert result["ok"] is True
    assert result["total"] == 1
