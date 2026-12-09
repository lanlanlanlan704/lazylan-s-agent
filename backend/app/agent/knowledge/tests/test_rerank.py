# rerank 集成测试：用替身分数验证排序、开关与降级。

import pytest

from app.agent.knowledge import service


def _docs(*ids):
    return [{"doc_id": doc_id, "title": f"t-{doc_id}", "content": f"c-{doc_id}"} for doc_id in ids]


def test_rerank_reorders_by_new_score(monkeypatch):
    monkeypatch.setattr(service.reranker, "enabled", lambda: True)
    monkeypatch.setattr(
        service.reranker, "score_pairs", lambda query, texts: [0.2, 0.9, 0.5]
    )

    ranked = service._rerank("问题", _docs("d1", "d2", "d3"), 2)

    assert [doc["doc_id"] for doc in ranked] == ["d2", "d3"]


def test_rerank_disabled_keeps_order(monkeypatch):
    monkeypatch.setattr(service.reranker, "enabled", lambda: False)

    def fail(*args):
        raise AssertionError("关闭时不应调用模型")

    monkeypatch.setattr(service.reranker, "score_pairs", fail)

    ranked = service._rerank("问题", _docs("d1", "d2"), 2)

    assert [doc["doc_id"] for doc in ranked] == ["d1", "d2"]


def test_rerank_failure_keeps_order(monkeypatch):
    monkeypatch.setattr(service.reranker, "enabled", lambda: True)

    def broken(*args):
        raise RuntimeError("模型坏了")

    monkeypatch.setattr(service.reranker, "score_pairs", broken)

    ranked = service._rerank("问题", _docs("d1", "d2"), 2)

    assert [doc["doc_id"] for doc in ranked] == ["d1", "d2"]


def test_rerank_drops_below_min_score(monkeypatch):
    monkeypatch.setattr(service.reranker, "enabled", lambda: True)
    monkeypatch.setattr(
        service.reranker, "score_pairs", lambda query, texts: [0.9, 0.005]
    )
    monkeypatch.setenv("RERANK_MIN_SCORE", "0.01")

    ranked = service._rerank("问题", _docs("d1", "d2"), 2)

    assert [doc["doc_id"] for doc in ranked] == ["d1"]


def test_rerank_scores_single_candidate_for_threshold(monkeypatch):
    monkeypatch.setattr(service.reranker, "enabled", lambda: True)
    monkeypatch.setattr(service.reranker, "score_pairs", lambda query, texts: [0.005])
    monkeypatch.setenv("RERANK_MIN_SCORE", "0.01")

    ranked = service._rerank("问题", _docs("d1"), 2)

    assert ranked == []


def test_rerank_uses_best_chunk_score(monkeypatch):
    """同一篇文档有多个块时，取最高块分，而不是整段平均分。"""
    docs = [
        {
            "doc_id": "a",
            "title": "t-a",
            "content": "x\ny",
            "chunks": [
                {"chunk_index": 0, "content": "x"},
                {"chunk_index": 1, "content": "y"},
            ],
        },
        {
            "doc_id": "b",
            "title": "t-b",
            "content": "z",
            "chunks": [{"chunk_index": 0, "content": "z"}],
        },
    ]
    monkeypatch.setattr(service.reranker, "enabled", lambda: True)
    monkeypatch.setattr(
        service.reranker, "score_pairs", lambda query, texts: [0.1, 0.9, 0.2]
    )
    monkeypatch.setenv("RERANK_MIN_SCORE", "0.01")

    ranked = service._rerank("问题", docs, 2)

    assert [doc["doc_id"] for doc in ranked] == ["a", "b"]


def test_search_requests_rerank_candidate_count(monkeypatch):
    captured = {}

    def fake_search(question, limit, role, department_id, target_year=None, user_grade=None, compare=False):
        captured["limit"] = limit
        return _docs("d1", "d2")

    monkeypatch.setattr(service, "_search_once", fake_search)
    monkeypatch.setattr(service.reranker, "enabled", lambda: True)
    monkeypatch.setattr(
        service.reranker, "score_pairs", lambda query, texts: [0.9, 0.1]
    )

    docs = service.search("问题", limit=2)

    assert captured["limit"] == 10
    assert [doc["doc_id"] for doc in docs] == ["d1", "d2"]
