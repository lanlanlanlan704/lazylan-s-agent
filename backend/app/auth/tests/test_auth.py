# 登录鉴权测试（对应接口契约第 6 节，含双 token 的持久化登录场景）。
# 每个用例使用独立的临时 SQLite 文件，避免互相污染。

import io
import time

import pytest
from fastapi.testclient import TestClient

from app.auth import settings, store
from app.auth.models import AccessToken, RefreshToken, TeacherProfile
from app.database import dispose_engines, get_session, init_db
from app.main import app


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    # 每个用例使用独立的临时数据库，避免互相污染
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("AVATAR_DIR", str(tmp_path / "avatars"))
    init_db()
    yield
    dispose_engines()


@pytest.fixture
def client():
    return TestClient(app)


def _login(client, username="admin", password="123456"):
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )


def _headers(client, username="admin", password="123456") -> dict:
    """登录并返回带 Authorization 头的请求头。"""
    body = _login(client, username, password).json()
    return {"Authorization": f"Bearer {body['data']['token']}"}


def test_login_returns_tokens_and_sets_refresh_cookie(client):
    resp = _login(client)
    body = resp.json()
    assert body["code"] == 0
    assert body["data"]["token"]
    assert body["data"]["expires_in"] > 0
    assert body["data"]["user"]["username"] == "admin"

    set_cookie = resp.headers.get("set-cookie", "")
    assert "campus_refresh=" in set_cookie
    assert "HttpOnly" in set_cookie or "httponly" in set_cookie.lower()


def test_login_with_wrong_password_returns_1003(client):
    body = _login(client, password="wrong").json()
    assert body["code"] == 1003
    assert "token" not in (body.get("data") or {})


def test_login_missing_field_returns_1001(client):
    resp = client.post("/api/v1/auth/login", json={"username": "admin"})
    assert resp.status_code == 200
    assert resp.json()["code"] == 1001


def test_me_with_access_token(client):
    token = _login(client).json()["data"]["token"]
    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    body = resp.json()
    assert body["code"] == 0
    assert body["data"]["username"] == "admin"


def test_me_without_token_returns_1002(client):
    body = client.get("/api/v1/auth/me").json()
    assert body["code"] == 1002


def test_me_with_invalid_token_returns_1002(client):
    resp = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer nope"})
    assert resp.json()["code"] == 1002


def test_refresh_issues_new_access_token_and_rotates(client):
    _login(client)
    old_refresh = client.cookies.get("campus_refresh")

    body = client.post("/api/v1/auth/refresh").json()
    assert body["code"] == 0
    assert body["data"]["token"]

    new_refresh = client.cookies.get("campus_refresh")
    assert new_refresh and new_refresh != old_refresh

    # 旧的 refresh token 已失效（轮换后不可重放）
    client.cookies.set("campus_refresh", old_refresh)
    assert client.post("/api/v1/auth/refresh").json()["code"] == 1002


def test_refresh_without_cookie_returns_1002(client):
    assert client.post("/api/v1/auth/refresh").json()["code"] == 1002


def test_logout_revokes_refresh_token(client):
    _login(client)
    refresh = client.cookies.get("campus_refresh")

    body = client.post("/api/v1/auth/logout").json()
    assert body["code"] == 0

    client.cookies.set("campus_refresh", refresh)
    assert client.post("/api/v1/auth/refresh").json()["code"] == 1002


def test_session_survives_restart(client):
    # 换一个全新的客户端模拟“后端重启、浏览器保留 Cookie”
    _login(client)
    refresh = client.cookies.get("campus_refresh")

    new_client = TestClient(app)
    new_client.cookies.set("campus_refresh", refresh)
    assert new_client.post("/api/v1/auth/refresh").json()["code"] == 0


