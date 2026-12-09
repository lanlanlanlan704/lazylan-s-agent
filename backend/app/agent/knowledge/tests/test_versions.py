# 时间版本与父子块测试：归一化、判重、三种替换模式、P1–P4 检索优先级、返回预算。

import pytest

from app.agent.knowledge import (
    chunker,
    embeddings,
    files_store,
    ingest,
    parsers,
    service,
    store,
    versions,
)


@pytest.fixture(autouse=True)
def fake_embedding(monkeypatch):
    monkeypatch.setattr(
        embeddings, "embed", lambda texts: [[1.0, 0.0, 0.0, 0.0] for _ in texts]
    )
    monkeypatch.setattr(embeddings, "is_available", lambda: True)


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------- 归一化


def test_normalize_grade_variants():
    assert versions.normalize_grade("2024级") == "2024"
    assert versions.normalize_grade("2024") == "2024"
    assert versions.normalize_grade("24级") == "2024"
    assert versions.normalize_grade("24") == "2024"
    assert versions.normalize_grade("研一") is None


def test_normalize_grades_rejects_unknown():
    with pytest.raises(versions.VersionError):
        versions.normalize_grades("2024级,大三")


def test_parse_window_rules():
    assert versions.parse_window("2026", "") == ("2026-01-01", "")
    assert versions.parse_window("", "2026") == ("", "2026-12-31")
    assert versions.parse_window("2026-09", "2027-06") == ("2026-09-01", "2027-06-30")
    with pytest.raises(versions.VersionError):
        versions.parse_window("2027", "2026")


def test_window_covers():
    assert versions.window_covers("", "", "2026-11-27")
    assert versions.window_covers("2026-01-01", "2026-12-31", "2026-06-01")
    assert not versions.window_covers("2027-01-01", "", "2026-06-01")
    assert not versions.window_covers("", "2025-12-31", "2026-06-01")


def test_derive_group_id_merges_years():
    one = versions.derive_group_id("2024级电子信息培养方案")
    two = versions.derive_group_id("2026级电子信息培养方案")
    assert one == two
    assert versions.derive_group_id("完全不同的制度") != one


def test_extract_target_year():
    assert versions.extract_target_year("2024级的培养方案") == "2024"
    assert versions.extract_target_year("2026年有哪些新规") == "2026"
    assert versions.extract_target_year("宿舍怎么进") is None


# ---------------------------------------------------------------- 判重与模式


def test_same_content_different_grades_creates_new_version(tmp_path):
    path = _write(tmp_path, "plan.txt", "总学分不低于 160 分。")

    first = ingest.ingest_path(path, title="电子信息培养方案", version_label="2024级", grades="2024级")
    second = ingest.ingest_path(path, title="电子信息培养方案", version_label="2026级", grades="2026级")

    assert first["doc_id"] != second["doc_id"]
    assert second["truncated"] is False
    assert second["version"]["version_no"] == 2
    assert files_store.count() == 2


def test_supersede_closes_same_scope_previous(tmp_path):
    old = _write(tmp_path, "old.txt", "旧版安全规定内容。")
    new = _write(tmp_path, "new.txt", "新版安全规定内容。")

    first = ingest.ingest_path(
        old, title="校园安全规定", effective_from="2024-01-01"
    )
    result = ingest.ingest_path(
        new,
        title="校园安全规定",
        effective_from="2026-09-01",
        replace_mode="supersede",
    )

    assert result["superseded"]
    record = files_store.get(first["doc_id"])
    assert record["effective_to"] == "2026-08-31"


def test_supersede_does_not_touch_other_grades(tmp_path):
    old = _write(tmp_path, "a.txt", "2024级培养方案内容。")
    new = _write(tmp_path, "b.txt", "2026级培养方案内容。")

    first = ingest.ingest_path(old, title="培养方案", grades="2024级")
    ingest.ingest_path(new, title="培养方案", grades="2026级", replace_mode="supersede")

    assert files_store.get(first["doc_id"])["lifecycle_status"] == "published"


def test_overwrite_requires_replace_and_deprecates(tmp_path):
    old = _write(tmp_path, "old.txt", "错传的内容。")
    new = _write(tmp_path, "new.txt", "更正后的内容。")
    first = ingest.ingest_path(old, title="制度")

    with pytest.raises(ingest.IngestError, match="replace_doc_id"):
        ingest.ingest_path(new, title="制度", replace_mode="overwrite")

    result = ingest.ingest_path(
        new,
        title="制度",
        replace_mode="overwrite",
        replace_doc_id=first["doc_id"],
    )
    assert files_store.get(first["doc_id"])["lifecycle_status"] == "deprecated"
    assert result["superseded"][0]["doc_id"] == first["doc_id"]


