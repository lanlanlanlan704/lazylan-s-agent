# 文档模块测试的公共夹具：每个用例独立数据库与独立工作区目录。

import pytest

from app.agent.documents import registry
from app.database import dispose_engines, init_db


@pytest.fixture(autouse=True)
def temp_env(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("DOC_WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("DOC_EDIT_ENABLED", "1")
    registry.set_file_alias({})
    init_db()
    yield
    registry.set_file_alias({})
    dispose_engines()
