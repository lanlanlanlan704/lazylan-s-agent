# 图像接口测试：上传、读取、对话接入、历史附件、预处理。
# 视觉模型用 mock provider，不依赖真实网络。

import io
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.agent.chat.router import register_error_handlers as register_chat_errors
from app.agent.chat.router import router as chat_router
from app.agent.vision import providers, service, storage
from app.agent.vision.router import register_error_handlers as register_vision_errors
from app.agent.vision.router import router as vision_router
from app.auth.router import register_error_handlers as register_auth_errors
from app.auth.router import router as auth_router

app = FastAPI()
app.include_router(auth_router)
app.include_router(chat_router)
app.include_router(vision_router)
register_auth_errors(app)
register_chat_errors(app)
register_vision_errors(app)


@pytest.fixture
def client():
    return TestClient(app)


def _headers(client, username="admin", password="123456") -> dict:
    resp = client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def _visitor_headers(client, phone="13800000001") -> dict:
    code = client.post("/api/v1/auth/visitor/code", json={"phone": phone}).json()[
        "data"
    ]["mock_code"]
    resp = client.post(
        "/api/v1/auth/register",
        json={"phone": phone, "password": "123456", "code": code},
    )
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def _image_bytes(fmt="JPEG", size=(320, 200), color=(30, 120, 200)) -> bytes:
    image = Image.new("RGB", size, color)
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return buffer.getvalue()


def _upload(client, headers, name="shot.jpg", content=None) -> dict:
    payload = content if content is not None else _image_bytes()
    resp = client.post(
        "/api/v1/agent/images",
        headers=headers,
        files={"file": (name, payload, "image/jpeg")},
    )
    return resp.json()


def test_image_upload_through_real_app_entrypoint():
    """正式入口也必须接入图片上传和读取，不能只在单独组装的测试应用中可用。"""
    from app.main import app as real_app

    with TestClient(real_app) as real_client:
        headers = _headers(real_client)
        body = _upload(real_client, headers)
        assert body["code"] == 0
        response = real_client.get(
            f"/api/v1/agent/images/{body['data']['file_id']}", headers=headers
        )
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/jpeg"


def test_real_app_translates_image_authentication_error():
    from app.main import app as real_app

    with TestClient(real_app) as real_client:
        assert _upload(real_client, {})["code"] == 1002


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.split("\n\n"):
        event, data = "", None
        for line in block.split("\n"):
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if event:
            events.append((event, data))
    return events


# ---------------------------------------------------------------- 上传


def test_upload_requires_login(client):
    resp = client.post(
        "/api/v1/agent/images", files={"file": ("a.jpg", _image_bytes(), "image/jpeg")}
    )
    assert resp.json()["code"] == 1002


def test_visitor_can_upload(client):
    body = _upload(client, _visitor_headers(client))
    assert body["code"] == 0
    assert body["data"]["width"] == 320
    assert body["data"]["height"] == 200
    assert body["data"]["media_type"] == "image/jpeg"


def test_upload_jpg_png_webp(client):
    headers = _headers(client)
    for fmt, name in (("JPEG", "a.jpg"), ("PNG", "a.png"), ("WEBP", "a.webp")):
        body = _upload(client, headers, name=name, content=_image_bytes(fmt))
        assert body["code"] == 0, body


def test_upload_rejects_svg_and_gif(client):
    headers = _headers(client)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>'
    assert _upload(client, headers, name="a.svg", content=svg)["code"] == 1005

    gif = _image_bytes(fmt="GIF")
    assert _upload(client, headers, name="a.gif", content=gif)["code"] == 1005


def test_upload_rejects_oversize(client, monkeypatch):
    monkeypatch.setenv("VISION_MAX_MB", "1")
    # 纯色图压缩后很小，用随机噪点保证体积超过 1MB
    import os

    noise = Image.frombytes("RGB", (1200, 1200), os.urandom(1200 * 1200 * 3))
    buffer = io.BytesIO()
    noise.save(buffer, format="PNG")
    body = _upload(client, _headers(client), name="big.png", content=buffer.getvalue())
    assert body["code"] == 1005


def test_upload_rejects_empty(client):
    body = _upload(client, _headers(client), content=b"")
    assert body["code"] == 1001


# ---------------------------------------------------------------- 读取


def test_read_own_image(client):
    headers = _headers(client)
    file_id = _upload(client, headers)["data"]["file_id"]
    resp = client.get(f"/api/v1/agent/images/{file_id}", headers=headers)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/jpeg")
    assert resp.headers["cache-control"] == "no-store"


def test_read_other_users_image(client):
    owner = _headers(client)
    file_id = _upload(client, owner)["data"]["file_id"]
    other = _visitor_headers(client)
    body = client.get(f"/api/v1/agent/images/{file_id}", headers=other).json()
    assert body["code"] == 1003


# ---------------------------------------------------------------- 预处理


def test_preprocess_limits_long_edge(monkeypatch):
    monkeypatch.setenv("VISION_MAX_PIXELS", "100")
    data, width, height = storage.preprocess(_image_bytes(size=(800, 400)))
    assert max(width, height) == 100
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "JPEG"


