# 查询改写兜底测试：只在第一轮为空时触发，结果按文档去重合并。

import pytest

from app.agent.knowledge import rewrite, service


def test_rewrite_fallback_runs_on_empty_result(monkeypatch):
    calls: list[str] = []

    def fake_search(question, limit, role, department_id, target_year=None, user_grade=None, compare=False):
        calls.append(question)
        if question == "改写一":
            return [{"doc_id": "d1", "title": "t", "content": "c"}]
        if question == "改写二":
            return [
                {"doc_id": "d1", "title": "t", "content": "c"},
                {"doc_id": "d2", "title": "t2", "content": "c2"},
            ]
        return []

    monkeypatch.setattr(service, "_search_once", fake_search)
    monkeypatch.setattr(rewrite, "enabled", lambda: True)
    monkeypatch.setattr(rewrite, "rewrite_question", lambda q: ["改写一", "改写二"])

    docs = service.search("原问题")

    assert [doc["doc_id"] for doc in docs] == ["d1", "d2"]
    assert calls == ["原问题", "改写一", "改写二"]


def test_rewrite_skipped_when_first_search_has_results(monkeypatch):
    def fake_search(question, limit, role, department_id, target_year=None, user_grade=None, compare=False):
        return [{"doc_id": "d0", "title": "t", "content": "c"}]

    def fail_rewrite(question):
        raise AssertionError("有结果时不应改写")

    monkeypatch.setattr(service, "_search_once", fake_search)
    monkeypatch.setattr(rewrite, "enabled", lambda: True)
    monkeypatch.setattr(rewrite, "rewrite_question", fail_rewrite)

    docs = service.search("原问题")

    assert [doc["doc_id"] for doc in docs] == ["d0"]


def test_rewrite_returns_empty_when_disabled(monkeypatch):
    monkeypatch.setattr(service, "_search_once", lambda *args: [])
    monkeypatch.setattr(rewrite, "enabled", lambda: False)

    assert service.search("原问题") == []


def test_rewrite_returns_empty_when_no_variants(monkeypatch):
    monkeypatch.setattr(service, "_search_once", lambda *args: [])
    monkeypatch.setattr(rewrite, "enabled", lambda: True)
    monkeypatch.setattr(rewrite, "rewrite_question", lambda q: [])

    assert service.search("原问题") == []


def test_parse_variants_from_json():
    variants = rewrite._parse('["宿舍有洗衣机吗", "十三栋洗衣设施"]', "寝室可以洗衣服吗")

    assert variants == ["宿舍有洗衣机吗", "十三栋洗衣设施"]


def test_parse_variants_skips_original_and_duplicates():
    variants = rewrite._parse('["原问题", "变体", "变体"]', "原问题")

    assert variants == ["变体"]
