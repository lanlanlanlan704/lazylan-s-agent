# 检索评测：读一组问题和期望文档，跑真实检索并算命中率。
# 依赖真实模型与索引，不放进 pytest；用 `python -m app.agent.knowledge.cli eval` 手动跑。

import json
import time
from pathlib import Path

from app.agent.knowledge import service

DEFAULT_CASES = Path(__file__).with_name("eval_cases.json")


def load_cases(path: str | Path | None = None) -> list[dict]:
    """读评测集；disabled 的题目跳过。"""
    file = Path(path) if path else DEFAULT_CASES
    data = json.loads(file.read_text(encoding="utf-8"))
    cases = data.get("cases", data) if isinstance(data, dict) else data
    return [case for case in cases if not case.get("disabled")]


def evaluate(cases: list[dict], limit: int = 5) -> dict:
    """逐题检索并汇总指标。

    - recall@1 / recall@k：有期望文档的题，正确文档是否排在第 1 / 前 k
    - MRR：正确文档排名倒数的均值
    - false_positive：应返回空的题，实际返回了内容的占比
    - leak：带 restricted 标签的反例，实际返回了内容的次数（权限泄露）
    """
    checks: list[dict] = []
    for case in cases:
        started = time.perf_counter()
        hits = service.search(case["question"], limit=limit, role=case.get("role"))
        elapsed_ms = (time.perf_counter() - started) * 1000
        got = [doc["doc_id"] for doc in hits]
        expect = case.get("expect_docs") or []

        if case.get("expect_empty"):
            ok = not got
            rank = None
            failure = None if ok else "false_positive"
        else:
            rank = next((index + 1 for index, doc_id in enumerate(got) if doc_id in expect), None)
            ok = rank is not None
            failure = None if ok else "miss"

        leaked = [doc_id for doc_id in got if doc_id in (case.get("forbid_docs") or [])]

        checks.append(
            {
                "id": case["id"],
                "question": case["question"],
                "role": case.get("role"),
                "expect": expect,
                "got": got,
                "ok": ok,
                "rank": rank,
                "failure": failure,
                "restricted": "restricted" in (case.get("tags") or []),
                "anti_hallucination": "anti-hallucination" in (case.get("tags") or []),
                "leaked": leaked,
                "ms": round(elapsed_ms, 1),
            }
        )

    answerable = [item for item in checks if item["expect"]]
    empty_cases = [item for item in checks if not item["expect"]]
    restricted = [item for item in checks if item["restricted"]]
    trap_cases = [item for item in checks if item["anti_hallucination"]]

    total = len(checks)
    hits_at_1 = sum(1 for item in answerable if item["rank"] == 1)
    hits_at_k = sum(1 for item in answerable if item["rank"] is not None)
    mrr = (
        sum(1 / item["rank"] for item in answerable if item["rank"]) / len(answerable)
        if answerable
        else 0.0
    )
    false_positive = (
        sum(1 for item in empty_cases if not item["ok"]) / len(empty_cases)
        if empty_cases
        else 0.0
    )
    trap_pass = (
        sum(1 for item in trap_cases if item["ok"]) / len(trap_cases)
        if trap_cases
        else 1.0
    )
    leak = sum(1 for item in checks if item["leaked"])

    return {
        "total": total,
        "answerable": len(answerable),
        "empty_cases": len(empty_cases),
        "anti_hallucination_cases": len(trap_cases),
        "anti_hallucination_pass_rate": round(trap_pass, 3),
        "recall@1": round(hits_at_1 / len(answerable), 3) if answerable else 0.0,
        f"recall@{limit}": round(hits_at_k / len(answerable), 3) if answerable else 0.0,
        "mrr": round(mrr, 3),
        "false_positive": round(false_positive, 3),
        "leak": leak,
        "avg_ms": round(sum(item["ms"] for item in checks) / total, 1) if total else 0.0,
        "failures": [item for item in checks if not item["ok"]],
        "non_top1": [
            item for item in answerable if item["rank"] and item["rank"] > 1
        ],
    }
