# 录取分数查询测试：接口只读本地数据，不需要数据库。
# 接口只对游客开放，这里用依赖覆盖模拟登录身份。

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent.admission import service
from app.agent.config import school_name
from app.agent.admission.router import current_user, router

app = FastAPI()
app.include_router(router)

client = TestClient(app)


def _login_as(role: str | None):
    """把当前用户换成指定角色；None 表示未登录。"""
    if role is None:
        app.dependency_overrides[current_user] = lambda: None
    else:
        app.dependency_overrides[current_user] = lambda: {
            "user_id": "v-001",
            "username": "13900139000",
            "role": role,
        }


@pytest.fixture(autouse=True)
def as_visitor():
    _login_as("visitor")
    yield
    app.dependency_overrides.clear()


def test_query_by_province():
    body = client.get("/api/v1/agent/admission", params={"province": "浙江"}).json()

    assert body["code"] == 0
    data = body["data"]
    assert data["school"] == school_name()
    assert data["disclaimer"]
    assert data["items"]
    assert all(item["province"] == "浙江" for item in data["items"])


def test_query_all_provinces():
    body = client.get("/api/v1/agent/admission").json()

    assert body["code"] == 0
    data = body["data"]
    assert len(data["available_provinces"]) > 10
    assert len(data["items"]) == len(service.query()["items"])


def test_query_by_year():
    body = client.get(
        "/api/v1/agent/admission", params={"province": "浙江", "year": 2020}
    ).json()

    assert [item["year"] for item in body["data"]["items"]] == [2020]


def test_unknown_province():
    body = client.get("/api/v1/agent/admission", params={"province": "火星"}).json()

    assert body["code"] == 1004
    assert "火星" in body["message"]


def test_missing_years_reported():
    """浙江有 2020-2024 全量；其它省份缺的年份要如实返回。"""
    zhejiang = service.query("浙江")
    henan = service.query("河南")

    assert zhejiang["missing_years"] == []
    assert 2020 in henan["missing_years"]


def test_is_admission_question():
    assert service.is_admission_question("本校录取分数线是多少")
    assert service.is_admission_question("查一下招生分数")
    # 用户被追问地区后只回一个省名，也要认
    assert service.is_admission_question("浙江")
    assert not service.is_admission_question("今天天气怎么样")
    assert not service.is_admission_question("")


def test_is_admission_question_accepts_region_forms():
    """「浙江省」「我是浙江的」都要认；顺带问别的事不能误判。"""
    assert service.is_admission_question("浙江省")
    assert service.is_admission_question("我是浙江的")
    assert service.is_admission_question("广西壮族自治区")
    assert not service.is_admission_question("浙江有什么好玩的")


def test_query_accepts_province_with_suffix():
    body = service.query("浙江省")

    assert body["province"] == "浙江"
    assert body["items"]


def test_normalize_province():
    assert service.normalize_province("浙江省") == "浙江"
    assert service.normalize_province("内蒙古自治区") == "内蒙古"
    assert service.normalize_province("广西壮族自治区") == "广西"
    assert service.normalize_province("浙江") == "浙江"


# ---------------- 分专业 ----------------


def test_query_major_detail():
    body = service.query("浙江", 2024, "计算机科学与技术")

    assert body["major"] == "计算机科学与技术"
    assert body["items"]
    assert all("计算机" in item["major"] for item in body["items"])


def test_query_without_major_returns_school_level():
    """不问专业时只给院校最低分，避免一次返回几十条。"""
    body = service.query("浙江", 2024)

    assert body["items"]
    assert all(not item.get("major") for item in body["items"])
    assert "计算机科学与技术" in body["majors"]


def test_unknown_major():
    with pytest.raises(ValueError):
        service.query("浙江", 2024, "火星学")


def test_api_major_param():
    body = client.get(
        "/api/v1/agent/admission",
        params={"province": "浙江", "year": 2024, "major": "计算机科学与技术"},
    ).json()

    assert body["code"] == 0
    assert body["data"]["items"]


def test_api_unknown_major():
    body = client.get(
        "/api/v1/agent/admission", params={"province": "浙江", "major": "火星学"}
    ).json()

    assert body["code"] == 1004


# ---------------- 2026 浙江（分专业明细在知识库 doc-003） ----------------


def test_zhejiang_2026_school_level():
    body = service.query("浙江", 2026)

    assert body["items"][0]["min_score"] == 575
    assert body["items"][0]["max_score"] == 598


# ---------------- 权限：只对游客开放 ----------------


def test_admission_requires_login():
    _login_as(None)

    body = client.get("/api/v1/agent/admission").json()

    assert body["code"] == 1002


@pytest.mark.parametrize("role", ["admin", "teacher", "student"])
def test_admission_is_visitor_only(role):
    _login_as(role)

    body = client.get("/api/v1/agent/admission").json()

    assert body["code"] == 1003
    assert "游客" in body["message"]
