"""上下文预算与压缩：估算、剪枝、缩容、检查点。

对应开发文档第 3 节（3.2 / 3.4 / 3.5）。
"""

import time

import pytest

from app.agent.chat import checkpoints, context_budget, store
from app.agent.chat.models import AgentChatRecord
from app.database import dispose_engines, get_session, init_db


@pytest.fixture(autouse=True)
def temp_db(monkeypatch, tmp_path):
    dispose_engines()
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "campus.db"))
    monkeypatch.setenv("CONTEXT_WINDOW_TOKENS", "1048576")
    monkeypatch.setenv("CONTEXT_COMPACT_RATIO", "0.75")
    monkeypatch.setenv("CONTEXT_COMPACT_MAX_TOKENS", "150000")
    init_db()
    yield
    dispose_engines()


def _session() -> str:
    return store.create_session("U-001", "预算测试")


def _record(session_id: str, index: int, size: int = 20) -> int:
    with get_session() as db:
        row = AgentChatRecord(
            session_id=session_id,
            user_id="U-001",
            username="小张",
            user_message=f"问题{index}",
            input="[]",
            output="回答" * size,
            created_at=time.time() + index,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id


def test_estimate_text_counts_chinese_higher_than_ascii():
    chinese = context_budget.estimate_text("实验室地址")
    ascii_text = context_budget.estimate_text("abcdefgh")

    assert chinese >= len("实验室地址")
    assert ascii_text <= chinese


def test_threshold_is_capped_by_absolute_max(monkeypatch):
    monkeypatch.setenv("CONTEXT_WINDOW_TOKENS", "2097152")
    monkeypatch.setenv("CONTEXT_COMPACT_MAX_TOKENS", "150000")

    assert context_budget.compact_threshold() == 150000


def test_threshold_follows_ratio_on_small_window(monkeypatch):
    monkeypatch.setenv("CONTEXT_WINDOW_TOKENS", "200000")
    monkeypatch.setenv("CONTEXT_COMPACT_RATIO", "0.75")
    monkeypatch.setenv("CONTEXT_COMPACT_MAX_TOKENS", "150000")

    assert context_budget.compact_threshold() == 150000


def test_ensure_alternation_inserts_synthetic_assistant():
    fixed = context_budget.ensure_alternation(
        [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "摘要"},
            {"role": "user", "content": "原文"},
        ]
    )

    assert [item["role"] for item in fixed] == ["system", "user", "assistant", "user"]


def test_prune_replaces_old_tool_output_and_keeps_pairing(monkeypatch):
    monkeypatch.setenv("CONTEXT_PRUNE_KEEP_TURNS", "1")
    monkeypatch.setenv("CONTEXT_PRUNE_MIN_CHARS", "10")
    messages = [
        {"role": "user", "content": "第一问"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]},
        {"role": "tool", "tool_call_id": "1", "content": "很长很长的工具输出" * 10},
        {"role": "assistant", "content": "第一答"},
        {"role": "user", "content": "第二问"},
        {"role": "assistant", "content": "第二答"},
    ]

    pruned = context_budget.prune_tool_outputs(messages)

    tool_msg = next(item for item in pruned if item["role"] == "tool")
    assert tool_msg["content"] == context_budget.PRUNE_PLACEHOLDER
    # 工具调用消息仍在，配对没有拆散
    assert any(item.get("tool_calls") for item in pruned)


def test_prune_keeps_recent_tool_output(monkeypatch):
    monkeypatch.setenv("CONTEXT_PRUNE_KEEP_TURNS", "5")
    messages = [
        {"role": "user", "content": "问"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]},
        {"role": "tool", "tool_call_id": "1", "content": "工具输出" * 100},
    ]

    pruned = context_budget.prune_tool_outputs(messages)

    assert "工具输出" in pruned[2]["content"]


def test_shrink_keeps_head_summary_and_recent_tail():
    messages = [
        {"role": "user", "content": context_budget.SUMMARY_MARK + " - cp-1]\n摘要正文"},
        {"role": "assistant", "content": context_budget.SYNTHETIC_ACK},
        {"role": "user", "content": "最初的目标" * 200},
        {"role": "assistant", "content": "最初回答" * 200},
        {"role": "user", "content": "中间的问答" * 200},
        {"role": "assistant", "content": "中间回答" * 200},
        {"role": "user", "content": "最近的问题"},
        {"role": "assistant", "content": "最近的回答"},
    ]

    shrunk = context_budget.shrink_compact_input(messages, budget=300, step=1.0)
    roles = [item["role"] for item in shrunk]

    assert shrunk[0]["content"].startswith(context_budget.SUMMARY_MARK)
    assert "最近的问题" in [item.get("content") for item in shrunk]
    # 角色交替合法
    for left, right in zip(roles, roles[1:]):
        assert not (left == "user" and right == "user")


