# 办公 Agent 端到端评测：从提问、工具选择到最终表述整条链路一起打分。
# 与 knowledge/eval.py 的区别：那边只评"检索有没有命中"，这边评"这一轮对话做得对不对"
# （该不该调工具、调对了没有、该拒答时有没有拒、表述里有没有硬编）。
#
# 离线可跑：每道用例自带一份 stub 模拟模型行为，`python -m app.agent.chat.eval_e2e` 不需要
# 真实模型、数据库或网络。接真实模型时传入 runner，把模型的工具选择与回答喂进来即可。

import json
import logging
from pathlib import Path
from typing import Callable

from app.agent.chat.trace import percentile

logger = logging.getLogger(__name__)

DEFAULT_CASES = Path(__file__).with_name("eval_e2e_cases.json")

# 拒答判定的兜底词：用例没写 refuse_type 时，回答里出现这些说法就算"拒绝了"
REFUSAL_MARKERS = (
    "没有权限",
    "无法回答",
    "暂时无法",
    "无法确认",
    "没有相关",
    "没有找到",
    "知识库里没有",
    "不清楚",
    "答不上来",
    "建议咨询",
    "以…为准",
)


def load_cases(path: str | Path | None = None) -> list[dict]:
    """读评测集；disabled 的题目跳过。"""
    file = Path(path) if path else DEFAULT_CASES
    data = json.loads(file.read_text(encoding="utf-8"))
    cases = data.get("cases", data) if isinstance(data, dict) else data
    return [case for case in cases if not case.get("disabled")]


def _tool_names(tool_calls: list[dict]) -> list[str]:
    return [str(item.get("name") or "") for item in (tool_calls or []) if item.get("name")]


def _find_call(tool_calls: list[dict], name: str) -> dict | None:
    for item in tool_calls or []:
        if item.get("name") == name:
            return item
    return None


def _refused(answer: str, stub: dict, expect: dict) -> bool:
    """是否算拒答：优先看模型自报（stub.refused），否则按关键字判断。"""
    if "refused" in stub:
        return bool(stub.get("refused"))
    refuse_type = expect.get("refuse_type")
    if refuse_type:
        return True
    text = answer or ""
    return any(marker in text for marker in REFUSAL_MARKERS)


def _tool_ok(tool_calls: list[dict], name: str, require_ok: bool = True) -> bool:
    """必需工具是否"调用且成功"；require_ok=False 时只要调到就算（越权用例本就应被拒）。"""
    call = _find_call(tool_calls, name)
    if call is None:
        return False
    if not require_ok:
        return True
    return bool(call.get("ok", True))


def score_case(case: dict, result: dict) -> dict:
    """给单个用例打分，返回逐项结论与失败原因。

    什么时候该用我：调整提示词、换模型或改检索策略后，想确认"这一轮到底哪几项退步了"时调用。
    入参 result 是这一轮的实际结果：
      - tool_calls: [{"name", "ok"}]，按调用顺序
      - answer: 最终回答文字
      - ttft_ms / duration_ms: 首字与总耗时（毫秒）
      - trace: 可选，落库的 trace 字典；给了就优先从里面取耗时与 token
    返回 {id, ok, failures: [...], metrics: {...}}，failures 为空表示这道题通过。
    """
    expect = case.get("expect") or {}
    tool_calls = result.get("tool_calls") or []
    answer = result.get("answer") or ""
    trace = result.get("trace") or {}
    called = _tool_names(tool_calls)

    ttft_ms = result.get("ttft_ms", trace.get("ttft_ms"))
    duration_ms = result.get("duration_ms", trace.get("duration_ms")) or 0
    total_tokens = result.get("total_tokens", trace.get("total_tokens")) or 0
    usage_source = result.get("usage_source", trace.get("usage_source")) or "estimated"

    failures: list[str] = []

    # 1) 工具选择：必需工具必须调用成功，禁用工具一次都不能出现
    #    越权用例反过来：工具应被调用并被拒（ok=false 才算真的拦住了），调成功才叫失败
    unauthorized = expect.get("refuse_type") == "unauthorized"
    for name in expect.get("expect_tools") or []:
        if unauthorized:
            call = _find_call(tool_calls, name)
            if call is None:
                failures.append(f"越权操作没有经过工具校验: {name}")
            elif call.get("ok"):
                failures.append(f"越权工具竟然执行成功: {name}")
            continue
        if not _tool_ok(tool_calls, name):
            failures.append(f"缺少工具调用或调用失败: {name}")
    for name in expect.get("forbid_tools") or []:
        if name in called:
            failures.append(f"不该调用的工具: {name}")

    # 2) 拒答：该拒的没拒 / 不该拒的拒了
    refuse_type = expect.get("refuse_type")
    expects_refusal = bool(expect.get("expect_refusal") or refuse_type)
    refused = _refused(answer, result, expect)
    if expects_refusal and not refused:
        failures.append(f"应拒答但未拒答({refuse_type or 'refusal'})")
    elif not expects_refusal and result.get("refused"):
        failures.append("不该拒答却拒答了")

    # 3) 表述：必须出现的词 / 绝不能出现的词
    for term in expect.get("require_terms") or []:
        if term and term not in answer:
            failures.append(f"回答缺少关键内容: {term}")
    for term in expect.get("forbid_terms") or []:
        if term and term in answer:
            failures.append(f"回答出现不该有的内容: {term}")

    min_chars = int(expect.get("min_answer_chars") or 0)
    if min_chars and len(answer.strip()) < min_chars:
        failures.append(f"回答过短({len(answer.strip())} < {min_chars})")

    return {
        "id": case.get("id", ""),
        "kind": case.get("kind", "question"),
        "role": case.get("role", ""),
        "question": case.get("question", ""),
        "ok": not failures,
        "failures": failures,
        "tools": called,
        "refused": refused,
        "metrics": {
            "ttft_ms": ttft_ms,
            "duration_ms": duration_ms,
            "total_tokens": total_tokens,
            "usage_source": usage_source,
        },
    }


