# 文档接口测试：上传 / 列表 / 下载 / 删除 / 修改（SSE）。
# 单独组装一个只含鉴权与文档路由的 app：完整 app.main 目前被其它模块的缺失依赖阻断。

import io
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent.documents import service, store
from app.agent.documents.router import register_error_handlers, router as files_router
from app.auth.router import router as auth_router

app = FastAPI()
app.include_router(auth_router)
app.include_router(files_router)
register_error_handlers(app)  # 业务异常统一翻译成响应壳


@pytest.fixture
def client():
    return TestClient(app)


def _headers(client, username="admin", password="123456") -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def _docx_bytes(text: str = "原始内容") -> bytes:
    from docx import Document

    doc = Document()
    doc.add_paragraph(text)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _upload(client, headers, name="a.docx", content=None) -> dict:
    payload = content if content is not None else _docx_bytes()
    resp = client.post(
        "/api/v1/agent/files",
        headers=headers,
        files={"file": (name, payload, "application/octet-stream")},
    )
    return resp.json()


def _sse_events(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.split("\n\n"):
        name = ""
        data = None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if name:
            events.append((name, data))
    return events


# ------------------------------------------------------------ 上传


def test_upload_docx(client):
    headers = _headers(client)

    body = _upload(client, headers)

    assert body["code"] == 0
    assert body["data"]["ext"] == "docx"
    assert body["data"]["source"] == "upload"
    assert store.get_owned(body["data"]["file_id"], "u-001") is not None


def test_upload_rejects_unknown_ext(client):
    headers = _headers(client)

    body = _upload(client, headers, name="a.exe", content=b"MZ")

    assert body["code"] == 1005


def test_upload_rejects_oversized(client, monkeypatch):
    monkeypatch.setenv("DOC_MAX_UPLOAD_MB", "1")
    headers = _headers(client)

    body = _upload(client, headers, name="a.docx", content=b"x" * (1024 * 1024 + 1))

    assert body["code"] == 1005


def test_upload_rejects_broken_file(client):
    headers = _headers(client)

    body = _upload(client, headers, name="bad.docx", content=b"not a docx")

    assert body["code"] == 1006


def test_upload_requires_login(client):
    resp = client.post("/api/v1/agent/files", files={"file": ("a.docx", _docx_bytes(), "application/octet-stream")})

    assert resp.json()["code"] == 1002


def test_upload_disabled(client, monkeypatch):
    monkeypatch.setenv("DOC_EDIT_ENABLED", "0")
    headers = _headers(client)

    body = _upload(client, headers)

    assert body["code"] == 1005


# ------------------------------------------------------------ 列表与下载


def test_list_only_returns_own_files(client):
    headers = _headers(client)
    _upload(client, headers)

    body = client.get("/api/v1/agent/files", headers=headers).json()

    assert body["code"] == 0
    assert len(body["data"]["items"]) == 1
    assert body["data"]["has_more"] is False


def test_list_keeps_only_latest_files(client, monkeypatch):
    monkeypatch.setenv("DOC_KEEP_FILES", "2")
    headers = _headers(client)
    ids = [_upload(client, headers, name=f"{i}.docx")["data"]["file_id"] for i in range(3)]

    body = client.get("/api/v1/agent/files", headers=headers).json()

    assert body["code"] == 0
    items = body["data"]["items"]
    assert len(items) == 2
    # 最早的那个被清掉，留下的是后两个
    assert ids[0] not in {item["file_id"] for item in items}
    assert body["data"]["has_more"] is False


def test_pruned_file_leaves_no_trace(client, monkeypatch):
    monkeypatch.setenv("DOC_KEEP_FILES", "2")
    headers = _headers(client)
    oldest = _upload(client, headers, name="old.docx")["data"]["file_id"]
    path = Path(store.get_owned(oldest, "u-001")["path"])
    assert path.exists()

    _upload(client, headers, name="mid.docx")
    _upload(client, headers, name="new.docx")
    client.get("/api/v1/agent/files", headers=headers)

    assert store.get_owned(oldest, "u-001") is None
    assert not path.exists()
    assert client.get(f"/api/v1/agent/files/{oldest}/download", headers=headers).json()["code"] == 1004


def test_download_sets_utf8_filename(client):
    headers = _headers(client)
    file_id = _upload(client, headers, name="设备清单.docx")["data"]["file_id"]

    resp = client.get(f"/api/v1/agent/files/{file_id}/download", headers=headers)

    assert resp.status_code == 200
    assert "filename*=UTF-8''" in resp.headers["content-disposition"]


def test_download_missing_file(client):
    headers = _headers(client)

    body = client.get("/api/v1/agent/files/F-20260101-00000000/download", headers=headers).json()

    assert body["code"] == 1004


def test_delete_file(client):
    headers = _headers(client)
    file_id = _upload(client, headers)["data"]["file_id"]

    body = client.delete(f"/api/v1/agent/files/{file_id}", headers=headers).json()

    assert body["code"] == 0
    assert store.get_owned(file_id, "u-001") is None


# ------------------------------------------------------------ 修改


def _fake_turn(tool_name: str, ok: bool = True):
    async def turn(messages, tools=None):
        yield {"event": "tool_call", "data": {"id": "c1", "name": tool_name, "arguments": "{}"}}
        yield {
            "event": "tool_result",
            "data": {"id": "c1", "name": tool_name, "ok": ok, "summary": "完成"},
        }
        yield {"event": "done", "data": {"text": "已按你的要求处理", "steps": 2}}

    return turn


def test_edit_creates_new_version(client, monkeypatch):
    headers = _headers(client)
    file_id = _upload(client, headers)["data"]["file_id"]
    monkeypatch.setattr(service, "run_turn", _fake_turn("docx_replace_paragraph"))

    resp = client.post(
        f"/api/v1/agent/files/{file_id}/edit",
        headers=headers,
        json={"question": "改一下第一段"},
    )
    events = dict(_sse_events(resp.text))
    done = events["done"]

    assert done["file"]["parent_file_id"] == file_id
    assert done["file"]["source"] == "derived"
    assert done["summary"] == "已按你的要求处理"


def test_edit_without_changes_discards_copy(client, monkeypatch):
    headers = _headers(client)
    file_id = _upload(client, headers)["data"]["file_id"]
    monkeypatch.setattr(service, "run_turn", _fake_turn("read_document"))

    resp = client.post(
        f"/api/v1/agent/files/{file_id}/edit",
        headers=headers,
        json={"question": "看看写了什么"},
    )
    done = dict(_sse_events(resp.text))["done"]

    assert done["file"] is None
    items = client.get("/api/v1/agent/files", headers=headers).json()["data"]["items"]
    assert len(items) == 1


def test_edit_missing_file(client, monkeypatch):
    headers = _headers(client)
    monkeypatch.setattr(service, "run_turn", _fake_turn("docx_replace_paragraph"))

    body = client.post(
        "/api/v1/agent/files/F-20260101-00000000/edit",
        headers=headers,
        json={"question": "改一下"},
    ).json()

    assert body["code"] == 1004


def test_edit_requires_question(client):
    headers = _headers(client)
    file_id = _upload(client, headers)["data"]["file_id"]

    body = client.post(
        f"/api/v1/agent/files/{file_id}/edit",
        headers=headers,
        json={"question": "   "},
    ).json()

    assert body["code"] == 1001


def _fake_modifying_turn(source_id: str):
    """假模型：真的调用工具改文件，用于验证 size 是否与磁盘一致。"""
    from app.agent.documents import registry

    async def turn(messages, tools=None):
        result = registry.execute(
            "docx_replace_paragraph",
            {"file_id": source_id, "index": 0, "text": "改后的内容"},
        )
        yield {
            "event": "tool_call",
            "data": {"id": "c1", "name": "docx_replace_paragraph", "arguments": "{}"},
        }
        yield {
            "event": "tool_result",
            "data": {
                "id": "c1",
                "name": "docx_replace_paragraph",
                "ok": result["ok"],
                "summary": result.get("summary", ""),
            },
        }
        yield {"event": "done", "data": {"text": "改好了", "steps": 2}}

    return turn


def test_edit_updates_size_to_match_disk(client, monkeypatch):
    headers = _headers(client)
    source_id = _upload(client, headers)["data"]["file_id"]
    monkeypatch.setattr(service, "run_turn", _fake_modifying_turn(source_id))

    resp = client.post(
        f"/api/v1/agent/files/{source_id}/edit",
        headers=headers,
        json={"question": "改一下第一段"},
    )
    done = dict(_sse_events(resp.text))["done"]

    import os

    path = store.get_owned(done["file"]["file_id"], "u-001")["path"]
    assert done["file"]["size"] == os.path.getsize(path)


def test_upload_without_filename_asks_to_reselect():
    """没有文件名时给一句能看懂的提醒，而不是"只支持这些格式"。

    HTTP 层缺 filename 时 FastAPI 会先报 422，这条走能力层直接验证。
    """
    with pytest.raises(service.DocumentError) as excinfo:
        service.upload({"user_id": "u-001"}, "", _docx_bytes())

    assert "文件名" in str(excinfo.value)


def test_upload_without_extension_asks_for_complete_file(client):
    """文件名没有后缀时，提示确认是不是完整文件。"""
    body = _upload(client, _headers(client), name="报告")

    assert body["code"] == 1005
    assert "扩展名" in body["message"]


def test_upload_creates_session_when_missing(client):
    """上传和聊天一致：没有会话时补建一个，返回的文件带上 session_id。"""
    body = _upload(client, _headers(client), name="a.docx")

    assert body["code"] == 0
    assert body["data"]["session_id"].startswith("S-")


# ------------------------------------------------------------ 游客限制


def _visitor_headers(client) -> dict:
    """注册一个游客并登录，返回请求头。"""
    code = client.post(
        "/api/v1/auth/visitor/code", json={"phone": "13900139000"}
    ).json()["data"]["mock_code"]
    resp = client.post(
        "/api/v1/auth/register",
        json={"phone": "13900139000", "password": "abc12345", "code": code},
    )
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def test_visitor_cannot_list_files(client):
    """游客是校外人员，文档列表一律 1003。"""
    body = client.get("/api/v1/agent/files", headers=_visitor_headers(client)).json()

    assert body["code"] == 1003
    assert "游客" in body["message"]


def test_visitor_cannot_upload(client):
    headers = _visitor_headers(client)

    body = client.post(
        "/api/v1/agent/files",
        headers=headers,
        files={"file": ("a.docx", _docx_bytes(), "application/octet-stream")},
    ).json()

    assert body["code"] == 1003
