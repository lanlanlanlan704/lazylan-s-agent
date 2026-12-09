# 知识库学院过滤测试：导入时标学院，检索时按角色 + 学院过滤。

import pytest

from app.agent.knowledge import embeddings, files_store, ingest, service


@pytest.fixture(autouse=True)
def fake_embedding(monkeypatch):
    monkeypatch.setattr(
        embeddings, "embed", lambda texts: [[1.0, 0.0, 0.0, 0.0] for _ in texts]
    )
    monkeypatch.setattr(embeddings, "is_available", lambda: True)
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "keyword")


def _write(path, text="计算机学院实验室安全制度。", encoding="utf-8"):
    path.write_text(text, encoding=encoding)
    return path


def test_ingest_saves_department_id(tmp_path):
    path = _write(tmp_path / "a.txt")

    result = ingest.ingest_path(
        path,
        title="计算机学院实验室制度",
        roles=["student", "teacher", "admin"],
        department="计算机科学与技术学院",
    )

    record = files_store.get(result["doc_id"])
    assert record["department_id"] == "c03"


def test_search_filters_by_department(tmp_path):
    path = _write(tmp_path / "a.txt")
    result = ingest.ingest_path(
        path,
        title="计算机学院实验室制度",
        roles=["student", "teacher", "admin"],
        department="计算机科学与技术学院",
    )

    question = "计算机学院实验室制度"
    same = service.search(question, limit=5, role="student", department_id="c03")
    other = service.search(question, limit=5, role="student", department_id="c09")
    admin = service.search(question, limit=5, role="admin", department_id=None)

    assert any(doc["doc_id"] == result["doc_id"] for doc in same)
    assert not any(doc["doc_id"] == result["doc_id"] for doc in other)
    assert any(doc["doc_id"] == result["doc_id"] for doc in admin)


def test_ingest_unknown_department_raises(tmp_path):
    path = _write(tmp_path / "a.txt")

    with pytest.raises(ingest.IngestError, match="不存在学院"):
        ingest.ingest_path(path, department="不存在学院")


def test_admin_still_limited_by_roles(tmp_path):
    path = _write(tmp_path / "a.txt")
    result = ingest.ingest_path(path, title="只对学生开放", roles=["student"])

    docs = service.search("只对学生开放", limit=5, role="admin", department_id=None)

    assert not any(doc["doc_id"] == result["doc_id"] for doc in docs)


def test_public_file_visible_to_all_logged_roles(tmp_path):
    path = _write(tmp_path / "a.txt")
    result = ingest.ingest_path(path, title="全校公开制度")

    for role, department_id in (("student", "c03"), ("student", "c09"), ("admin", None)):
        docs = service.search("全校公开制度", role=role, department_id=department_id)
        assert any(doc["doc_id"] == result["doc_id"] for doc in docs)


def test_reingest_same_content_updates_department(tmp_path):
    path = _write(tmp_path / "a.txt")
    first = ingest.ingest_path(path, title="制度", roles=["student"])

    again = ingest.ingest_path(path, department="计算机科学与技术学院")

    assert again["skipped"] is True
    record = files_store.get(first["doc_id"])
    assert record["department_id"] == "c03"
    assert record["roles"] == ["student"]
