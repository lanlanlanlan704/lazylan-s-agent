# 知识库测试：每个用例使用独立的 SQLite、LanceDB 与原文目录。

import pytest

from app.database import dispose_engines


@pytest.fixture(autouse=True)
def knowledge_tmp_dirs(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("LANCEDB_DIR", str(tmp_path / "lancedb"))
    monkeypatch.setenv("KNOWLEDGE_FILES_DIR", str(tmp_path / "files"))
    dispose_engines()
    yield
    dispose_engines()
