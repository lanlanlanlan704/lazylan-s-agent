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
    assert "低置信度" in low_res["notice"]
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
    monkeypatch.setattr(knowledge_service.store, "fts_ready", lambda: False)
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


def test_invalid_building_code_blocked_before_search(monkeypatch):
    """不在校区白名单内的 [A-Z]\\d 楼宇代码应在检索前直接判空，不影响合法代码与普通数字词。"""
    called: list[str] = []

    def fake_search_once(question, limit, role, department_id, target_year=None, user_grade=None, compare=False):
        called.append(question)
        return [{"doc_id": "doc-001", "title": "楼宇", "content": "C1 442", "score": 0.9}]

    monkeypatch.setattr(knowledge_service, "_search_once", fake_search_once)
    monkeypatch.setattr(knowledge_service.store, "fts_ready", lambda: False)

    assert knowledge_service.search("小和山校区 Z9 教学楼几点关门") == []
    assert knowledge_service.search("z9教学楼在哪") == []
    assert knowledge_service.search("A5-201 是什么实验室") == []
    assert called == []

    # 合法楼宇代码（C1、A3）与非楼宇词（GPT4）正常放行检索
    assert len(knowledge_service.search("C1 442 是什么实验室")) == 1
    assert len(knowledge_service.search("A3 是什么楼")) == 1
    assert len(knowledge_service.search("GPT4 怎么用")) == 1
    assert len(called) == 3

    # 工具层对非法楼名代码给出明确白名单提示
    res = registry.execute("search_knowledge", {"query": "Z9 教学楼几点关门"})
    assert res["total"] == 0
    assert "白名单" in res["notice"]
    assert "[[CITE:NONE]]" in res["notice"]


def test_resolve_turn_sources_blocks_explicit_low_confidence_and_refusal():
    """即使模型显式输出 [[CITE:K2]]，只要 K2 本身低置信或回答已拒答，代码层必须硬拦截。"""
    from app.agent.chat.citations import resolve_turn_sources

    candidates = {
        "K1": {"ref": "K1", "doc_id": "doc-001", "title": "强相关", "low_confidence": False},
        "K2": {"ref": "K2", "doc_id": "doc-003", "title": "低置信噪声", "low_confidence": True},
    }

    assert resolve_turn_sources(candidates, ["K2"], "大概在五楼。") == []
    assert [s["doc_id"] for s in resolve_turn_sources(candidates, ["K1", "K2"], "在 C1 442。")] == ["doc-001"]
    assert resolve_turn_sources(candidates, ["K1"], "知识库中没有相关信息，无法确定。") == []


def test_prompts_enforce_direct_answer_and_strict_low_confidence():
    from app.agent.chat import service as chat_service

    assert "不等于" in chat_service.SYSTEM_PROMPT
    assert "逐字核对" in knowledge_tools.KNOWLEDGE_TOOL_HINT
    assert "[[CITE:NONE]]" in knowledge_tools.KNOWLEDGE_TOOL_HINT
    assert "不算命中" in search_tools.SEARCH_TOOL_HINT or "不算回答" in search_tools.SEARCH_TOOL_HINT
    assert "[[CITE:NONE]]" in search_tools.SEARCH_TOOL_HINT
