# 评测脚本测试：用替身检索验证指标计算，不依赖真实模型。

import json

from app.agent.knowledge import eval as eval_mod
from app.agent.knowledge import service


def _patch_search(monkeypatch, table):
    def fake_search(question, limit=None, role=None):
        return table.get(question, [])

    monkeypatch.setattr(service, "search", fake_search)


def test_evaluate_metrics(monkeypatch):
    _patch_search(
        monkeypatch,
        {
            "q1": [{"doc_id": "d1"}],
            "q2": [],
            "q3": [{"doc_id": "d2"}],
        },
    )
    cases = [
        {"id": "hit", "question": "q1", "expect_docs": ["d1"]},
        {"id": "empty", "question": "q2", "expect_docs": [], "expect_empty": True},
        {"id": "miss", "question": "q3", "expect_docs": ["d1"]},
    ]

    result = eval_mod.evaluate(cases, limit=5)

    assert result["total"] == 3
    assert result["answerable"] == 2
    assert result["recall@1"] == 0.5
    assert result["recall@5"] == 0.5
    assert result["mrr"] == 0.5
    assert result["false_positive"] == 0.0
    assert result["leak"] == 0
    assert [item["id"] for item in result["failures"]] == ["miss"]


def test_evaluate_flags_false_positive_and_leak(monkeypatch):
    _patch_search(
        monkeypatch,
        {
            "food": [{"doc_id": "doc-001"}],
            "dorm": [{"doc_id": "doc-004"}],
        },
    )
    cases = [
        {
            "id": "negative",
            "question": "food",
            "role": "student",
            "expect_docs": [],
            "expect_empty": True,
            "tags": ["negative"],
        },
        {
            "id": "restricted",
            "question": "dorm",
            "role": "visitor",
            "expect_docs": [],
            "expect_empty": True,
            "forbid_docs": ["doc-004"],
            "tags": ["restricted", "negative"],
        },
    ]

    result = eval_mod.evaluate(cases)

    assert result["false_positive"] == 1.0
    assert result["leak"] == 1


def test_restricted_case_returning_unrelated_doc_is_not_a_leak(monkeypatch):
    _patch_search(monkeypatch, {"dorm": [{"doc_id": "doc-001"}]})
    cases = [
        {
            "id": "restricted",
            "question": "dorm",
            "role": "visitor",
            "expect_docs": [],
            "expect_empty": True,
            "forbid_docs": ["doc-004"],
            "tags": ["restricted", "negative"],
        }
    ]

    result = eval_mod.evaluate(cases)

    assert result["false_positive"] == 1.0
    assert result["leak"] == 0


def test_load_cases_skips_disabled(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text(
        json.dumps(
            {
                "cases": [
                    {"id": "a", "question": "q"},
                    {"id": "b", "question": "q", "disabled": True},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    cases = eval_mod.load_cases(path)

    assert [case["id"] for case in cases] == ["a"]


def test_default_eval_cases_include_anti_hallucination_traps_and_score_pass_rate(monkeypatch):
    cases = eval_mod.load_cases()
    traps = [c for c in cases if "anti-hallucination" in (c.get("tags") or [])]
    assert len(traps) >= 5
    assert all(c.get("expect_empty") is True for c in traps)

    _patch_search(monkeypatch, {traps[0]["question"]: [{"doc_id": "doc-001"}]})
    summary = eval_mod.evaluate(traps)
    assert summary["anti_hallucination_cases"] == len(traps)
    assert summary["anti_hallucination_pass_rate"] == round((len(traps) - 1) / len(traps), 3)