def test_preprocess_flattens_transparency(monkeypatch):
    image = Image.new("RGBA", (40, 40), (255, 0, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    data, _, _ = storage.preprocess(buffer.getvalue())
    with Image.open(io.BytesIO(data)) as result:
        assert result.mode == "RGB"


# ---------------------------------------------------------------- 对话接入


@pytest.fixture
def fake_vision(monkeypatch):
    async def fake_stream(messages):
        yield "图里是一张蓝色的测试图片。"

    monkeypatch.setattr(providers, "stream_chat_completion", fake_stream)


def test_chat_image_only(client, fake_vision):
    """只发图片不写文字也能发送。"""
    headers = _headers(client)
    uploaded = _upload(client, headers)["data"]
    resp = client.post(
        "/api/v1/agent/chat/stream",
        headers=headers,
        json={"question": "", "image_file_ids": [uploaded["file_id"]]},
    )
    events = _parse_sse(resp.text)
    done = next(data for event, data in events if event == "done")
    assert done["attachments"][0]["file_id"] == uploaded["file_id"]

    # 默认提示词只用于请求，不写进用户消息；会话标题用「图片对话」
    history = client.get(
        f"/api/v1/agent/sessions/{done['session_id']}/messages", headers=headers
    ).json()
    assert history["data"]["items"][0]["user_message"] == ""

    sessions = client.get("/api/v1/agent/sessions", headers=headers).json()
    assert sessions["data"]["items"][0]["title"] == "图片对话"


def test_chat_without_text_or_image(client):
    body = client.post(
        "/api/v1/agent/chat/stream", headers=_headers(client), json={"question": ""}
    ).json()
    assert body["code"] == 1001


def test_chat_with_image_returns_attachments(client, fake_vision):
    headers = _headers(client)
    uploaded = _upload(client, headers)["data"]

    resp = client.post(
        "/api/v1/agent/chat/stream",
        headers=headers,
        json={"question": "这张图是什么", "image_file_ids": [uploaded["file_id"]]},
    )
    events = _parse_sse(resp.text)
    kinds = [event for event, _ in events]
    assert "token" in kinds
    done = next(data for event, data in events if event == "done")
    assert done["attachments"][0]["file_id"] == uploaded["file_id"]
    assert done["attachments"][0]["name"] == "shot.jpg"


def test_image_question_does_not_inject_unrelated_knowledge(client, monkeypatch):
    """图片提取应依据图片，不能挂上检索到的无关课表作为引用。"""
    from app.agent.chat import service as chat_service

    knowledge_calls = []
    captured = []

    def unrelated_search(*args, **kwargs):
        knowledge_calls.append(True)
        return [{"doc_id": "unrelated", "title": "无关课表", "content": "UNRELATED_TIMETABLE"}]

    async def image_answer(messages):
        captured.extend(messages)
        yield "图片中的活动地点为 C1-442。"

    monkeypatch.setattr(chat_service.knowledge, "search", unrelated_search)
    monkeypatch.setattr(providers, "stream_chat_completion", image_answer)
    headers = _headers(client)
    uploaded = _upload(client, headers)["data"]
    response = client.post(
        "/api/v1/agent/chat/stream",
        headers=headers,
        json={"question": "提取这张通知的地点", "image_file_ids": [uploaded["file_id"]]},
    )
    done = next(data for kind, data in _parse_sse(response.text) if kind == "done")
    assert done["sources"] == []
    assert knowledge_calls == []
    assert "UNRELATED_TIMETABLE" not in json.dumps(captured)
    assert captured[-1]["content"][1]["type"] == "image_url"


def test_history_includes_attachments(client, fake_vision):
    headers = _headers(client)
    uploaded = _upload(client, headers)["data"]
    resp = client.post(
        "/api/v1/agent/chat/stream",
        headers=headers,
        json={"question": "看看图", "image_file_ids": [uploaded["file_id"]]},
    )
    done = next(data for event, data in _parse_sse(resp.text) if event == "done")

    history = client.get(
        f"/api/v1/agent/sessions/{done['session_id']}/messages", headers=headers
    ).json()
    item = history["data"]["items"][0]
    assert item["attachments"][0]["file_id"] == uploaded["file_id"]


def test_chat_rejects_too_many_images(client):
    headers = _headers(client)
    body = client.post(
        "/api/v1/agent/chat/stream",
        headers=headers,
        json={"question": "看看", "image_file_ids": ["F-1", "F-2", "F-3", "F-4", "F-5"]},
    ).json()
    assert body["code"] == 1001


def test_chat_rejects_foreign_image(client):
    owner = _headers(client)
    file_id = _upload(client, owner)["data"]["file_id"]
    other = _visitor_headers(client)
    body = client.post(
        "/api/v1/agent/chat/stream",
        headers=other,
        json={"question": "看看", "image_file_ids": [file_id]},
    ).json()
    assert body["code"] == 1003


def test_chat_without_vision_config(client, monkeypatch):
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    headers = _headers(client)
    uploaded = _upload(client, headers)["data"]

    body = client.post(
        "/api/v1/agent/chat/stream",
        headers=headers,
        json={"question": "看看", "image_file_ids": [uploaded["file_id"]]},
    ).json()
    assert body["code"] == 4001


def test_prompt_does_not_store_base64(client, fake_vision):
    from app.agent.chat import store

    headers = _headers(client)
    uploaded = _upload(client, headers)["data"]
    resp = client.post(
        "/api/v1/agent/chat/stream",
        headers=headers,
        json={"question": "看看", "image_file_ids": [uploaded["file_id"]]},
    )
    done = next(data for event, data in _parse_sse(resp.text) if event == "done")
    items, _ = store.recent_records(done["session_id"], 10)
    assert "base64" not in (items[-1].get("output") or "")
    # 记录里不落 base64：直接从库里取原始 input 检查
    from app.database import get_session
    from app.agent.chat.models import AgentChatRecord

    with get_session() as db:
        row = db.get(AgentChatRecord, done["id"])
        assert "base64" not in row.input
        assert "image_ref" in row.input