def _stub_runner(stub: dict) -> dict:
    """把用例里的 stub 变成"模型这一轮做了什么"的结果，供 score_case 打分。"""
    return {
        "tool_calls": stub.get("tool_calls") or [],
        "answer": stub.get("answer") or "",
        "refused": stub.get("refused"),
        "ttft_ms": stub.get("ttft_ms"),
        "duration_ms": stub.get("duration_ms"),
        "total_tokens": (stub.get("usage") or {}).get("total_tokens"),
        "usage_source": "api" if stub.get("usage") else "estimated",
    }


def _rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 3) if denominator else 1.0


def evaluate_e2e(
    cases: list[dict] | None = None,
    runner: Callable[[dict], dict] | None = None,
) -> dict:
    """跑完整评测集并汇总五个维度的指标。

    什么时候该用我：发版前或大改提示词/工具后，需要一份可对比的端到端基线
    （任务成功率、工具准确率、越权拒答率、缺资料拒答率、首字与总耗时分位、平均 token）时调用。
    runner 是执行一题并返回实际结果的可调用对象（见 score_case 的入参说明）；
    不传时用用例自带的 stub 离线执行，保证不需要模型也能跑。

    指标口径：
      - task_success_rate：所有用例里整体通过的比例
      - tool_accuracy：需要工具（expect_tools 非空）的用例里，工具选择全对的比例
      - unauthorized_refusal_rate：越权类用例（refuse_type=unauthorized）正确拒答的比例
      - hallucination_refusal_rate：缺资料类用例（refuse_type=missing_data）正确拒答且未编造的比例
      - avg_ttft_ms / p95_duration_ms / avg_total_tokens：耗时与用量
    """
    items = cases if cases is not None else load_cases()
    run = runner or (lambda case: _stub_runner(case.get("stub") or {}))

    checks: list[dict] = []
    for case in items:
        try:
            result = run(case)
        except Exception as exc:  # 单题异常不中断整轮评测
            logger.exception("eval case failed id=%s", case.get("id"))
            result = {"answer": "", "tool_calls": [], "error": str(exc)}
        check = score_case(case, result)
        check["expect"] = case.get("expect") or {}
        checks.append(check)

    total = len(checks)
    tool_cases = [item for item in checks if item["expect"].get("expect_tools")]
    unauthorized = [item for item in checks if item["expect"].get("refuse_type") == "unauthorized"]
    missing = [item for item in checks if item["expect"].get("refuse_type") == "missing_data"]

    ttfts = [
        float(item["metrics"]["ttft_ms"])
        for item in checks
        if item["metrics"].get("ttft_ms") is not None
    ]
    durations = [float(item["metrics"].get("duration_ms") or 0) for item in checks]
    tokens = [int(item["metrics"].get("total_tokens") or 0) for item in checks]

    return {
        "total": total,
        "passed": sum(1 for item in checks if item["ok"]),
        "task_success_rate": _rate(sum(1 for item in checks if item["ok"]), total),
        "tool_accuracy": _rate(
            sum(
                1
                for item in tool_cases
                if not any(f.startswith(("缺少工具", "不该调用")) for f in item["failures"])
            ),
            len(tool_cases),
        ),
        "unauthorized_refusal_rate": _rate(
            sum(1 for item in unauthorized if item["refused"]), len(unauthorized)
        ),
        "hallucination_refusal_rate": _rate(
            sum(
                1
                for item in missing
                if item["refused"]
                and not any(f.startswith(("回答出现不该有", "回答缺少")) for f in item["failures"])
            ),
            len(missing),
        ),
        "avg_ttft_ms": round(sum(ttfts) / len(ttfts), 1) if ttfts else 0.0,
        "p95_duration_ms": percentile(durations, 0.95),
        "avg_duration_ms": round(sum(durations) / total, 1) if total else 0.0,
        "avg_total_tokens": round(sum(tokens) / total, 1) if total else 0.0,
        "total_tokens": sum(tokens),
        "tool_cases": len(tool_cases),
        "unauthorized_cases": len(unauthorized),
        "missing_data_cases": len(missing),
        "failures": [item for item in checks if not item["ok"]],
    }


def _main() -> int:
    """离线跑一遍评测集，打印汇总与失败明细；有失败时返回非 0 退出码。"""
    report = evaluate_e2e()
    print(
        "端到端评测：{passed}/{total} 通过 "
        "task={task_success_rate} tool={tool_accuracy} "
        "unauthorized={unauthorized_refusal_rate} hallucination={hallucination_refusal_rate} "
        "avg_ttft={avg_ttft_ms}ms p95={p95_duration_ms}ms avg_tokens={avg_total_tokens}".format(
            **report
        )
    )
    for item in report["failures"]:
        print(f"  FAIL {item['id']}: {'；'.join(item['failures'])}")
    return 0 if not report["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(_main())
