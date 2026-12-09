# 全文检索测试：建索引、精确词命中、数据变更后索引失效。

import pytest

from app.agent.knowledge import data, embeddings, seed, service, store


def _fake_embed(texts):
    return [[0.0, 0.0, 0.0, 1.0] for _ in texts]


@pytest.fixture
def fts_index(monkeypatch, tmp_path):
    monkeypatch.setenv("LANCEDB_DIR", str(tmp_path / "lancedb"))
    monkeypatch.setenv("LANCE_LANGUAGE_MODEL_HOME", str(tmp_path / "lance_models"))
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "lancedb")
    monkeypatch.setenv("EMBEDDING_DIM", "4")
    monkeypatch.setattr(embeddings, "embed", _fake_embed)
    monkeypatch.setattr(embeddings, "is_available", lambda: True)
    seed.rebuild(docs=data.KNOWLEDGE_BASE)


def test_fts_index_finds_exact_terms(fts_index):
    hits = store.search_fts("C1 442", 5)

    assert hits
    assert hits[0]["doc_id"] == "doc-001"
    assert hits[0]["_score"] > 0


def test_fts_index_finds_building_name(fts_index):
    hits = store.search_fts("实验大楼", 5)

    assert hits
    assert hits[0]["doc_id"] == "doc-001"


def test_fts_empty_query_returns_empty(fts_index):
    assert store.search_fts("", 5) == []
    assert store.search_fts("   ", 5) == []


def test_fts_does_not_match_single_char_noise(fts_index):
    """2–3 字 ngram 不产生单字 token：「校车」不会被拆出「车」去命中「车库」。"""
    assert store.search_fts("校车几点发车", 5) == []


def test_fts_matches_colloquial_washing(fts_index):
    """「洗衣服」和正文里的「洗衣机」共享「洗衣」，不需要改写也能命中。"""
    hits = store.search_fts("寝室可以洗衣服吗", 5)

    assert hits
    assert hits[0]["doc_id"] == "doc-004"


def test_fts_missing_index_returns_empty(monkeypatch, tmp_path):
    monkeypatch.setenv("LANCEDB_DIR", str(tmp_path / "empty_lancedb"))

    assert store.search_fts("C1 442", 5) == []


def test_upsert_invalidates_fts_until_rebuilt(fts_index):
    rows = seed.build_rows(data.KNOWLEDGE_BASE)
    store.upsert(rows)

    assert not store.fts_ready()
    assert store.search_fts("C1 442", 5) == []

    store.create_fts_index()
    assert store.fts_ready()
    assert store.search_fts("C1 442", 5)


def test_rrf_prefers_doc_seen_by_both_routes():
    from app.agent.knowledge import service

    vector = [{"doc_id": "a", "title": "", "content": ""}, {"doc_id": "b", "title": "", "content": ""}]
    fts = [{"doc_id": "a", "title": "", "content": ""}, {"doc_id": "c", "title": "", "content": ""}]

    out = service._rrf([vector, fts], 3)

    assert out[0]["doc_id"] == "a"


def _fts_rows(*rows):
    return [
        {
            "doc_id": doc_id,
            "title": doc_id,
            "chunk_index": index,
            "content": content,
            "_score": score,
        }
        for index, (doc_id, content, score) in enumerate(rows)
    ]


def test_rrf_merges_chunks_from_both_routes():
    """同一篇文档在两路里出现时，块要合并去重，而不是按正文长度二选一。"""
    vector = [
        {
            "doc_id": "a",
            "title": "t-a",
            "content": "向量块",
            "chunks": [{"chunk_index": 0, "content": "向量块", "score": 0.9}],
        }
    ]
    fts = [
        {
            "doc_id": "a",
            "title": "t-a",
            "content": "FTS块",
            "chunks": [{"chunk_index": 1, "content": "FTS块", "score": 5.0}],
        }
    ]

    out = service._rrf([vector, fts], 2)

    assert {chunk["content"] for chunk in out[0]["chunks"]} == {"向量块", "FTS块"}
    assert "向量块" in out[0]["content"] and "FTS块" in out[0]["content"]


def test_fts_docs_rejects_weak_batch(monkeypatch):
    """整批最高分低于门槛时，FTS 路直接返回空，不把低分块交给重排。"""
    monkeypatch.setattr(store, "search_fts", lambda query, limit: _fts_rows(("doc-003", "录取分数", 2.93)))
    monkeypatch.setattr(
        service,
        "_allowed_doc_ids",
        lambda role, department_id=None, target_year=None, user_grade=None, compare=False: {"doc-003"},
    )
    monkeypatch.setenv("KNOWLEDGE_FTS_MIN_TOP_SCORE", "3.5")

    assert service._fts_docs("电子信息培养方案有哪些课", 10, role="visitor") == []


def test_fts_docs_drops_low_relative_chunks(monkeypatch):
    """同一批里低于最高分 40% 的块被丢弃，不进入文档正文。"""
    rows = _fts_rows(
        ("doc-a", "a0", 10.0),
        ("doc-a", "a1", 9.0),
        ("doc-b", "b0", 3.0),
        ("doc-a", "a2", 1.0),
    )
    monkeypatch.setattr(store, "search_fts", lambda query, limit: rows)
    monkeypatch.setattr(
        service,
        "_allowed_doc_ids",
        lambda role, department_id=None, target_year=None, user_grade=None, compare=False: {"doc-a", "doc-b"},
    )
    monkeypatch.setenv("KNOWLEDGE_FTS_MIN_TOP_SCORE", "3.5")
    monkeypatch.setenv("KNOWLEDGE_FTS_MIN_RATIO", "0.4")

    docs = service._fts_docs("问题", 10)

    assert [doc["doc_id"] for doc in docs] == ["doc-a"]
    assert "a0" in docs[0]["content"] and "a1" in docs[0]["content"]
    assert "a2" not in docs[0]["content"]
    assert "b0" not in docs[0]["content"]
