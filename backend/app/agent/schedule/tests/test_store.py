# 排课存储层测试：冲突判定与查询过滤。

import pytest

from app.agent.schedule import store


def _course(course_id="C-001", name="数据结构", teacher="张伟", per_week=2):
    store.upsert_course(course_id, name, teacher, 4.0, "1-16", per_week)
    return course_id


def test_add_entry_returns_course_info():
    course_id = _course()

    entry = store.add_entry(course_id, 1, 1, 2, "A1-205")

    assert entry["course_name"] == "数据结构"
    assert entry["teacher"] == "张伟"
    assert entry["weekday"] == 1
    assert store.count_entries() == 1


def test_room_conflict_rejected():
    course_id = _course()
    store.add_entry(course_id, 1, 1, 2, "A1-205")
    other = _course("C-002", "操作系统", "李娜", "计科2202")

    with pytest.raises(store.ScheduleConflict) as exc:
        store.add_entry(other, 1, 2, 3, "A1-205")

    assert "教室" in str(exc.value)
    assert exc.value.conflicts[0]["reasons"] == ["教室"]


def test_teacher_conflict_rejected():
    course_id = _course()
    store.add_entry(course_id, 1, 1, 2, "A1-205")
    # 同一老师，不同课程、不同教室
    other = _course("C-003", "数据库原理", "张伟", "软工2201")

    with pytest.raises(store.ScheduleConflict) as exc:
        store.add_entry(other, 1, 1, 2, "B1-101")

    assert "教师" in str(exc.value)


def test_adjacent_periods_do_not_conflict():
    course_id = _course()
    store.add_entry(course_id, 1, 1, 2, "A1-205")
    other = _course("C-005", "大学英语", "周琳")

    entry = store.add_entry(other, 1, 3, 4, "A1-205")

    assert entry["start_period"] == 3
    assert store.count_entries() == 2


def test_invalid_arguments_rejected():
    course_id = _course()

    with pytest.raises(ValueError):
        store.add_entry(course_id, 8, 1, 2, "A1-205")
    with pytest.raises(ValueError):
        store.add_entry(course_id, 1, 4, 3, "A1-205")
    with pytest.raises(ValueError):
        store.add_entry(course_id, 1, 1, 2, "  ")


def test_list_entries_filters():
    a = _course()
    b = _course("C-002", "操作系统", "李娜")
    store.add_entry(a, 1, 1, 2, "A1-205")
    store.add_entry(b, 3, 1, 2, "B1-101")

    assert [x["course_id"] for x in store.list_entries(teacher="李娜")] == [b]
    assert [x["course_id"] for x in store.list_entries(weekday=3)] == [b]
    assert [x["course_id"] for x in store.list_entries(course="数据")] == [a]
    assert len(store.list_entries()) == 2


def test_entries_sorted_by_day_and_period():
    a = _course()
    store.add_entry(a, 3, 1, 2, "A1-205")
    store.add_entry(a, 1, 5, 6, "A1-205")

    rows = store.list_entries()

    assert [(x["weekday"], x["start_period"]) for x in rows] == [(1, 5), (3, 1)]
