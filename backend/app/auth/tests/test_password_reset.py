# 游客忘记密码：手机号 + 短信验证码重置密码（对应接口契约 6.11）。
# 每个用例使用独立的临时 SQLite 文件，避免互相污染。

import pytest
from fastapi.testclient import TestClient

from app.auth import store
from app.auth.models import Visitor
from app.database import dispose_engines, get_session, init_db
from app.main import app

PHONE = "13800138100"
PASSWORD = "abc12345"
NEW_PASSWORD = "new123456"


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("AVATAR_DIR", str(tmp_path / "avatars"))
    init_db()
    yield
    dispose_engines()


@pytest.fixture
def client():
    return TestClient(app)


def _code(client, phone=PHONE) -> str:
    """走发码接口拿验证码；模拟通道会把码放在 mock_code 里。"""
    body = client.post("/api/v1/auth/visitor/code", json={"phone": phone}).json()
    assert body["code"] == 0, body
    return body["data"]["mock_code"]


def _register(client, phone=PHONE, password=PASSWORD) -> dict:
    """注册一个游客账号，返回注册响应里的 data（含 token）。"""
    body = client.post(
        "/api/v1/auth/register",
        json={"phone": phone, "password": password, "code": _code(client, phone)},
    ).json()
    assert body["code"] == 0, body
    return body["data"]


def _reset(client, phone=PHONE, code=None, password=NEW_PASSWORD) -> dict:
    """调用重置接口；code 不传时自动现取一条验证码。"""
    return client.post(
        "/api/v1/auth/password/reset",
        json={
            "phone": phone,
            "code": _code(client, phone) if code is None else code,
            "new_password": password,
        },
    ).json()


def _login(client, password, phone=PHONE) -> dict:
    return client.post(
        "/api/v1/auth/login",
        json={"username": phone, "password": password, "login_type": "visitor"},
    ).json()


def test_reset_password_with_code(client):
    """验证码正确：密码被改写，验证码用完即焚，新密码能登录、旧密码不行。"""
    _register(client)
    code = _code(client)

    body = _reset(client, code=code, password=NEW_PASSWORD)

    assert body["code"] == 0
    assert store.get_visitor_code(PHONE) is None
    assert _login(client, NEW_PASSWORD)["code"] == 0
    assert _login(client, PASSWORD)["code"] == 1003


def test_reset_password_requires_code(client):
    """没先获取验证码就重置，直接拒绝，密码保持不变。"""
    _register(client)

    body = client.post(
        "/api/v1/auth/password/reset",
        json={"phone": PHONE, "code": "", "new_password": NEW_PASSWORD},
    ).json()

    assert body["code"] == 1001
    assert "验证码" in body["message"]
    assert _login(client, PASSWORD)["code"] == 0


def test_reset_password_rejects_wrong_code(client):
    """验证码不对：拒绝且密码不变；错误次数会累加。"""
    _register(client)
    code = _code(client)
    wrong = "000000" if code != "000000" else "111111"

    body = _reset(client, code=wrong, password=NEW_PASSWORD)

    assert body["code"] == 1001
    assert "验证码" in body["message"]
    assert _login(client, PASSWORD)["code"] == 0


def test_reset_password_rejects_expired_code(client):
    """验证码超过 5 分钟：提示过期。"""
    _register(client)
    code = _code(client)
    store.save_visitor_code(PHONE, code, sent_at=0, expires_at=1)

    body = _reset(client, code=code, password=NEW_PASSWORD)

    assert body["code"] == 1001
    assert "过期" in body["message"]


def test_reset_password_rejects_unregistered_phone(client):
    """手机号没注册过：验证码正确也拒绝，避免给不存在的账号建密码。"""
    code = _code(client, "13800138199")

    body = _reset(client, phone="13800138199", code=code, password=NEW_PASSWORD)

    assert body["code"] == 1001
    assert "未注册" in body["message"]


def test_reset_password_rejects_bad_phone_and_password(client):
    """手机号格式或新密码不合规按参数错误处理，验证码不被消耗。"""
    _register(client)
    code = _code(client)

    bad_phone = client.post(
        "/api/v1/auth/password/reset",
        json={"phone": "12345", "code": code, "new_password": NEW_PASSWORD},
    ).json()
    short = _reset(client, code=code, password="123")

    # 前两次失败都不算验证码错误，所以同一个码仍可用于正常重置
    assert bad_phone["code"] == 1001
    assert short["code"] == 1001
    assert _reset(client, code=code, password=NEW_PASSWORD)["code"] == 0


def test_reset_password_rejects_same_as_old(client):
    """新密码不能和原密码相同。"""
    _register(client)

    body = _reset(client, password=PASSWORD)

    assert body["code"] == 1001
    assert "相同" in body["message"]


def test_reset_password_rejects_disabled_account(client):
    """被禁用的游客不能靠重置密码绕过封禁。"""
    _register(client)
    with get_session() as db:
        row = db.query(Visitor).filter(Visitor.phone == PHONE).first()
        row.status = "disabled"
        db.commit()

    body = _reset(client, password=NEW_PASSWORD)

    assert body["code"] == 1001
    assert "禁用" in body["message"]


def test_reset_password_revokes_old_sessions(client):
    """重置密码后，该账号之前签发的 access / refresh token 全部作废。"""
    data = _register(client)
    old_token = data["token"]
    old_refresh = client.cookies.get("campus_refresh")
    assert old_token and old_refresh

    assert _reset(client, password=NEW_PASSWORD)["code"] == 0

    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_token}"})
    assert me.json()["code"] == 1002

    # 浏览器里遗留的旧 refresh Cookie 也换不到新 token
    client.cookies.set("campus_refresh", old_refresh)
    assert client.post("/api/v1/auth/refresh").json()["code"] == 1002
