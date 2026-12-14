# 学院字典测试：种子、名称解析、旧称别名与档案回填。

import pytest

from app.auth import departments
from app.auth.models import StudentProfile
from app.database import database_url, dispose_engines, get_session, init_db


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    init_db()
    yield
    dispose_engines()


def test_seed_has_20_departments():
    items = departments.list_departments()

    assert len(items) == 20
    assert [item["name"] for item in items] == departments.DEFAULT_DEPARTMENTS
    assert items[0] == {"department_id": "c01", "name": "智能制造与能源工程学院"}


def test_seed_is_idempotent():
    departments.ensure_departments()
    departments.ensure_departments()

    assert len(departments.list_departments()) == 20


def test_resolve_official_name_and_alias():
    assert departments.resolve("计算机科学与技术学院") == "c03"
    assert departments.resolve("人工智能学院") == "c04"  # 旧称
    assert departments.resolve("外国语学院") == "c11"    # 旧称
    assert departments.resolve("c05") == "c05"


def test_resolve_unknown_raises():
    with pytest.raises(departments.DepartmentError, match="不存在学院"):
        departments.resolve("不存在学院")


def test_name_for():
    assert departments.name_for("c03") == "计算机科学与技术学院"
    assert departments.name_for("") == ""
    assert departments.name_for("c99") == ""


def test_profile_backfill_uses_alias():
    with get_session() as session:
        session.add(
            StudentProfile(
                student_id="x001",
                name="测试学生",
                grade="2026级",
                department="外国语学院",
                department_id="",
                created_at=0,
            )
        )
        session.commit()

    # 清掉本库的迁移缓存，重新跑一次回填
    departments._schema_checked.discard(database_url())
    departments.ensure_profile_columns()

    with get_session() as session:
        row = session.get(StudentProfile, "x001")
        assert row.department_id == "c11"


def test_department_id_for_user():
    with get_session() as session:
        session.add(
            StudentProfile(
                student_id="x002",
                name="测试学生",
                grade="2026级",
                department="计算机科学与技术学院",
                department_id="c03",
                created_at=0,
            )
        )
        session.commit()

    student = {"role": "student", "username": "x002"}
    assert departments.department_id_for_user(student) == "c03"
    assert departments.department_id_for_user({"role": "admin", "username": "admin"}) is None
    assert departments.department_id_for_user({"role": "visitor", "username": "13800000000"}) is None
