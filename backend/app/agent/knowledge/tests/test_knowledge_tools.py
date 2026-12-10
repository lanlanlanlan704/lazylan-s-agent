# 知识库检索工具测试：权限透传、强首位相对裁剪、同轮多跳去重与来源登记。

import pytest

from app.agent.documents import registry
from app.agent.knowledge import tools as knowledge_tools


@pytest.fixture(autouse=True)
def clean_turn_sources():
    registry.reset_turn_sources()
    registry.set_current_user("")
    registry.set_current_username("")
    registry.set_current_role("")
    yield
    registry.reset_turn_sources()
    registry.set_current_user("")
    registry.set_current_username("")
    registry.set_current_role("")


def test_search_knowledge_passes_role_and_registers_sources(monkeypatch):
    captured = {}

    def fake_search(query, limit=None, role=None, department_id=None, user_grade=None):
        captured["query"] = query
        captured["role"] = role
        return [
            {
                "doc_id": "doc-001",
                "title": "小和山校区楼宇代码与实验室信息",
                "content": "ABB 机器人实验室位于 C1 教学楼 442 房间。",
                "score": 0.91,
                "low_confidence": False,
                "citations": [{"section": "实验室", "score": 0.91}],
            }
        ]

    monkeypatch.setattr(knowledge_tools.knowledge_service, "search", fake_search)
    registry.set_current_role("student")

    res = registry.execute("search_knowledge", {"query": "ABB 机器人实验室在哪"})

    assert res["ok"] is True
    assert captured["role"] == "student"
    assert res["total"] == 1
    assert res["results"][0]["ref"] == "K1"
    assert "442" in res["results"][0]["content"]

    tracked = registry.turn_sources()
    assert "K1" in tracked
    assert tracked["K1"]["doc_id"] == "doc-001"
    assert tracked["K1"]["section"] == "实验室"


def test_search_knowledge_drops_weak_trailing_doc(monkeypatch):
    """第一名高分命中时，不为了凑条数而保留明显低分的凑数文档。"""

    def fake_search(query, limit=None, role=None, department_id=None, user_grade=None):
        return [
            {"doc_id": "doc-1", "title": "强相关", "content": "A", "score": 0.88, "low_confidence": False},
            {"doc_id": "doc-2", "title": "低分凑数", "content": "B", "score": 0.03, "low_confidence": False},
        ]

    monkeypatch.setattr(knowledge_tools.knowledge_service, "search", fake_search)
    res = registry.execute("search_knowledge", {"query": "图书馆开放时间"})

    assert res["ok"] is True
    assert [item["doc_id"] for item in res["results"]] == ["doc-1"]
    assert list(registry.turn_sources().keys()) == ["K1"]


def test_search_knowledge_keeps_multiple_versions_for_compare_question(monkeypatch):
    def fake_search(query, limit=None, role=None, department_id=None, user_grade=None):
        return [
            {"doc_id": "v2024", "title": "培养方案", "content": "2024", "score": 0.85},
            {"doc_id": "v2026", "title": "培养方案", "content": "2026", "score": 0.22},
        ]

    monkeypatch.setattr(knowledge_tools.knowledge_service, "search", fake_search)
    res = registry.execute("search_knowledge", {"query": "2024版和2026版培养方案有什么区别"})

    assert res["ok"] is True
    assert [item["doc_id"] for item in res["results"]] == ["v2024", "v2026"]


def test_search_knowledge_deduplicates_refs_across_hops(monkeypatch):
    def fake_search(query, limit=None, role=None, department_id=None, user_grade=None):
        return [
            {"doc_id": "doc-001", "title": "楼宇代码", "content": "C1 442", "score": 0.9},
        ]

    monkeypatch.setattr(knowledge_tools.knowledge_service, "search", fake_search)
    r1 = registry.execute("search_knowledge", {"query": "ABB 实验室"})
    r2 = registry.execute("search_knowledge", {"query": "C1 442"})

    assert r1["results"][0]["ref"] == "K1"
    assert r2["results"][0]["ref"] == "K1"
    assert len(registry.turn_sources()) == 1
