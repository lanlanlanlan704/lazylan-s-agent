# 向量知识库测试：切块、存储、检索分派与降级。
# 默认用假嵌入，不依赖模型；最后一条用例在模型可用时跑真实模型。

import pytest

from app.agent.knowledge import chunker, data, embeddings, seed, service, store


@pytest.fixture(autouse=True)
def temp_index(monkeypatch, tmp_path):
    monkeypatch.setenv("LANCEDB_DIR", str(tmp_path / "lancedb"))
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "lancedb")
    monkeypatch.setenv("KNOWLEDGE_TOP_K", "2")
    monkeypatch.setenv("KNOWLEDGE_MIN_SCORE", "0.2")
    yield


def _fake_embed(texts):
    """按关键词映射到 4 维向量，模拟语义检索；一篇文档可以同时命中多个主题。"""
    vectors = []
    for text in texts:
        low = text.lower()
        vector = [0.0, 0.0, 0.0, 0.0]
        if "实验楼" in text or "实验大楼" in text or "lab" in low or "442" in text:
            vector[0] = 1.0
        if "abb" in low or "机器人" in text or "c1" in low or "442" in text:
            vector[1] = 1.0
        if "录取" in text or "分数" in text:
            vector[2] = 1.0
        if not any(vector):
            vector[3] = 1.0
        vectors.append(vector)
    return vectors


def _patch_fake(monkeypatch):
    monkeypatch.setenv("EMBEDDING_DIM", "4")
    monkeypatch.setattr(embeddings, "embed", _fake_embed)
    monkeypatch.setattr(embeddings, "is_available", lambda: True)


# ---------------------------------------------------------------- 切块


def test_split_text_respects_size():
    chunks = chunker.split_text("第一句话。第二句话。第三句话。", size=8, overlap=2)
    assert chunks
    assert all(len(chunk) <= 8 for chunk in chunks)


def test_chunk_document_ids_and_long_doc():
    chunks = chunker.chunk_documents(data.KNOWLEDGE_BASE)
    assert chunks
    ids = [chunk["id"] for chunk in chunks]
    assert len(ids) == len(set(ids))
    assert any(chunk["doc_id"] == "doc-003" for chunk in chunks)
    assert len({chunk["id"] for chunk in chunks if chunk["doc_id"] == "doc-003"}) > 1


# ---------------------------------------------------------------- 存储


def test_store_rebuild_and_search(monkeypatch):
    _patch_fake(monkeypatch)
    rows = seed.build_rows()
    store.rebuild(rows, 4)

    assert store.count() == len(rows)
    hits = store.search([1.0, 0.0, 0.0, 0.0], 3)
    assert hits
    assert hits[0]["_distance"] is not None


def test_store_upsert_is_idempotent(monkeypatch):
    _patch_fake(monkeypatch)
    rows = seed.build_rows()
    store.rebuild(rows, 4)
    before = store.count()

    store.upsert(rows)
    assert store.count() == before


# ---------------------------------------------------------------- 检索


def test_semantic_query_hits_building_codes(monkeypatch):
    _patch_fake(monkeypatch)
    seed.rebuild()

    docs = service.search("实验楼在哪里")
    assert docs
    assert docs[0]["doc_id"] == "doc-001"


def test_exact_query_hits_lab(monkeypatch):
    _patch_fake(monkeypatch)
    seed.rebuild()

    docs = service.search("C1 442")
    assert docs
    assert docs[0]["doc_id"] == "doc-001"


def test_vector_failure_falls_back_to_keywords(monkeypatch):
    _patch_fake(monkeypatch)
    seed.rebuild()

    def broken(texts):
        raise embeddings.EmbeddingUnavailable("模型不可用")

    monkeypatch.setattr(embeddings, "embed", broken)
    docs = service.search("C1 442")
    assert docs
    assert docs[0]["doc_id"] == "doc-001"


def test_no_index_falls_back_to_keywords(monkeypatch):
    _patch_fake(monkeypatch)
    docs = service.search("C1 楼的 ABB 机器人实验室")
    assert docs
    assert docs[0]["doc_id"] == "doc-001"


def test_keyword_backend_ignores_vectors(monkeypatch):
    _patch_fake(monkeypatch)
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "keyword")
    docs = service.search("2026 年浙江计算机科学与技术多少分")
    assert any(doc["doc_id"] == "doc-003" for doc in docs)


# ---------------------------------------------------------------- 真实模型


def test_real_model_semantic_search(monkeypatch, tmp_path):
    """模型存在时用真实向量验证语义命中；否则跳过。"""
    monkeypatch.delenv("EMBEDDING_MODEL_DIR", raising=False)
    monkeypatch.setenv("EMBEDDING_DIM", "512")
    monkeypatch.setenv("LANCEDB_DIR", str(tmp_path / "real_lancedb"))
    monkeypatch.setenv("KNOWLEDGE_REWRITE_ENABLED", "0")

    if not embeddings.is_available():
        pytest.skip("本地嵌入模型不可用")

    seed.rebuild()
    docs = service.search("实验楼在哪里")
    assert any(doc["doc_id"] == "doc-001" for doc in docs)
    # 无关问题不应硬凑结果
    assert service.search("食堂糖醋排骨多少钱") == []


def test_vector_search_filters_restricted_docs_by_role(monkeypatch):
    """向量检索同样按角色过滤：游客拿不到宿舍内部信息。"""
    _patch_fake(monkeypatch)
    store.rebuild(seed.build_rows(), 4)
    question = "西和十三栋宿舍"

    assert any(
        doc["doc_id"] == "doc-004" for doc in service.search(question, role="student")
    )
    assert not any(
        doc["doc_id"] == "doc-004" for doc in service.search(question, role="visitor")
    )
    assert not any(doc["doc_id"] == "doc-004" for doc in service.search(question))


def test_merge_keeps_top_scoring_chunks(monkeypatch):
    """同一篇文档超过 3 块过线时，按分数取前 3，再按原文顺序拼接。"""
    monkeypatch.setattr(embeddings, "embed", lambda texts: [[0.0, 0.0, 0.0, 1.0]])
    rows = [
        {
            "doc_id": "doc-003",
            "title": "录取分数",
            "chunk_index": index,
            "content": f"块{index}",
            "keywords": [],
            "_distance": distance,
        }
        for index, distance in zip(range(4), (0.40, 0.35, 0.30, 0.10))
    ]
    monkeypatch.setattr(store, "search", lambda vector, limit: rows)

    docs = service.search_vectors("随便问问", 2)

    assert docs
    content = docs[0]["content"]
    # 分数最低的块 0 被挤出，分数最高的块 3 保留
    assert "块0" not in content
    assert "块3" in content
    # 拼接仍按原文顺序
    assert content.index("块1") < content.index("块2") < content.index("块3")
