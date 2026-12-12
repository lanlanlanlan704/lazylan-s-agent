"""提示词版本头测试：模型看到的「知识库内容」段必须带版本、年级与生效窗口。"""

import pytest

from app.agent.chat import service as chat_service
from app.agent.knowledge import versions


def _doc(**overrides) -> dict:
    base = {
        "doc_id": "file-plan-1",
        "doc_group_id": "grp-plan",
        "title": "电子信息培养方案",
        "content": "总学分不低于 160 分。",
        "version_label": "2024级",
        "applicable_grades": ["2024"],
        "effective_from": "2024-09-01",
        "effective_to": "2028-06-30",
        "lifecycle_status": "published",
    }
    base.update(overrides)
    return base


def test_knowledge_entry_includes_version_header():
    entry = chat_service._knowledge_entry(_doc())

    assert "版本:2024级" in entry
    assert "适用:2024级" in entry
    assert "2024-09-01~2028-06-30" in entry
    assert "总学分不低于 160 分" in entry


def test_knowledge_entry_plain_for_builtin_docs():
    """内置资料没有版本字段，不加版本头；正文仍被不可信边界包裹后原样保留。"""
    entry = chat_service._knowledge_entry(
        {"doc_id": "doc-001", "title": "小和山校区楼宇代码", "content": "C1 442。"}
    )

    assert entry.startswith("【小和山校区楼宇代码】<<<UNTRUSTED_DATA")
    assert entry.endswith("<<<END_UNTRUSTED_DATA>>>")
    assert "C1 442。" in entry
    assert "版本:" not in entry


def test_build_messages_shows_versions_side_by_side():
    """对比问法：两段同标题内容必须带各自的版本头，模型才分得清。"""
    docs = [
        _doc(content="总学分不低于 160 分。"),
        _doc(
            doc_id="file-plan-2",
            version_label="2026级",
            applicable_grades=["2026"],
            effective_from="2026-09-01",
            content="总学分不低于 168 分。",
        ),
    ]

    messages = chat_service._build_messages("2024版和2026版有什么区别", docs, [])

    knowledge = next(
        item["content"] for item in messages if item["content"].startswith("知识库内容：")
    )
    assert "版本:2024级" in knowledge
    assert "版本:2026级" in knowledge
    assert "160" in knowledge and "168" in knowledge


def test_build_messages_marks_archived_as_history():
    doc = _doc(
        lifecycle_status=versions.STATUS_ARCHIVED,
        effective_to="2025-08-31",
    )

    entry = chat_service._knowledge_entry(doc)

    assert "历史归档" in entry