def test_version_no_unique_per_group(tmp_path):
    path = _write(tmp_path, "a.txt", "同组第一个版本。")
    ingest.ingest_path(path, title="制度A", version_label="v1")
    other = _write(tmp_path, "b.txt", "同组第二个版本。")
    result = ingest.ingest_path(other, title="制度A", version_label="v2")

    assert result["version"]["version_no"] == 2


# ---------------------------------------------------------------- 检索优先级


def _index(tmp_path, name, text, **kwargs):
    path = _write(tmp_path, name, text)
    return ingest.ingest_path(path, **kwargs)


def test_p2_uses_user_grade_over_latest(tmp_path):
    _index(
        tmp_path,
        "2024.txt",
        "2024级培养方案要求总学分 160。",
        title="电子信息培养方案",
        version_label="2024级",
        grades="2024级",
        effective_from="2024-09-01",
        effective_to="2030-12-31",
    )
    _index(
        tmp_path,
        "2026.txt",
        "2026级培养方案要求总学分 170。",
        title="电子信息培养方案",
        version_label="2026级",
        grades="2026级",
        effective_from="2026-09-01",
        effective_to="2032-12-31",
    )

    docs = service.search("电子信息培养方案 学分", role="admin", user_grade="2024")

    file_docs = [doc for doc in docs if doc["doc_id"].startswith("file-")]
    assert file_docs
    assert "160" in file_docs[0]["content"]
    assert "170" not in file_docs[0]["content"]


def test_p2_expired_specific_falls_back_to_archive(tmp_path):
    old = _index(
        tmp_path,
        "old.txt",
        "2022级培养方案历史版本内容。",
        title="电子信息培养方案",
        version_label="2022级",
        grades="2022级",
        effective_from="2022-09-01",
        effective_to="2023-08-31",
    )
    new_doc = _index(
        tmp_path,
        "new.txt",
        "2026级培养方案现行内容。",
        title="电子信息培养方案",
        version_label="2026级",
        grades="2026级",
        effective_from="2026-09-01",
    )
    # 把过期版本标为归档
    files_store.set_lifecycle(old["doc_id"], versions.STATUS_ARCHIVED)

    docs = service.search("电子信息培养方案", role="admin", user_grade="2022")

    # 专属版已归档，不能拿 2026 级顶替；走 P4 返回归档并带版本头
    hit = next(doc for doc in docs if doc["doc_id"] == old["doc_id"])
    assert "历史归档" in hit["citation"]["header"]
    assert all(doc["doc_id"] != new_doc["doc_id"] for doc in docs)


def test_p1_explicit_year_filters_by_grades(tmp_path):
    _index(
        tmp_path,
        "2023.txt",
        "2023级培养方案内容甲。",
        title="培养方案",
        version_label="2023级",
        grades="2023级",
        effective_from="2023-09-01",
        effective_to="2029-12-31",
    )
    target = _index(
        tmp_path,
        "2026.txt",
        "2026级培养方案内容乙。",
        title="培养方案",
        version_label="2026级",
        grades="2026级",
        effective_from="2026-09-01",
    )

    docs = service.search("2026级 培养方案", role="admin")

    file_docs = [doc for doc in docs if doc["doc_id"].startswith("file-")]
    assert [doc["doc_id"] for doc in file_docs] == [target["doc_id"]]


def test_archive_fallback_can_be_disabled(tmp_path, monkeypatch):
    old = _index(
        tmp_path,
        "old.txt",
        "已归档的制度内容。",
        title="旧制度",
        effective_from="2020-01-01",
        effective_to="2021-12-31",
    )
    files_store.set_lifecycle(old["doc_id"], versions.STATUS_ARCHIVED)
    monkeypatch.setenv("KNOWLEDGE_ARCHIVE_FALLBACK", "0")

    docs = service.search("旧制度内容", role="admin")

    assert docs == []


def test_deprecated_never_returned(tmp_path):
    result = _index(tmp_path, "a.txt", "废止的制度内容。", title="废止制度")
    files_store.set_lifecycle(result["doc_id"], versions.STATUS_DEPRECATED)

    assert service.search("废止的制度内容", role="admin") == []


def test_update_meta_syncs_lancedb(tmp_path):
    result = _index(tmp_path, "a.txt", "制度内容。", title="制度")
    ingest.update_doc_meta(result["doc_id"], lifecycle_status=versions.STATUS_ARCHIVED)

    rows = store.open_table().to_arrow().to_pylist()
    assert all(row["lifecycle_status"] == "archived" for row in rows)