def test_shrink_does_not_duplicate_first_turn_on_tiny_session():
    messages = [
        {"role": "user", "content": "只有一个问题" * 50},
        {"role": "assistant", "content": "只有一个回答" * 50},
    ]

    shrunk = context_budget.shrink_compact_input(messages, budget=10, step=1.0)
    texts = [item.get("content") for item in shrunk]

    assert texts.count(messages[0]["content"]) <= 1
    assert texts.count(messages[1]["content"]) <= 1


def test_checkpoint_is_append_only_and_monotonic():
    session_id = _session()
    first = checkpoints.save("U-001", session_id, "摘要一", 5, 1)

    assert first["checkpoint_id"].startswith("cp-")
    with pytest.raises(ValueError):
        checkpoints.save("U-002", session_id, "摘要二", 5, 1)

    second = checkpoints.save("U-002", session_id, "摘要二", 9, 1)
    assert second["end_message_id"] == 9
    # 最新生效的是后写入的一条
    assert checkpoints.latest(session_id)["summary"] == "摘要二"


def test_checkpoint_end_id_must_move_forward():
    session_id = _session()
    checkpoints.save("U-001", session_id, "摘要", 10, 1)

    with pytest.raises(ValueError):
        checkpoints.save("U-001", session_id, "重复", 8, 1)


def test_completed_records_after_checkpoint():
    session_id = _session()
    first = _record(session_id, 1)
    second = _record(session_id, 2)
    _record(session_id, 3)

    rows = store.completed_records_after(session_id, first)
    ids = [row["id"] for row in rows]

    assert second in ids
    assert first not in ids


def test_turn_helpers_split_and_truncate():
    session_id = _session()
    for index in range(4):
        _record(session_id, index)

    tail = store.session_records_tail(session_id, 2)
    head = store.session_records_head(session_id, 2)

    assert [row["user_message"] for row in tail] == ["问题2", "问题3"]
    assert [row["user_message"] for row in head] == ["问题0", "问题1"]


# ---------------------------------------------------------------- 摘要长度


def _valid_summary(extra: str = "") -> str:
    return (
        "## 核心目标\n- 完成汇报\n"
        "## 已确认约束与决策\n- 周四汇报\n"
        "## 已完成进度与关键锚点\n- 草稿在第 12 轮\n"
        "## 当前卡点与待办\n- 等用户确认" + extra
    )


def test_summary_soft_and_hard_limits_default(monkeypatch):
    from app.agent import config
    monkeypatch.delenv("CONTEXT_SUMMARY_SOFT_LIMIT", raising=False)
    monkeypatch.delenv("CONTEXT_SUMMARY_HARD_LIMIT", raising=False)

    assert config.context_summary_soft_limit() == 3000
    assert config.context_summary_hard_limit() == 6000


def test_summary_hard_limit_never_below_soft(monkeypatch):
    monkeypatch.setenv("CONTEXT_SUMMARY_SOFT_LIMIT", "4000")
    monkeypatch.setenv("CONTEXT_SUMMARY_HARD_LIMIT", "1000")
    from app.agent import config

    # 配置颠倒时以软建议为下限
    assert config.context_summary_hard_limit() == 4000


def test_validate_rejects_summary_over_hard_limit(monkeypatch):
    from app.agent import config
    monkeypatch.setenv("CONTEXT_SUMMARY_HARD_LIMIT", "6000")

    too_long = _valid_summary("x" * 7000)
    assert len(too_long) > config.context_summary_hard_limit()
    assert context_budget._validate_summary(too_long) is False


def test_validate_accepts_summary_under_hard_limit():
    assert context_budget._validate_summary(_valid_summary()) is True


def test_validate_still_requires_all_sections():
    missing = "## 核心目标\n- 只有目标"
    assert context_budget._validate_summary(missing) is False


def test_truncate_keeps_hard_limit_and_marks_cut(monkeypatch):
    monkeypatch.setenv("CONTEXT_SUMMARY_HARD_LIMIT", "6000")

    text = _valid_summary("x" * 9000)
    cut = context_budget._truncate_summary(text, 6000)

    assert len(cut) <= 6000
    assert cut.endswith("〔摘要已截断〕")


def test_truncate_noop_when_within_limit():
    text = _valid_summary()
    assert context_budget._truncate_summary(text, 6000) == text
