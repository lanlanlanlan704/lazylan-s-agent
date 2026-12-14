# 图像模块测试夹具：独立数据库与工作区，视觉模型用假配置。

import pytest

from app.database import dispose_engines, init_db


@pytest.fixture(autouse=True)
def temp_env(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("DOC_WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("VISION_ENABLED", "1")
    monkeypatch.setenv("VISION_MAX_IMAGES", "4")
    monkeypatch.setenv("VISION_MAX_MB", "10")
    monkeypatch.setenv("VISION_MAX_PIXELS", "2048")
    # 只要 base_url + api_key 存在就视为已配置，实际调用会被 mock 掉
    monkeypatch.setenv("LLM_BASE_URL", "http://vision.test/v1")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "test-vision")
    monkeypatch.delenv("VISION_BASE_URL", raising=False)
    monkeypatch.delenv("VISION_API_KEY", raising=False)
    monkeypatch.delenv("VISION_MODEL", raising=False)
    init_db()
    yield
    dispose_engines()