def test_refresh_slides_expiry_window(client):
    # 滑动过期：临近过期时用一次，有效期应从当前时刻重新算满 7 天
    _login(client)
    old_refresh = client.cookies.get("campus_refresh")

    with get_session() as db:
        db.query(RefreshToken).filter(
            RefreshToken.token_hash == store.hash_token(old_refresh)
        ).update({RefreshToken.expires_at: time.time() + 60})
        db.commit()

    assert client.post("/api/v1/auth/refresh").json()["code"] == 0

    new_refresh = client.cookies.get("campus_refresh")
    with get_session() as db:
        row = db.get(RefreshToken, store.hash_token(new_refresh))
        assert row is not None
        expires_at = row.expires_at

    # 新的有效期应当接近 now + 7 天，而不是继承原来的 1 分钟
    assert expires_at > time.time() + settings.REFRESH_TOKEN_EXPIRE_SECONDS - 60


def test_expired_access_token_returns_1002(client):
    token = _login(client).json()["data"]["token"]
    # 直接把有效期改到过去，模拟过期
    with get_session() as db:
        db.query(AccessToken).filter(
            AccessToken.token_hash == store.hash_token(token)
        ).update({AccessToken.expires_at: time.time() - 1})
        db.commit()

    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.json()["code"] == 1002


# ---------------------------------------------------------------- 账号存表


def test_users_are_seeded_and_hashed():
    """初始账号写进 user 表，密码只存哈希。"""
    from app.auth import store as auth_store

    row = auth_store.get_user_by_username("admin")

    assert row["username"] == "admin"
    assert row["password_hash"] != "123456"
    assert auth_store.verify_password("123456", row["password_hash"])
    assert not auth_store.verify_password("wrong", row["password_hash"])


def test_new_user_can_login():
    """新建的账号能直接登录，不用改代码。"""
    from app.auth import service as auth_service
    from app.auth import store as auth_store

    auth_store.create_user("222608854006", "abc12345", role="student")

    user = auth_service.authenticate("222608854006", "abc12345")
    assert user is not None
    assert user["role"] == "student"


def test_student_id_can_login():
    from app.auth import service as auth_service

    user = auth_service.authenticate("222608854005", "123456")
    assert user is not None
    assert user["user_id"] == "u-003"


def test_demo_teacher_seeded_once():
    """空表时写入演示教师 t001；重复调用不会多写。"""
    store.ensure_demo_teacher()
    store.ensure_demo_teacher()

    with get_session() as db:
        rows = db.query(TeacherProfile).all()

    assert [row.teacher_id for row in rows] == ["t001"]
    assert rows[0].name
    assert rows[0].department


# ---------------------------------------------------------------- 教师档案与账号关联


def test_sync_teachers_creates_account_for_profile(client):
    """有教师档案、没有账号：自动建号，工号当用户名，默认密码可登录。"""
    store.ensure_demo_teacher()

    result = store.sync_teachers("123456")

    assert result["users_created"] == 1
    body = _login(client, "t001", "123456").json()
    assert body["code"] == 0
    assert body["data"]["user"]["role"] == "teacher"


def test_sync_teachers_creates_profile_for_account():
    """有教师账号、没有档案：按工号补一条档案。"""
    store.create_user("t002", "abc12345", role="teacher")

    result = store.sync_teachers("123456")

    assert result["profiles_created"] == 1
    profile = store.get_teacher_profile("t002")
    assert profile is not None
    assert profile["name"] == "t002"


def test_sync_teachers_is_idempotent():
    store.ensure_demo_teacher()
    store.create_user("t002", "abc12345", role="teacher")

    store.sync_teachers("123456")
    second = store.sync_teachers("123456")

    assert second == {"profiles_created": 0, "users_created": 0}


# ---------------------------------------------------------------- /me 带档案


def test_me_includes_student_profile_name(client):
    body = client.get(
        "/api/v1/auth/me", headers=_headers(client, username="222608854005")
    ).json()

    assert body["code"] == 0
    assert body["data"]["profile"]["name"] == "牛旭东"


def test_me_includes_teacher_profile_name(client):
    store.ensure_demo_teacher()
    store.sync_teachers("123456")

    body = client.get(
        "/api/v1/auth/me", headers=_headers(client, username="t001")
    ).json()

    assert body["code"] == 0
    assert body["data"]["profile"]["name"] == "王老师"
    assert body["data"]["profile"]["title"] == "副教授"


def test_me_profile_is_null_without_archive(client):
    body = client.get("/api/v1/auth/me", headers=_headers(client)).json()

    assert body["code"] == 0
    assert body["data"]["profile"] is None


