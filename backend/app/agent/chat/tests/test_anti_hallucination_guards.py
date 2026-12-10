# 抗幻觉第一阶段测试：工具空/低置信提示、重排空回退改写、场景温度可配。

import asyncio

from app.agent import config, llm
from app.agent.documents import loop, registry
from app.agent.knowledge import reranker, rewrite, service as knowledge_service
from app.agent.knowledge import tools as knowledge_tools
from app.agent.search import relevance
from app.agent.search import service as search_service
from app.agent.search import tools as search_tools


def test_knowledge_tool_empty_and_low_confidence_include_notice(monkeypatch):
    registry.reset_turn_sources()

    monkeypatch.setattr(knowledge_tools.knowledge_service, "search", lambda *a, **kw: [])
    empty_res = registry.execute("search_knowledge", {"query": "不存在的房间"})
    assert empty_res["ok"] is True
    assert empty_res["total"] == 0
    assert "严禁猜测或编造" in empty_res["notice"]
    assert "[[CITE:NONE]]" in empty_res["notice"]

    monkeypatch.setattr(
        knowledge_tools.knowledge_service,
        "search",
        lambda *a, **kw: [
            {
                "doc_id": "doc-low",
                "title": "弱相关文件",
                "content": "与问题关系不大",
                "score": 0.03,
                "low_confidence": True,
            }
        ],
    )
    low_res = registry.execute("search_knowledge", {"query": "模糊查询"})
    assert low_res["ok"] is True
    assert "置信度较低" in low_res["notice"]
    assert "C1" not in registry.turn_evidence()  # 前缀应为 K1
    assert "弱相关文件" in registry.turn_evidence()["K1"]


def test_search_tool_empty_includes_notice(monkeypatch):
    registry.reset_turn_sources()
    monkeypatch.setattr(search_service, "is_enabled", lambda: True)

    async def fake_web(q1, q2):
        return [{"title": "其他大学通知", "url": "https://other.edu", "summary": "无关"}]

    monkeypatch.setattr(search_service, "search_web", fake_web)
    monkeypatch.setattr(relevance, "filter_results", lambda raw, q: [])

    res = registry.execute("search_web", {"query": "浙江科技大学 食堂价目表"})
    assert res["ok"] is True
    assert res["total"] == 0
    assert "不要引用其它学校" in res["notice"]


def test_rerank_empty_triggers_vector_rewrite_fallback(monkeypatch):
    """第一轮命中弱候选被 rerank 全部淘汰时，触发向量改写兜底而不必等两路全空。"""
    calls: list[str] = []

    def fake_search_once(question, limit, role, department_id, target_year=None, user_grade=None, compare=False):
        calls.append(question)
        if question == "原问题":
            return [{"doc_id": "noise", "title": "噪声", "content": "无关内容"}]
        if question == "改写后":
            return [{"doc_id": "good", "title": "好文档", "content": "命中正文"}]
        return []

    monkeypatch.setattr(knowledge_service, "_search_once", fake_search_once)
    monkeypatch.setattr(reranker, "enabled", lambda: True)

    def fake_score_pairs(query, texts):
        return [0.002 if "无关内容" in t else 0.85 for t in texts]

    monkeypatch.setattr(reranker, "score_pairs", fake_score_pairs)
    monkeypatch.setattr(rewrite, "enabled", lambda: True)
    monkeypatch.setattr(rewrite, "rewrite_question", lambda q: ["改写后"])
    monkeypatch.setenv("RERANK_MIN_SCORE", "0.01")

    docs = knowledge_service.search("原问题")
    assert [d["doc_id"] for d in docs] == ["good"]
    assert calls == ["原问题", "改写后"]


def test_low_confidence_default_above_rerank_min_score(monkeypatch):
    monkeypatch.delenv("KNOWLEDGE_LOW_CONFIDENCE_SCORE", raising=False)
    monkeypatch.delenv("RERANK_MIN_SCORE", raising=False)
    assert config.knowledge_low_confidence_score() > config.rerank_min_score()


def test_temperature_configurable_and_loop_override(monkeypatch):
    monkeypatch.setenv("LLM_TEMPERATURE", "0.35")
    monkeypatch.setenv("LLM_FACT_TEMPERATURE", "0.05")
    assert config.llm_temperature() == 0.35
    assert config.llm_fact_temperature() == 0.05

    default_payload = loop._payload([{"role": "user", "content": "hi"}], [], False)
    fact_payload = loop._payload(
        [{"role": "user", "content": "hi"}],
        [],
        False,
        temperature=config.llm_fact_temperature(),
    )
    assert default_payload["temperature"] == 0.35
    assert fact_payload["temperature"] == 0.05