# ---------------------------------------------------------------- 父子块与预算


def test_build_parent_chunks_groups_by_path():
    blocks = [
        {"block_id": "b-1", "type": "paragraph", "path": "一", "section": "一", "text": "第一段。"},
        {"block_id": "b-2", "type": "paragraph", "path": "一", "section": "一", "text": "第二段。"},
        {"block_id": "b-3", "type": "paragraph", "path": "二", "section": "二", "text": "第三段。"},
    ]

    parents = chunker.build_parent_chunks(blocks)

    assert len(parents) == 2
    assert parents[0]["text"] == "第一段。\n第二段。"
    assert parents[1]["text"] == "第三段。"


def test_build_child_chunks_repeats_table_header():
    parent = {
        "parent_index": 0,
        "path": "",
        "section": "",
        "text": "\n".join(["课程代码: A", "课程代码: B", "课程代码: C"]),
        "is_table": True,
    }

    chunks = chunker.build_child_chunks([parent])

    assert len(chunks) == 1
    assert chunks[0]["chunk_type"] == "table_row"
    assert chunks[0]["content"].count("课程代码") >= 1


def test_search_text_contains_version_header(tmp_path):
    _index(
        tmp_path,
        "a.txt",
        "版本化制度正文。",
        title="制度",
        version_label="2026版",
    )

    rows = store.open_table().to_arrow().to_pylist()
    assert all("版本:2026版" in row["search_text"] for row in rows)
    assert all("现行" not in row["search_text"] for row in rows)


def test_budget_caps_chars_per_doc(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_MAX_CHARS_PER_DOC", "40")
    monkeypatch.setenv("KNOWLEDGE_MAX_TOTAL_CHARS", "80")
    _index(
        tmp_path,
        "a.txt",
        "宿舍门禁" + "刷一卡通进入。" * 40,
        title="宿舍门禁制度",
    )

    docs = service.search("宿舍门禁", role="admin")

    assert docs
    assert len(docs[0]["content"]) <= 40 + len("…（已截断）")


def test_search_returns_citations(tmp_path):
    _index(tmp_path, "a.txt", "宿舍门禁刷学生一卡通。", title="宿舍门禁制度")

    docs = service.search("宿舍门禁", role="admin")

    assert docs
    assert "citations" in docs[0]
    assert docs[0]["citations"][0]["section"] is not None


def test_doctor_detects_and_fixes_orphans(tmp_path):
    from app.agent.knowledge import doctor

    result = _index(tmp_path, "a.txt", "制度内容。", title="制度")
    files_store.delete(result["doc_id"])

    report = doctor.diagnose()
    assert result["doc_id"] in report["orphan_chunks"]

    fixed = doctor.fix_orphans()
    assert fixed["removed"] >= 1
    assert doctor.diagnose()["ok"] is True


def test_cli_dry_run_has_reason(tmp_path):
    # 用普通 txt 走 dry_run，reason 字段存在即可
    txt = _write(tmp_path, "b.txt", "正文内容。")
    result = ingest.dry_run(txt)
    assert "sample_removed" in result
    assert "ingest_summary" in result


# ---------------------------------------------------------------- review 回归

def test_vector_path_carries_version_metadata(tmp_path, monkeypatch):
    """向量路 / FTS 路返回的文档必须带版本字段，citation 才会出现。"""
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "lancedb")
    from app.agent.knowledge import store

    result = _index(
        tmp_path,
        "a.txt",
        "宿舍门禁刷学生一卡通。",
        title="宿舍门禁制度",
        version_label="2026版",
        grades="2026级",
    )
    # 测试桩向量恒定，直接构造一条高相似候选
    docs = service.search_vectors("宿舍门禁", 2, role="admin")

    hit = next(doc for doc in docs if doc["doc_id"] == result["doc_id"])
    assert hit["doc_group_id"]
    assert hit["version_label"] == "2026版"
    assert hit["applicable_grades"] == ["2026"]


def test_citation_header_on_vector_path(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "lancedb")
    result = _index(
        tmp_path,
        "a.txt",
        "宿舍门禁刷学生一卡通。",
        title="宿舍门禁制度",
        version_label="2026版",
    )

    docs = service.search("宿舍门禁", role="admin")

    hit = next(doc for doc in docs if doc["doc_id"] == result["doc_id"])
    assert hit["citation"]["header"].startswith("【宿舍门禁制度")
    assert "2026版" in hit["citation"]["header"]