# ---------------------------------------------------------------- 注册


def _get_code(client, phone: str) -> str:
    """走发码接口拿验证码；模拟通道会把码放在 mock_code 里。"""
    body = client.post("/api/v1/auth/visitor/code", json={"phone": phone}).json()
    assert body["code"] == 0
    return body["data"]["mock_code"]


def test_visitor_register_and_login(client):
    """游客用手机号 + 验证码注册，注册完立即能登录；角色是 visitor，id 带 v- 前缀。"""
    code = _get_code(client, "13800138000")
    body = client.post(
        "/api/v1/auth/register",
        json={"phone": "13800138000", "password": "abc12345", "code": code},
    ).json()

    assert body["code"] == 0
    assert body["data"]["token"]
    assert body["data"]["user"]["role"] == "visitor"
    assert body["data"]["user"]["user_id"].startswith("v-")
    # 验证码用完即焚
    assert store.get_visitor_code("13800138000") is None

    login = client.post(
        "/api/v1/auth/login",
        json={"username": "13800138000", "password": "abc12345", "login_type": "visitor"},
    ).json()
    assert login["code"] == 0
    assert login["data"]["user"]["role"] == "visitor"


def test_visitor_account_not_visible_to_normal_login(client):
    """游客账号不在 users 表里，不勾选游客登录时查不到。"""
    code = _get_code(client, "13800138001")
    client.post(
        "/api/v1/auth/register",
        json={"phone": "13800138001", "password": "abc12345", "code": code},
    )

    body = client.post(
        "/api/v1/auth/login",
        json={"username": "13800138001", "password": "abc12345"},
    ).json()

    assert body["code"] == 1003


def test_register_rejects_duplicate_phone(client):
    code = _get_code(client, "13800138002")
    payload = {"phone": "13800138002", "password": "abc12345", "code": code}
    assert client.post("/api/v1/auth/register", json=payload).json()["code"] == 0

    body = client.post("/api/v1/auth/register", json=payload).json()

    assert body["code"] == 1001
    assert "已注册" in body["message"]


def test_register_rejects_bad_fields(client):
    """手机号格式不对、密码太短都按参数错误处理。"""
    assert client.post(
        "/api/v1/auth/register", json={"phone": "12345", "password": "abc12345", "code": "123456"}
    ).json()["code"] == 1001
    assert client.post(
        "/api/v1/auth/register", json={"phone": "13800138003", "password": "123", "code": "123456"}
    ).json()["code"] == 1001


def test_visitor_code_has_cooldown(client):
    """同一手机号 60 秒内不能重复获取验证码。"""
    _get_code(client, "13800138008")

    body = client.post("/api/v1/auth/visitor/code", json={"phone": "13800138008"}).json()

    assert body["code"] == 1001
    assert "频繁" in body["message"]


def test_sending_code_cleans_expired_codes(client):
    """发码时顺手清掉其它手机号的过期记录，表不会越积越多。"""
    store.save_visitor_code("13800138012", "123456", sent_at=0, expires_at=1)
    store.save_visitor_code("13800138013", "654321", sent_at=0, expires_at=1)

    _get_code(client, "13800138014")

    assert store.get_visitor_code("13800138012") is None
    assert store.get_visitor_code("13800138013") is None
    assert store.get_visitor_code("13800138014") is not None


def test_increase_code_attempts_accumulates(client):
    """输错次数按 SQL 原子自增累加。"""
    store.save_visitor_code(
        "13800138015", "123456", sent_at=time.time(), expires_at=time.time() + 300
    )

    for _ in range(3):
        store.increase_code_attempts("13800138015")

    assert store.get_visitor_code("13800138015")["attempts"] == 3


def test_register_rejects_wrong_code(client):
    code = _get_code(client, "13800138009")
    wrong = "000000" if code != "000000" else "111111"

    body = client.post(
        "/api/v1/auth/register",
        json={"phone": "13800138009", "password": "abc12345", "code": wrong},
    ).json()

    assert body["code"] == 1001
    assert "验证码" in body["message"]


