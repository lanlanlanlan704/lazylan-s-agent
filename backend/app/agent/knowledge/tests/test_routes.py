# 知识库管理接口测试：权限、上传、列表、删除与参数校验。

import pytest
from fastapi.testclient import TestClient

from app.agent.knowledge import embeddings, files_store
from app.database import dispose_engines, init_db
from app.main import app

PREFIX = "/api/v1/agent/knowledge/files"


@pytest.fixture(autouse=True)
def temp_env(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("LANCEDB_DIR", str(tmp_path / "lancedb"))
    monkeypatch.setenv("KNOWLEDGE_FILES_DIR", str(tmp_path / "files"))
    monkeypatch.setattr(
        embeddings, "embed", lambda texts: [[1.0, 0.0, 0.0, 0.0] for _ in texts]
    )
    monkeypatch.setattr(embeddings, "is_available", lambda: True)
    init_db()
    yield
    dispose_engines()


@pytest.fixture
def client():
    return TestClient(app)


def _headers(client, username="admin", password="123456") -> dict:
    body = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password, "login_type": "user"},
    ).json()
    return {"Authorization": f"Bearer {body['data']['token']}"}


def _upload(client, headers, name="宿舍规定.txt", content="宿舍门禁刷一卡通。", **data):
    return client.post(
        PREFIX,
        headers=headers,
        files={"file": (name, content.encode("utf-8"), "text/plain")},
        data=data,
    )


def test_upload_requires_login(client):
    response = _upload(client, {})

    assert response.json()["code"] == 1002


def test_upload_requires_admin(client):
    headers = _headers(client, username="222608854005")

    response = _upload(client, headers)

    assert response.json()["code"] == 1003


def test_admin_upload_list_delete(client):
    headers = _headers(client)

    uploaded = _upload(client, headers, title="宿舍规定", roles="student,teacher").json()
    assert uploaded["code"] == 0
    doc_id = uploaded["data"]["doc_id"]
    assert uploaded["data"]["chunks"] >= 1

    listed = client.get(PREFIX, headers=headers).json()
    assert listed["code"] == 0
    assert listed["data"]["total"] == 1
    item = listed["data"]["items"][0]
    assert item["doc_id"] == doc_id
    assert item["title"] == "宿舍规定"
    assert item["roles"] == ["student", "teacher"]
    assert "stored_path" not in item

    deleted = client.delete(f"{PREFIX}/{doc_id}", headers=headers).json()
    assert deleted["code"] == 0
    assert deleted["data"]["chunks"] >= 1

    again = client.delete(f"{PREFIX}/{doc_id}", headers=headers).json()
    assert again["code"] == 1004

    assert client.get(PREFIX, headers=headers).json()["data"]["total"] == 0


def test_upload_with_department_returns_name(client):
    headers = _headers(client)

    uploaded = _upload(client, headers, title="计算机学院制度", department="计算机科学与技术学院").json()
    assert uploaded["code"] == 0

    listed = client.get(PREFIX, headers=headers).json()
    item = listed["data"]["items"][0]
    assert item["department_id"] == "c03"
    assert item["department_name"] == "计算机科学与技术学院"


def test_department_list_requires_login(client):
    assert client.get("/api/v1/auth/departments").json()["code"] == 1002


def test_department_list_returns_20(client):
    headers = _headers(client)

    body = client.get("/api/v1/auth/departments", headers=headers).json()

    assert body["code"] == 0
    assert len(body["data"]["items"]) == 20
    assert body["data"]["items"][0]["name"] == "智能制造与能源工程学院"


def test_upload_rejects_unsupported_type(client):
    headers = _headers(client)

    response = _upload(client, headers, name="旧制度.doc")

    assert response.json()["code"] == 1001


def test_upload_rejects_oversized_file(client, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_MAX_FILE_MB", "1")
    headers = _headers(client)

    response = _upload(client, headers, name="big.txt", content="x" * (1024 * 1024 + 1))

    assert response.json()["code"] == 1001
    assert "超过" in response.json()["message"]


def test_retry_failed_file_route(client):
    headers = _headers(client)
    _upload(client, headers, name="empty.txt", content="   \n")
    record = files_store.list_files()[0]

    # 模拟管理员修好了原文，然后点重试
    files_store.stored_file_path(record).write_text("宿舍门禁刷一卡通。", encoding="utf-8")
    body = client.post(f"{PREFIX}/{record['doc_id']}/retry", headers=headers).json()

    assert body["code"] == 0
    assert body["data"]["retried"] is True
    assert files_store.get(record["doc_id"])["status"] == files_store.STATUS_INDEXED


def test_update_file_visibility_and_audit(client):
    headers = _headers(client)
    _upload(client, headers, name="a.txt", content="宿舍门禁刷一卡通。")
    doc_id = files_store.list_files()[0]["doc_id"]

    body = client.patch(
        f"{PREFIX}/{doc_id}",
        headers=headers,
        json={"title": "新标题", "roles": ["student"], "department": "计算机科学与技术学院"},
    ).json()

    assert body["code"] == 0
    assert body["data"]["title"] == "新标题"
    assert body["data"]["roles"] == ["student"]

    logs = client.get("/api/v1/agent/knowledge/audit", headers=headers).json()
    assert logs["code"] == 0
    assert any(item["action"] == "update" for item in logs["data"]["items"])


def test_batch_upload_files(client):
    headers = _headers(client)

    body = client.post(
        f"{PREFIX}/batch",
        headers=headers,
        files=[
            ("files", ("a.txt", "第一份文件。".encode(), "text/plain")),
            ("files", ("b.txt", "第二份文件。".encode(), "text/plain")),
        ],
    ).json()

    assert body["code"] == 0
    assert len(body["data"]["items"]) == 2
    assert all(item["ok"] for item in body["data"]["items"])