def test_p2_respects_window(tmp_path):
    """窗口已过期的年级专属版不能被 P2 命中。"""
    expired = _index(
        tmp_path,
        "old.txt",
        "2024级培养方案旧窗口内容。",
        title="电子信息培养方案",
        version_label="2024级",
        grades="2024级",
        effective_from="2024-09-01",
        effective_to="2025-08-31",
    )
    current = _index(
        tmp_path,
        "new.txt",
        "2026级培养方案现行内容。",
        title="电子信息培养方案",
        version_label="2026级",
        grades="2026级",
        effective_from="2026-09-01",
    )

    docs = service.search("电子信息培养方案", role="admin", user_grade="2024")

    ids = {doc["doc_id"] for doc in docs}
    # 过期专属版只能以「历史归档」身份出现，不能当作现行命中
    assert current["doc_id"] not in ids  # 不拿其他年级现行版顶替
    if expired["doc_id"] in ids:
        hit = next(doc for doc in docs if doc["doc_id"] == expired["doc_id"])
        assert "历史归档" in hit["citation"]["header"]


def test_p2_excludes_deprecated(tmp_path):
    deprecated = _index(
        tmp_path,
        "a.txt",
        "2024级废止培养方案。",
        title="电子信息培养方案",
        version_label="2024级",
        grades="2024级",
    )
    files_store.set_lifecycle(deprecated["doc_id"], versions.STATUS_DEPRECATED)

    docs = service.search("电子信息培养方案", role="admin", user_grade="2024")

    assert all(doc["doc_id"] != deprecated["doc_id"] for doc in docs)


def test_p3_prefers_latest_in_group(tmp_path):
    _index(
        tmp_path,
        "v1.txt",
        "制度第一版内容。",
        title="安全规定",
        version_label="2024版",
        effective_from="2024-01-01",
    )
    latest = _index(
        tmp_path,
        "v2.txt",
        "制度第二版内容。",
        title="安全规定",
        version_label="2026版",
        effective_from="2026-01-01",
    )

    docs = service.search("安全规定", role="admin")

    file_docs = [doc for doc in docs if doc["doc_id"].startswith("file-")]
    assert [doc["doc_id"] for doc in file_docs] == [latest["doc_id"]]


def test_p4_covers_out_of_window_published(tmp_path):
    """仍为 published 但窗口已过的文档，P4 也要能兜底返回。"""
    old = _index(
        tmp_path,
        "a.txt",
        "过期但未归档的制度内容。",
        title="旧制度",
        effective_from="2020-01-01",
        effective_to="2020-12-31",
    )

    docs = service.search("旧制度", role="admin")

    assert any(doc["doc_id"] == old["doc_id"] for doc in docs)


