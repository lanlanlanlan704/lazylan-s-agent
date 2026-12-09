# 工具注册表测试：docstring 必填、schema 合法、无残留 $ref、工具名唯一。

import pytest

from app.agent.documents import tools  # noqa: F401  导入即注册
from app.agent.documents.registry import TOOLS, execute


def test_every_tool_has_description():
    for name, entry in TOOLS.items():
        assert entry["description"], f"{name} 缺少 docstring"


def test_schema_has_no_ref():
    for name, entry in TOOLS.items():
        assert "$ref" not in str(entry["inputSchema"]), f"{name} 的 schema 残留 $ref"


def test_schema_requires_file_id():
    for name in ("read_document", "docx_replace_paragraph", "xlsx_set_cell"):
        schema = TOOLS[name]["inputSchema"]
        assert "file_id" in schema["properties"]
        assert "file_id" in schema.get("required", [])


def test_openai_tools_shape():
    from app.agent.documents.registry import openai_tools

    specs = openai_tools()

    assert specs
    for spec in specs:
        assert spec["type"] == "function"
        assert "parameters" in spec["function"]


def test_missing_docstring_rejected():
    from app.agent.documents.registry import tool

    def naked(file_id: str) -> dict:
        return {}

    with pytest.raises(ValueError):
        tool(naked)


def test_unknown_tool_returns_error():
    result = execute("no_such_tool", "{}")
    assert result["ok"] is False


def test_bad_arguments_returns_error():
    result = execute("read_document", "not-json")
    assert result["ok"] is False
