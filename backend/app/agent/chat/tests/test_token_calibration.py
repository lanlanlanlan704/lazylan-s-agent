# Token 校准与真实口径用量测试。
# 覆盖：工具定义计入估算、按模型的校准系数（平滑 / 上下限 / 按 trace 回算）、
# 上下文用量以最近一轮真实 prompt 为锚点并按比例换算明细、无真值时的估算兜底。

import json
import time

import pytest

from app.agent.chat import context_budget, store, token_calibration
from app.agent.chat import usage as usage_service
from app.database import dispose_engines, get_session, init_db
from app.agent.chat.models import AgentChatRecord

STUDENT = {"user_id": "u-003", "username": "2026001001", "role": "student"}


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    dispose_engines()
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("CONTEXT_WINDOW_TOKENS", "1048576")
    monkeypatch.setenv("CONTEXT_COMPACT_RATIO", "0.75")
    monkeypatch.setenv("CONTEXT_COMPACT_MAX_TOKENS", "150000")
    monkeypatch.setenv("LLM_MODEL", "calibration-test-model")
    init_db()
    token_calibration.reset_for_tests()
    usage_service.reset_for_tests()
    yield
    token_calibration.reset_for_tests()
    usage_service.reset_for_tests()
    dispose_engines()


def _tool_spec(name: str = "search_knowledge") -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": "在本地知识库里检索校园信息。",
            "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
        },
    }