def test_register_rejects_expired_code(client):
    code = _get_code(client, "13800138010")
    # 直接把有效期改到过去，模拟超过 5 分钟
    store.save_visitor_code("13800138010", code, sent_at=0, expires_at=1)

    body = client.post(
        "/api/v1/auth/register",
        json={"phone": "13800138010", "password": "abc12345", "code": code},
    ).json()

    assert body["code"] == 1001
    assert "过期" in body["message"]


def test_register_requires_code(client):
    """没先拿验证码就注册，直接拒绝。"""
    body = client.post(
        "/api/v1/auth/register",
        json={"phone": "13800138011", "password": "abc12345"},
    ).json()

    assert body["code"] == 1001
    assert "验证码" in body["message"]


# ---------------------------------------------------------------- 默认头像


def test_avatar_returns_png(client):
    resp = client.get("/api/v1/auth/avatar/teacher")

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_avatar_rejects_unknown_role(client):
    """管理员没有专属头像，其它非法角色同理。"""
    body = client.get("/api/v1/auth/avatar/admin").json()

    assert body["code"] == 1004


# ---------------------------------------------------------------- 个人信息


def _png_bytes() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (30, 80, 200)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_change_password(client):
    """改完密码后只能用新密码登录。"""
    body = client.post(
        "/api/v1/auth/password",
        headers=_headers(client),
        json={"old_password": "123456", "new_password": "abc12345"},
    ).json()

    assert body["code"] == 0
    assert _login(client, "admin", "abc12345").json()["code"] == 0
    assert _login(client, "admin", "123456").json()["code"] == 1003


def test_change_password_rejects_wrong_old(client):
    body = client.post(
        "/api/v1/auth/password",
        headers=_headers(client),
        json={"old_password": "wrong", "new_password": "abc12345"},
    ).json()

    assert body["code"] == 1001
    assert "原密码" in body["message"]


def test_change_password_rejects_bad_new(client):
    headers = _headers(client)

    short = client.post(
        "/api/v1/auth/password",
        headers=headers,
        json={"old_password": "123456", "new_password": "123"},
    ).json()
    same = client.post(
        "/api/v1/auth/password",
        headers=headers,
        json={"old_password": "123456", "new_password": "123456"},
    ).json()

    assert short["code"] == 1001
    assert same["code"] == 1001


def test_visitor_can_change_password(client):
    """游客改密码走 visitors 表。"""
    code = _get_code(client, "13800138020")
    token = client.post(
        "/api/v1/auth/register",
        json={"phone": "13800138020", "password": "abc12345", "code": code},
    ).json()["data"]["token"]

    body = client.post(
        "/api/v1/auth/password",
        headers={"Authorization": f"Bearer {token}"},
        json={"old_password": "abc12345", "new_password": "xyz12345"},
    ).json()
    assert body["code"] == 0

    login = client.post(
        "/api/v1/auth/login",
        json={"username": "13800138020", "password": "xyz12345", "login_type": "visitor"},
    ).json()
    assert login["code"] == 0


def test_upload_avatar(client):
    headers = _headers(client)

    body = client.post(
        "/api/v1/auth/avatar",
        headers=headers,
        files={"file": ("me.png", _png_bytes(), "image/png")},
    ).json()
    assert body["code"] == 0

    resp = client.get("/api/v1/auth/avatar/me", headers=headers)
    assert resp.status_code == 200
    assert resp.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_upload_avatar_rejects_bad_file(client):
    headers = _headers(client)

    wrong_type = client.post(
        "/api/v1/auth/avatar",
        headers=headers,
        files={"file": ("a.txt", b"hello", "text/plain")},
    ).json()
    broken = client.post(
        "/api/v1/auth/avatar",
        headers=headers,
        files={"file": ("a.png", b"not a png", "image/png")},
    ).json()

    assert wrong_type["code"] == 1005
    assert broken["code"] == 1005


def test_avatar_me_falls_back_to_role_default(client):
    """没上传过时用角色默认图；管理员没有默认图，返回 1004。"""
    student = client.get(
        "/api/v1/auth/avatar/me", headers=_headers(client, username="222608854005")
    )
    admin = client.get("/api/v1/auth/avatar/me", headers=_headers(client))

    assert student.status_code == 200
    assert student.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert admin.json()["code"] == 1004
