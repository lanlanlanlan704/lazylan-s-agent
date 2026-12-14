# 语音输入接口测试（契约 5.17）：默认 mock 通道，不依赖模型文件。

import io
import wave

import pytest
from fastapi.testclient import TestClient

from app.agent import config
from app.database import dispose_engines, init_db
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def temp_env(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("DOC_WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("ASR_ENABLED", "1")
    monkeypatch.setenv("ASR_PROVIDER", "mock")
    init_db()
    yield
    dispose_engines()


def _login(client, username="admin", password="123456"):
    return client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )


def _headers(client) -> dict:
    body = _login(client).json()
    return {"Authorization": f"Bearer {body['data']['token']}"}


def _post_audio(headers, content=b"fake-audio", filename="voice.webm", content_type="audio/webm"):
    return client.post(
        "/api/v1/agent/voice/transcribe",
        headers=headers,
        files={"file": (filename, content, content_type)},
    )


def _wav_bytes(seconds=0.5, rate=16000) -> bytes:
    """生成一段静音 wav，用来测真实解码路径。"""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds))
    return buffer.getvalue()


def test_transcribe_requires_login():
    body = _post_audio({}).json()
    assert body["code"] == 1002


def test_transcribe_with_mock_provider():
    body = _post_audio(_headers(client)).json()

    assert body["code"] == 0
    data = body["data"]
    assert data["text"]
    assert data["provider"] == "mock"
    assert data["language"] == "zh"


def test_transcribe_rejects_empty_audio():
    body = _post_audio(_headers(client), content=b"").json()
    assert body["code"] == 1001


def test_transcribe_rejects_unsupported_format():
    body = _post_audio(_headers(client), filename="voice.exe").json()
    assert body["code"] == 1005


def test_transcribe_rejects_oversized_audio(monkeypatch):
    monkeypatch.setenv("ASR_MAX_MB", "1")
    body = _post_audio(_headers(client), content=b"x" * (1024 * 1024 + 1)).json()
    assert body["code"] == 1005


def test_transcribe_disabled(monkeypatch):
    monkeypatch.setenv("ASR_ENABLED", "0")
    body = _post_audio(_headers(client)).json()
    assert body["code"] == 1001
    assert "未开启" in body["message"]


def test_transcribe_reports_missing_model(monkeypatch, tmp_path):
    monkeypatch.setenv("ASR_PROVIDER", "funasr")
    monkeypatch.setenv("ASR_MODEL_DIR", str(tmp_path / "no-model"))

    body = _post_audio(_headers(client), content=_wav_bytes(), filename="voice.wav").json()

    assert body["code"] == 4001
    assert "模型" in body["message"]


MODEL_DIR = config.asr_model_dir()
MODEL_FILES = [
    MODEL_DIR / "model.int8.onnx",
    MODEL_DIR / "tokens.txt",
    MODEL_DIR / "test_wavs" / "0.wav",
]


@pytest.mark.skipif(
    not all(path.exists() for path in MODEL_FILES),
    reason="本地没有 Paraformer 模型或测试音频",
)
def test_transcribe_with_local_model(monkeypatch):
    monkeypatch.setenv("ASR_PROVIDER", "funasr")

    audio = (MODEL_DIR / "test_wavs" / "0.wav").read_bytes()
    body = _post_audio(_headers(client), content=audio, filename="0.wav", content_type="audio/wav").json()

    assert body["code"] == 0
    assert body["data"]["text"]
    assert body["data"]["provider"] == "funasr"
    assert body["data"]["duration"] > 0