def _seed(session_id: str, question: str, answer: str | None, trace: dict | None = None) -> int:
    with get_session() as db:
        row = AgentChatRecord(
            session_id=session_id,
            user_id="u-003",
            username="2026001001",
            user_message=question,
            input=json.dumps([{"role": "system", "content": "你是助手"}], ensure_ascii=False),
            output=answer,
            trace_json=json.dumps(trace, ensure_ascii=False) if trace else None,
            created_at=time.time(),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id


# ---------------------------------------------------------------- 工具计入估算


def test_estimate_tools_counts_schema_definition():
    spec = _tool_spec()
    assert context_budget.estimate_tools(None) == 0
    assert context_budget.estimate_tools([]) == 0
    assert context_budget.estimate_tools([spec]) > 0


def test_estimate_request_includes_tools():
    messages = [{"role": "user", "content": "AVR 实验室在哪"}]
    without = context_budget.estimate_request(messages)
    with_tools = context_budget.estimate_request(messages, [_tool_spec()])

    assert with_tools > without
    assert with_tools == without + context_budget.estimate_tools([_tool_spec()])


def test_is_over_budget_counts_tools(monkeypatch):
    """消息本身没超线、加上工具定义后就超线，应判定为超预算。"""
    monkeypatch.setenv("CONTEXT_COMPACT_MAX_TOKENS", "800")
    messages = [{"role": "user", "content": "问题" * 300}]

    assert context_budget.is_over_budget(messages) is False
    spec = _tool_spec()
    spec["function"]["description"] = "检索" * 300
    assert context_budget.is_over_budget(messages, [spec]) is True


# ---------------------------------------------------------------- 校准系数


def test_factor_defaults_to_one_without_samples():
    assert token_calibration.factor("unknown-model") == 1.0
    assert token_calibration.samples("unknown-model") == 0


def test_record_updates_factor_and_smooths():
    model = "smooth-model"
    # 第一个样本直接采用
    token_calibration.record(model, 1000, 1300)
    assert token_calibration.factor(model) == pytest.approx(1.3)
    assert token_calibration.samples(model) == 1

    # 第二个样本按 SMOOTH 平滑：1.3 + (1.6 - 1.3) * 0.3 = 1.39
    token_calibration.record(model, 1000, 1600)
    assert token_calibration.factor(model) == pytest.approx(1.39)
    assert token_calibration.samples(model) == 2


def test_record_ignores_tiny_or_invalid_samples():
    model = "tiny-model"
    assert token_calibration.record(model, 10, 100) is None
    assert token_calibration.record(model, 1000, 0) is None
    assert token_calibration.samples(model) == 0


def test_record_clamps_extreme_ratios():
    model = "clamp-model"
    token_calibration.record(model, 1000, 100000)
    assert token_calibration.factor(model) == token_calibration.MAX_FACTOR

    token_calibration.reset_for_tests()
    token_calibration.record(model, 1000, 1)
    assert token_calibration.factor(model) == token_calibration.MIN_FACTOR


def test_factor_seeded_from_persisted_traces():
    """重启后没有进程内样本：从最近的真实 trace 回算某个模型的系数。"""
    session_id = store.create_session("u-003", "回算")
    trace_data = {
        "usage_source": "api",
        "model": "seed-model",
        "prompt_estimate_tokens": 1000,
        "prompt_tokens": 1250,
        "first_prompt_tokens": 1250,
        "total_tokens": 1300,
    }
    _seed(session_id, "问题", "回答", trace_data)

    assert token_calibration.samples("seed-model") == 1
    assert token_calibration.factor("seed-model") == pytest.approx(1.25)
    # 其它模型不受影响
    assert token_calibration.factor("other-model") == 1.0


def test_calibrate_applies_factor():
    token_calibration.record("cal-model", 1000, 1500)
    assert token_calibration.calibrate(2000, "cal-model") == 3000
    assert token_calibration.calibrate(0, "cal-model") == 0
    # 没有样本时原样返回
    assert token_calibration.calibrate(2000, "no-sample-model") == 2000


# ---------------------------------------------------------------- 用量面板锚定真值


def test_usage_anchors_on_real_prompt_and_scales_breakdown():
    session_id = store.create_session("u-003", "锚点")
    # 同一份内容先用 1:1 的锚点量一遍，再把同一轮 trace 换成 2 倍锚点
    record_id = _seed(
        session_id,
        "问题",
        "回答" * 20,
        {"usage_source": "api", "prompt_estimate_tokens": 1000, "first_prompt_tokens": 1000},
    )
    baseline = usage_service.usage(session_id)
    assert baseline["estimated"] is False

    store.set_output(
        record_id,
        "回答" * 20,
        trace={
            "usage_source": "api",
            "model": "calibration-test-model",
            "prompt_tokens": 2000,
            "first_prompt_tokens": 2000,
            "completion_tokens": 50,
            "total_tokens": 2050,
            "prompt_estimate_tokens": 1000,
            "tools_estimate_tokens": 0,
        },
    )
    usage_service.reset_for_tests()
    data = usage_service.usage(session_id)

    assert data["estimated"] is False
    assert data["used_tokens"] == sum(data["breakdown"].values())
    # 内容没变、锚点从 1.0 变成 2.0：整体用量应翻倍（容差留给四舍五入）
    assert data["used_tokens"] == pytest.approx(baseline["used_tokens"] * 2, rel=0.05)


def test_usage_falls_back_to_estimated_without_real_prompt():
    session_id = store.create_session("u-003", "无真值")
    _seed(session_id, "问题", "回答")

    data = usage_service.usage(session_id)

    assert data["estimated"] is True
    assert data["used_tokens"] == sum(data["breakdown"].values())
    assert data["used_tokens"] > 0


def test_usage_estimated_fallback_uses_model_factor():
    session_id = store.create_session("u-003", "系数兜底")
    _seed(session_id, "问题", "回答")
    baseline = usage_service.usage(session_id)["used_tokens"]

    # 给当前模型一个 1.5 倍系数：估算值随之抬升
    usage_service.reset_for_tests()
    token_calibration.record("calibration-test-model", 1000, 1500)
    bumped = usage_service.usage(session_id)["used_tokens"]

    assert bumped > baseline
    assert bumped == pytest.approx(baseline * 1.5, rel=0.05)


def test_usage_keeps_sum_consistent_after_scaling():
    session_id = store.create_session("u-003", "取整")
    _seed(
        session_id,
        "问题",
        "回答" * 7,
        {
            "usage_source": "api",
            "model": "calibration-test-model",
            "prompt_tokens": 3333,
            "first_prompt_tokens": 3333,
            "prompt_estimate_tokens": 1111,
            "tools_estimate_tokens": 100,
            "hints_estimate_tokens": 40,
        },
    )

    data = usage_service.usage(session_id)

    assert data["used_tokens"] == sum(data["breakdown"].values())
    assert set(data["breakdown"]) == {"summary", "history", "system_and_tools"}


def test_usage_adds_tools_and_hints_to_system_part():
    """工具定义与工具提示不在落库快照里：要补进"系统与工具"一段，否则总量永远偏小。"""
    session_id = store.create_session("u-003", "工具开销")
    _seed(session_id, "问题", "回答", {"usage_source": "api", "prompt_estimate_tokens": 1000})

    baseline = usage_service.usage(session_id)["breakdown"]["system_and_tools"]

    record = store.latest_record(session_id)
    store.set_output(
        record["id"],
        "回答",
        trace={
            "usage_source": "api",
            "model": "calibration-test-model",
            "first_prompt_tokens": 1000,
            "prompt_tokens": 1000,
            "prompt_estimate_tokens": 1000,
            "tools_estimate_tokens": 300,
            "hints_estimate_tokens": 100,
        },
    )
    usage_service.reset_for_tests()
    with_tools = usage_service.usage(session_id)["breakdown"]["system_and_tools"]

    assert with_tools > baseline
    assert with_tools - baseline >= 350


def test_usage_ignores_estimated_turns_as_anchor():
    """最近一轮是估算口径时不能拿它当真值锚点，但工具开销仍要计入。"""
    session_id = store.create_session("u-003", "估算轮")
    _seed(
        session_id,
        "问题",
        "回答",
        {
            "usage_source": "api",
            "prompt_tokens": 1000,
            "first_prompt_tokens": 1000,
            "prompt_estimate_tokens": 1000,
        },
    )
    baseline = usage_service.usage(session_id)["breakdown"]["system_and_tools"]

    record = store.latest_record(session_id)
    store.set_output(
        record["id"],
        "回答",
        trace={
            "usage_source": "estimated",
            "prompt_tokens": 5000,
            "prompt_estimate_tokens": 1000,
            "tools_estimate_tokens": 300,
        },
    )
    usage_service.reset_for_tests()
    data = usage_service.usage(session_id)

    assert data["estimated"] is True
    assert data["breakdown"]["system_and_tools"] > baseline


def test_estimate_tools_handles_unserializable():
    """工具定义里有不可序列化对象时不应抛异常，避免估算把整轮拖垮。"""

    class Weird:
        def __repr__(self):
            return "<weird>"

    assert context_budget.estimate_tools([{"fn": Weird()}]) >= 0
