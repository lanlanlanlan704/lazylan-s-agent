# 排课能力层测试：周视图、自动排课、Excel 导出。

import io

from openpyxl import load_workbook

from app.agent.documents import registry
from app.agent.schedule import seed, service, store


def _prepare():
    store.upsert_course("C-001", "数据结构", "张伟",  4.0, "1-16", 2)
    store.upsert_course("C-002", "操作系统", "李娜",  3.5, "1-16", 1)
    store.add_entry("C-001", 1, 1, 2, "A1-205")


def test_query_timetable_groups_by_weekday():
    _prepare()

    result = service.query_timetable()

    assert result["total"] == 1
    assert result["days"][0]["weekday"] == 1
    assert result["days"][0]["weekday_name"] == "周一"
    assert result["days"][0]["items"][0]["course_name"] == "数据结构"


def test_auto_plan_places_courses_without_conflict():
    _prepare()
    # 换另一门课，只考察"教室被占就换一间"
    store.upsert_course("C-002", "操作系统", "李娜",  3.5, "1-16", 1)

    result = service.plan_courses(["C-002"], ["A1-205", "B1-101"], weekdays=[1])

    assert result["failed"] == []
    assert len(result["planned"]) == 1
    assert result["planned"][0]["room"] == "B1-101"  # A1-205 被占，换到另一间
    assert result["planned"][0]["start_period"] == 1


def test_auto_plan_reports_failure_when_day_is_full():
    store.upsert_course("C-001", "数据结构", "张伟", 4.0, "1-16", 2)
    store.upsert_course("C-002", "操作系统", "张伟", 3.5, "1-16", 1)
    # 张伟周一一整天 12 节都被占满，C-002 也是张伟的课，没有可用时段
    store.add_entry("C-001", 1, 1, store.MAX_PERIOD, "A1-205")

    result = service.plan_courses(["C-002"], ["B1-101"], weekdays=[1])

    assert result["failed"]
    assert result["failed"][0]["course_id"] == "C-002"


def test_build_workbook_contains_course_cells():
    _prepare()

    content = service.build_workbook()
    wb = load_workbook(io.BytesIO(content))
    ws = wb.active

    assert "课程表" in ws.cell(row=1, column=1).value
    assert ws.cell(row=2, column=1).value == "节次"
    assert ws.cell(row=2, column=2).value == "周一"
    # 周一第 1 节（数据从第 3 行开始）
    assert "数据结构" in (ws.cell(row=3, column=2).value or "")
    assert "A1-205" in (ws.cell(row=3, column=2).value or "")


def test_export_excel_registers_file():
    _prepare()
    registry.set_current_user("u-001")

    info = service.export_excel("u-001", teacher="张伟")

    assert info["original_name"].endswith(".xlsx")
    row = store.__dict__  # 触发模块已导入
    assert row is not None
    from app.agent.documents import store as file_store

    assert file_store.get_owned(info["file_id"], "u-001") is not None


def test_build_my_workbook_only_contains_enrolled_courses():
    """「我的课表」导出必须和页面一致：只导出学生已选的课，不导全班课表。"""
    store.upsert_course("C-001", "数据结构", "张伟",  4.0, "1-16", 1)
    store.upsert_course("C-002", "操作系统", "李娜",  3.0, "1-16", 1)
    store.add_entry("C-001", 1, 1, 2, "A1-205")
    store.add_entry("C-002", 2, 3, 4, "B1-101")
    store.upsert_student("S-001", "张三", "计算机")
    store.add_enrollment("S-001", "C-002")

    content = service.build_my_workbook("S-001", "student")
    wb = load_workbook(io.BytesIO(content))
    ws = wb.active
    text = "\n".join(str(cell.value or "") for row in ws.iter_rows() for cell in row)

    assert "我的课表" in ws.cell(row=1, column=1).value
    assert "操作系统" in text
    assert "数据结构" not in text


def test_export_excel_mine_uses_username_in_filename():
    store.upsert_course("C-001", "数据结构", "张伟",  4.0, "1-16", 1)
    store.add_entry("C-001", 1, 1, 2, "A1-205")
    store.upsert_student("S-001", "张三", "计算机")
    store.add_enrollment("S-001", "C-001")
    registry.set_current_user("u-001")

    info = service.export_excel("u-001", mine=True, username="S-001", role="student")

    assert info["original_name"] == "课程表-S-001.xlsx"
    from app.agent.documents import store as file_store

    assert file_store.get_owned(info["file_id"], "u-001") is not None


def test_seed_is_idempotent():
    first = seed.seed()
    second = seed.seed()

    assert first["courses_total"] > 0
    assert first["entries_total"] > 0
    assert second["courses_created"] == 0
    assert second["entries_created"] == 0
