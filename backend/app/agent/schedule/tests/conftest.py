# 排课测试夹具：每个用例独立数据库与工作区。

import pytest

from app.database import dispose_engines, init_db


@pytest.fixture(autouse=True)
def temp_env(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("DOC_WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("SCHEDULE_ENABLED", "1")
    init_db()
    yield
    dispose_engines()