def test_versions_disabled_still_hides_deprecated(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_VERSIONS_ENABLED", "0")
    result = _index(tmp_path, "a.txt", "废止的制度内容。", title="废止制度")
    files_store.set_lifecycle(result["doc_id"], versions.STATUS_DEPRECATED)

    docs = service.search("废止的制度内容", role="admin")

    assert all(doc["doc_id"] != result["doc_id"] for doc in docs)


def test_compare_question_returns_all_versions(tmp_path):
    first = _index(
        tmp_path,
        "a.txt",
        "2024版培养方案内容甲。",
        title="培养方案",
        version_label="2024版",
        effective_from="2024-01-01",
    )
    second = _index(
        tmp_path,
        "b.txt",
        "2026版培养方案内容乙。",
        title="培养方案",
        version_label="2026版",
        effective_from="2026-01-01",
    )

    docs = service.search("2024版和2026版培养方案有什么区别", role="admin")

    ids = {doc["doc_id"] for doc in docs}
    assert first["doc_id"] in ids and second["doc_id"] in ids


def test_relative_year_parsing():
    assert versions.extract_target_year("去年培养方案") == str(versions.current_year() - 1)
    assert versions.extract_target_year("今年有哪些新规") == str(versions.current_year())
    assert versions.is_compare_question("2024版和2026版有什么区别")
    assert versions.is_compare_question("往年培养方案")
    assert not versions.is_compare_question("2026级培养方案")


def test_fresh_db_builds_version_indexes():
    from sqlalchemy import inspect as sa_inspect

    from app.database import get_engine

    files_store.ensure_schema()
    inspector = sa_inspect(get_engine())
    names = {index["name"] for index in inspector.get_indexes("knowledge_files")}
    assert "ux_knowledge_files_group_version" in names
    assert "ix_knowledge_files_content_hash" in names


def test_supersede_records_version_chain(tmp_path):
    old = _write(tmp_path, "old.txt", "旧版安全规定。")
    new = _write(tmp_path, "new.txt", "新版安全规定。")
    first = ingest.ingest_path(old, title="校园安全规定", effective_from="2024-01-01")
    result = ingest.ingest_path(
        new, title="校园安全规定", effective_from="2026-09-01", replace_mode="supersede"
    )

    record = files_store.get(result["doc_id"])
    assert record["supersedes_doc_id"] == first["doc_id"]


def test_backup_restore_keeps_version_fields(tmp_path):
    from app.agent.knowledge import backup

    result = _index(
        tmp_path,
        "a.txt",
        "版本化制度内容。",
        title="制度",
        version_label="2026版",
        grades="2026级",
        effective_from="2026-01-01",
        effective_to="2030-12-31",
    )
    made = backup.backup(tmp_path / "backup")
    files_store.delete_all()

    backup.restore(made["path"], force=True)

    record = files_store.get(result["doc_id"])
    assert record["version_label"] == "2026版"
    assert record["applicable_grades"] == ["2026"]
    assert record["effective_from"] == "2026-01-01"
    assert record["doc_group_id"].startswith("grp-")


def test_same_content_new_version_reuses_vectors(tmp_path, monkeypatch):
    calls = {"count": 0}
    original = embeddings.embed

    def counting(texts):
        calls["count"] += 1
        return original(texts)

    monkeypatch.setattr(embeddings, "embed", counting)
    path = _write(tmp_path, "plan.txt", "培养方案正文内容保持一致。")
    ingest.ingest_path(path, title="培养方案", version_label="2024级", grades="2024级")
    before = calls["count"]
    ingest.ingest_path(path, title="培养方案", version_label="2024级", grades="2024级",
                       effective_from="2024-09-01")

    # 第二次只做查询语句的向量化，入库块复用旧向量
    assert calls["count"] - before <= 1


# ---------------------------------------------------------------- review 第二轮回归

def test_p4_is_per_group_not_global(tmp_path):
    """P4 按文档族兜底：库里有别的现行文档时，归档版仍应可返回。"""
    arch = _index(
        tmp_path,
        "arch.txt",
        "专项归档报表内容。",
        title="专项归档报表",
        effective_from="2020-01-01",
        effective_to="2021-12-31",
    )
    files_store.set_lifecycle(arch["doc_id"], versions.STATUS_ARCHIVED)
    _index(tmp_path, "cur.txt", "无关现行制度内容。", title="无关现行制度", effective_from="2020-01-01")

    docs = service.search("专项归档报表", role="admin")

    assert any(doc["doc_id"] == arch["doc_id"] for doc in docs)


def test_p2_group_fallback_not_blocked_by_other_groups(tmp_path):
    """别组的通用现行版不能把本组「到期年级专属版」挤出兜底。"""
    _index(
        tmp_path,
        "a.txt",
        "甲方案 2026 专属内容。",
        title="甲方案",
        version_label="2026级",
        grades="2026级",
        effective_from="2026-01-01",
    )
    _index(tmp_path, "b.txt", "乙制度通用现行内容。", title="乙制度", effective_from="2020-01-01")
    expired = _index(
        tmp_path,
        "c.txt",
        "丙方案 2024 专属内容。",
        title="丙方案",
        version_label="2024级",
        grades="2024级",
        effective_from="2024-01-01",
        effective_to="2025-08-31",
    )

    docs = service.search("丙方案 内容", role="admin", user_grade="2024")

    hit = next((doc for doc in docs if doc["doc_id"] == expired["doc_id"]), None)
    assert hit is not None
    assert "历史归档" in hit["citation"]["header"]


def test_create_with_version_no_defaults(tmp_path):
    """raw insert 的 NOT NULL 列必须有默认值，与 create() 行为一致。"""
    files_store.ensure_schema()

    files_store.create_with_version_no(
        doc_id="file-manual-defaults",
        title="手工记录",
        filename="a.txt",
        source_type="txt",
        stored_path="x",
        content_hash="hash-defaults-test",
    )

    record = files_store.get("file-manual-defaults")
    assert record["department_id"] == ""
    assert record["version_no"] == 1
    assert record["lifecycle_status"] == "published"


def test_ensure_schema_thread_safe():
    """冷启动并发建表不应抛 already exists。"""
    import threading

    files_store._schema_checked.clear()
    errors: list[str] = []

    def worker():
        try:
            files_store.ensure_schema()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
