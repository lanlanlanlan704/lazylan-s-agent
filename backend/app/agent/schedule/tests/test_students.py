# 学生、选课意愿与 Excel 导入的测试。

import io

import pytest
from openpyxl import Workbook

from app.agent.documents import store as file_store
from app.agent.schedule import service, store

USER = "u-001"


def _xlsx(rows: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _upload(name: str, rows: list[list]) -> str:
    info = file_store.save_bytes(USER, name, "xlsx", _xlsx(rows), source="upload")
    return info["file_id"]


def _courses():
    store.upsert_course("C-001", "数据结构", "张伟", 4.0, "1-16", 2, capacity=2)
    store.upsert_course("C-002", "操作系统", "李娜", 3.5, "1-16", 1, capacity=60)


def test_student_upsert_and_lookup():
    store.upsert_student("2022000001", "张明", "计算机", credit_cap=24.0)

    row = store.get_student("2022000001")

    assert row["name"] == "张明"
    assert row["credit_cap"] == 24.0
    assert "2022000001" in [s["student_id"] for s in store.list_students()]


def test_choice_requires_existing_student_and_course():
    _courses()

    with pytest.raises(ValueError):
        store.upsert_choice("不存在的学号", "C-001", 1)

    store.upsert_student("2022000001", "张明", "计算机")
    with pytest.raises(ValueError):
        store.upsert_choice("2022000001", "C-999", 1)


def test_choice_upsert_updates_priority():
    _courses()
    store.upsert_student("2022000001", "张明", "计算机")

    store.upsert_choice("2022000001", "C-001", 2)
    store.upsert_choice("2022000001", "C-001", 1)

    choices = store.list_choices(student_id="2022000001")
    assert len(choices) == 1
    assert choices[0]["priority"] == 1
    assert choices[0]["course_name"] == "数据结构"


def test_student_profile_totals_credits():
    _courses()
    store.upsert_student("2022000001", "张明", "计算机", credit_cap=6.0)
    store.upsert_choice("2022000001", "C-001", 1)  # 4 学分
    store.upsert_choice("2022000001", "C-002", 2)  # 3.5 学分

    profile = service.student_profile("2022000001")

    assert profile["choice_count"] == 2
    assert profile["credits_total"] == 7.5
    assert profile["credits_left"] == -1.5
    assert profile["over_cap"] is True


def test_course_demand_marks_full_course():
    _courses()
    for index in range(2):
        student_id = f"202200000{index}"
        store.upsert_student(student_id, f"学生{index}", "计算机")
        store.upsert_choice(student_id, "C-001", 1)

    items = {item["course_id"]: item for item in service.course_demand()}

    assert items["C-001"]["wanted"] == 2
    assert items["C-001"]["full"] is True
    assert items["C-002"]["full"] is False


def test_import_students_from_excel():
    file_id = _upload(
        "学生名单.xlsx",
        [
            ["学号", "姓名", "专业", "学分上限"],
            ["2022000001", "张明", "计算机", 24],
            ["2022000002", "李华", "计算机", ""],
            ["", "缺学号", "", 20],
        ],
    )

    result = service.import_students(USER, file_id)

    assert result["imported"] == 2
    assert len(result["skipped"]) == 1
    assert store.get_student("2022000001")["credit_cap"] == 24.0
    assert store.get_student("2022000002")["credit_cap"] == 25.0  # 默认值


def test_import_choices_from_excel():
    _courses()
    store.upsert_student("2022000001", "张明", "计算机")
    file_id = _upload(
        "选课意愿.xlsx",
        [
            ["学号", "课程号", "志愿"],
            ["2022000001", "C-001", 1],
            ["2022000001", "C-002", 2],
            ["2022000001", "C-999", 3],  # 课程不存在 → 跳过
        ],
    )

    result = service.import_choices(USER, file_id)

    assert result["imported"] == 2
    assert len(result["skipped"]) == 1
    assert result["skipped"][0]["row"] == 4


def test_import_rejects_non_excel():
    info = file_store.save_bytes(USER, "名单.txt", "docx", b"x", source="upload")

    with pytest.raises(ValueError):
        service.import_students(USER, info["file_id"])
