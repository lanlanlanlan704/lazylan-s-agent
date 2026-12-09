# 文件入库测试：判重、状态、落盘、删除、角色过滤与重建。

import pytest

from app.agent.knowledge import embeddings, files_store, ingest, seed, service, store


@pytest.fixture(autouse=True)
def fake_embedding(monkeypatch):
    # 固定 4 维向量，避免测试依赖本地模型
    monkeypatch.setattr(
        embeddings, "embed", lambda texts: [[1.0, 0.0, 0.0, 0.0] for _ in texts]
    )
    monkeypatch.setattr(embeddings, "is_available", lambda: True)


def _write(path, text="宿舍门禁刷学生一卡通。", encoding="utf-8"):
    path.write_text(text, encoding=encoding)
    return path


def test_ingest_indexes_file(tmp_path):
    path = _write(tmp_path / "a.txt")

    result = ingest.ingest_path(path)

    assert result["ok"] is True
    assert result["skipped"] is False
    assert result["chunks"] >= 1
    record = files_store.get(result["doc_id"])
    assert record["status"] == files_store.STATUS_INDEXED
    assert record["source_type"] == "txt"
    assert files_store.stored_file_path(record).is_file()
    assert store.count() == result["chunks"]


def test_ingest_same_content_skips(tmp_path):
    path = _write(tmp_path / "a.txt")
    first = ingest.ingest_path(path)
    before = store.count()

    second = ingest.ingest_path(path)

    assert second["skipped"] is True
    assert second["doc_id"] == first["doc_id"]
    assert store.count() == before
    assert files_store.count() == 1


def test_ingest_failed_file_marks_failed(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("   \n", encoding="utf-8")

    with pytest.raises(ingest.IngestError):
        ingest.ingest_path(path)

    records = files_store.list_files()
    assert len(records) == 1
    assert records[0]["status"] == files_store.STATUS_FAILED
    assert records[0]["last_error"]
    assert records[0]["retry_count"] == 0
    assert store.count() == 0


def test_retry_failed_file_uses_stored_copy(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("   \n", encoding="utf-8")
    with pytest.raises(ingest.IngestError):
        ingest.ingest_path(path)
    record = files_store.list_files()[0]

    # 模拟修好了原文：重试应该用已落盘的副本，不需要重新上传
    _write(files_store.stored_file_path(record), "宿舍门禁刷学生一卡通。")
    result = ingest.retry_doc(record["doc_id"])

    assert result["retried"] is True
    assert result["chunks"] >= 1
    updated = files_store.get(record["doc_id"])
    assert updated["status"] == files_store.STATUS_INDEXED
    assert updated["last_error"] == ""
    assert updated["retry_count"] == 1
    assert store.count() == result["chunks"]


def test_retry_missing_source_marks_failed_with_reason(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("   \n", encoding="utf-8")
    with pytest.raises(ingest.IngestError):
        ingest.ingest_path(path)
    record = files_store.list_files()[0]
    files_store.stored_file_path(record).unlink()

    with pytest.raises(ingest.IngestError, match="原文缺失"):
        ingest.retry_doc(record["doc_id"])

    updated = files_store.get(record["doc_id"])
    assert updated["status"] == files_store.STATUS_FAILED
    assert "原文缺失" in updated["last_error"]
    assert updated["retry_count"] == 1


def test_retry_failed_batch_continues_after_one_error(tmp_path):
    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("   \n", encoding="utf-8")
    second.write_text("\n\t", encoding="utf-8")
    for path in (first, second):
        with pytest.raises(ingest.IngestError):
            ingest.ingest_path(path)

    records = {item["filename"]: item for item in files_store.list_files()}
    _write(files_store.stored_file_path(records["a.txt"]), "第一份文件有效。")
    files_store.stored_file_path(records["b.txt"]).unlink()

    results = ingest.retry_failed()

    assert len(results) == 2
    assert any(item["ok"] for item in results)
    assert any(not item["ok"] for item in results)


def test_ingest_rejects_oversized_file(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_MAX_FILE_MB", "1")
    path = tmp_path / "big.txt"
    path.write_bytes(b"x" * (1024 * 1024 + 1))

    with pytest.raises(ingest.IngestError, match="超过"):
        ingest.ingest_path(path)

    assert files_store.count() == 0


def test_ingest_directory(tmp_path):
    folder = tmp_path / "docs"
    folder.mkdir()
    _write(folder / "a.txt")
    _write(folder / "b.md", "# 门禁\n刷一卡通。")

    results = ingest.ingest_many(folder)

    assert len(results) == 2
    assert all(item["ok"] for item in results)
    assert files_store.count() == 2


def test_remove_deletes_chunks_file_and_record(tmp_path):
    path = _write(tmp_path / "a.txt")
    result = ingest.ingest_path(path)

    removed = ingest.remove_doc(result["doc_id"])

    assert removed["ok"] is True
    assert removed["chunks"] >= 1
    assert store.count() == 0
    assert files_store.get(result["doc_id"]) is None


def test_remove_missing_doc_raises():
    with pytest.raises(ingest.IngestError, match="没有这篇文档"):
        ingest.remove_doc("file-notexist")


def test_role_filter_in_keyword_search(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "keyword")
    path = _write(tmp_path / "a.txt")
    result = ingest.ingest_path(path, title="宿舍管理规定", roles=["student"])

    assert any(
        doc["doc_id"] == result["doc_id"] for doc in service.search("宿舍管理规定", role="student")
    )
    assert not any(
        doc["doc_id"] == result["doc_id"] for doc in service.search("宿舍管理规定", role="visitor")
    )


def test_keyword_search_matches_section(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "keyword")
    path = _write(tmp_path / "a.md", "# 门禁管理\n刷学生一卡通进入。")
    result = ingest.ingest_path(path, title="宿舍规定")

    docs = service.search("门禁管理怎么进", role="student")

    hit = next(doc for doc in docs if doc["doc_id"] == result["doc_id"])
    assert "刷学生一卡通" in hit["content"]


def test_rebuild_includes_file_rows(tmp_path):
    path = _write(tmp_path / "a.txt")
    ingest.ingest_path(path)

    result = seed.rebuild()

    assert result["chunks"] == store.count()
    assert result["chunks"] > 6  # 6 个内置块 + 文件块
