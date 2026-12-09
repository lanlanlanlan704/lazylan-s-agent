# 排课工具的回归测试：重点覆盖"参数全留空也能排课"这条口语用法。
# 每个用例使用独立临时数据库（见 conftest.py）。

import pytest

from app.agent.documents import registry
from app.agent.schedule import store, tools  # noqa: F401  导入即注册排课工具


@pytest.fixture(autouse=True)
def as_admin():
    """排课写操作只对教职工开放（见 test_permissions.py），这里以管理员身份测排课逻辑本身。"""
    registry.set_current_role("admin")
    yield
    registry.set_current_role("")


def _course(course_id: str, name: str, periods: int = 2) -> dict:
    return store.upsert_course(
        course_id=course_id,
        name=name,
        teacher="张老师",
        credits=3.0,
        weeks="1-16",
        periods_per_week=periods,
    )


def test_auto_plan_without_arguments_plans_pending_courses():
    """参数全留空时：排所有还没排满的课，教室用默认池。"""
    _course("C-T1", "测试课甲", periods=2)

    result = registry.execute("schedule_auto_plan", "{}")

    assert result["ok"] is True
    assert len(result["planned"]) == 2
    assert result["failed"] == []
    assert len(store.list_entries(course="测试课甲")) == 2


def test_auto_plan_only_fills_remaining_slots():
    """已经排满的课不再重复排，避免越排越多。"""
    _course("C-T1", "测试课乙", periods=1)
    registry.execute("schedule_auto_plan", "{}")
    assert len(store.list_entries(course="测试课乙")) == 1

    again = registry.execute("schedule_auto_plan", "{}")

    assert again["ok"] is True
    assert again["planned"] == []
    assert "都已排满" in again["summary"]
    assert len(store.list_entries(course="测试课乙")) == 1


def test_auto_plan_tops_up_partially_scheduled_course():
    """只差一次就补一次，不会把整门课重排一遍。"""
    _course("C-T1", "测试课丙", periods=2)
    store.add_entry(course_id="C-T1", weekday=1, start_period=1, end_period=2, room="A1-205")

    result = registry.execute("schedule_auto_plan", "{}")

    assert len(result["planned"]) == 1
    assert len(store.list_entries(course="测试课丙")) == 2


def test_auto_plan_reports_unknown_course():
    """点名一门不存在的课时，进 failed 而不是抛异常。"""
    result = registry.execute("schedule_auto_plan", '{"course_ids": ["C-NOPE"]}')

    assert result["ok"] is True
    assert result["planned"] == []
    assert result["failed"][0]["course_id"] == "C-NOPE"
