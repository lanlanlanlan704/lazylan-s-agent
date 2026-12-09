# 文档工具测试：直接对真实临时文件执行操作，不经过模型。

import io

import pytest

from app.agent.documents import store
from app.agent.documents.registry import execute, set_current_user

USER = "u1"


@pytest.fixture(autouse=True)
def user_context():
    set_current_user(USER)


def _save(name: str, content: bytes) -> str:
    ext = name.rsplit(".", 1)[-1]
    return store.save_bytes(USER, name, ext, content)["file_id"]


def _docx_bytes(paragraphs: list[str], table: list[list[str]] | None = None) -> bytes:
    from docx import Document

    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    if table:
        rows = len(table)
        cols = len(table[0])
        tbl = doc.add_table(rows=rows, cols=cols)
        for r in range(rows):
            for c in range(cols):
                tbl.rows[r].cells[c].text = table[r][c]

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _paragraph_texts(file_id: str) -> list[str]:
    from docx import Document

    row = store.get_owned(file_id, USER)
    doc = Document(row["path"])
    return [p.text for p in doc.paragraphs if p.text.strip()]


def _pdf_bytes(pages: int = 2) -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


# ------------------------------------------------------------ read_document


def test_read_document_numbers_paragraphs():
    file_id = _save("a.docx", _docx_bytes(["第一段", "第二段"]))

    result = execute("read_document", {"file_id": file_id})

    assert result["ok"] is True
    assert "0: 第一段" in result["content"]
    assert "1: 第二段" in result["content"]
    assert result["truncated"] is False


def test_read_document_truncates():
    file_id = _save("big.docx", _docx_bytes(["很长的内容" * 200]))

    result = execute("read_document", {"file_id": file_id, "max_chars": 50})

    assert result["ok"] is True
    assert result["truncated"] is True
    assert len(result["content"]) <= 50


# ------------------------------------------------------------ Word


def test_docx_replace_paragraph():
    file_id = _save("a.docx", _docx_bytes(["旧标题", "正文"]))

    result = execute("docx_replace_paragraph", {"file_id": file_id, "index": 0, "text": "新标题"})

    assert result["ok"] is True
    assert _paragraph_texts(file_id)[0] == "新标题"


def test_docx_replace_paragraph_out_of_range():
    file_id = _save("a.docx", _docx_bytes(["只有一段"]))

    result = execute("docx_replace_paragraph", {"file_id": file_id, "index": 5, "text": "x"})

    assert result["ok"] is False
    assert "越界" in result["error"]


def test_docx_insert_paragraph():
    file_id = _save("a.docx", _docx_bytes(["第一段", "第二段"]))

    result = execute("docx_insert_paragraph", {"file_id": file_id, "after_index": 0, "text": "插入段"})

    assert result["ok"] is True
    assert _paragraph_texts(file_id) == ["第一段", "插入段", "第二段"]


def test_docx_delete_paragraph():
    file_id = _save("a.docx", _docx_bytes(["第一段", "第二段", "第三段"]))

    result = execute("docx_delete_paragraph", {"file_id": file_id, "index": 1})

    assert result["ok"] is True
    assert _paragraph_texts(file_id) == ["第一段", "第三段"]


def test_docx_set_table_cell():
    file_id = _save("t.docx", _docx_bytes(["表前"], [["A1", "B1"], ["A2", "B2"]]))

    result = execute(
        "docx_set_table_cell",
        {"file_id": file_id, "table_index": 0, "row": 1, "col": 1, "text": "改过"},
    )

    assert result["ok"] is True
    from docx import Document

    doc = Document(store.get_owned(file_id, USER)["path"])
    assert doc.tables[0].rows[1].cells[1].text == "改过"


def test_docx_replace_text_all_occurrences():
    file_id = _save("a.docx", _docx_bytes(["日期 2026-01-01", "再次 2026-01-01"]))

    result = execute("docx_replace_text", {"file_id": file_id, "find": "2026-01-01", "replace": "2026-11-01"})

    assert result["ok"] is True
    assert all("2026-11-01" in text for text in _paragraph_texts(file_id))


def test_docx_replace_text_missing_find():
    file_id = _save("a.docx", _docx_bytes(["内容"]))

    result = execute("docx_replace_text", {"file_id": file_id, "find": "不存在", "replace": "x"})

    assert result["ok"] is False


# ------------------------------------------------------------ Excel


def _xlsx_bytes(rows: list[list]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "数据"
    for row in rows:
        ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _load_sheet(file_id: str, sheet: str = "数据"):
    from openpyxl import load_workbook

    return load_workbook(store.get_owned(file_id, USER)["path"])[sheet]


def test_xlsx_set_cell():
    file_id = _save("a.xlsx", _xlsx_bytes([["名称", "数量"], ["阀门", 3]]))

    result = execute("xlsx_set_cell", {"file_id": file_id, "sheet": "数据", "cell": "B2", "value": "7"})

    assert result["ok"] is True
    assert _load_sheet(file_id)["B2"].value == "7"


def test_xlsx_unknown_sheet():
    file_id = _save("a.xlsx", _xlsx_bytes([["名称"]]))

    result = execute("xlsx_set_cell", {"file_id": file_id, "sheet": "不存在", "cell": "A1", "value": "x"})

    assert result["ok"] is False


def test_xlsx_replace_text():
    file_id = _save("a.xlsx", _xlsx_bytes([["草稿"], ["草稿"]]))

    result = execute("xlsx_replace_text", {"file_id": file_id, "sheet": "数据", "find": "草稿", "replace": "定稿"})

    assert result["ok"] is True
    assert _load_sheet(file_id)["A1"].value == "定稿"


def test_xlsx_append_row():
    file_id = _save("a.xlsx", _xlsx_bytes([["名称"], ["阀门"]]))

    result = execute("xlsx_append_row", {"file_id": file_id, "sheet": "数据", "values": ["泵", "2"]})

    assert result["ok"] is True
    sheet = _load_sheet(file_id)
    assert sheet["A3"].value == "泵"
    assert sheet["B3"].value == "2"



# ------------------------------------------------------------ PDF / 归属


def test_pdf_read_text_page_limit():
    file_id = _save("a.pdf", _pdf_bytes(pages=3))

    result = execute("pdf_read_text", {"file_id": file_id, "max_pages": 2})

    assert result["ok"] is True
    assert result["total_pages"] == 3
    assert len(result["pages"]) == 2


def test_cannot_touch_other_users_file():
    file_id = _save("a.docx", _docx_bytes(["私有内容"]))
    set_current_user("u2")

    result = execute("read_document", {"file_id": file_id})

    assert result["ok"] is False
    assert "无权访问" in result["error"] or "不存在" in result["error"]


def test_alias_redirects_edits_to_working_copy():
    """模型拿着原文件 ID 调工具时，必须改到副本上，原文件保持不动。"""
    from app.agent.documents import registry

    source_id = _save("a.docx", _docx_bytes(["原文"]))
    copy = store.copy_as_working(source_id, USER)
    registry.set_file_alias({source_id: copy["file_id"]})

    try:
        result = execute("docx_replace_paragraph", {"file_id": source_id, "index": 0, "text": "改后"})

        assert result["ok"] is True
        assert _paragraph_texts(source_id) == ["原文"]
        assert _paragraph_texts(copy["file_id"]) == ["改后"]
    finally:
        registry.set_file_alias({})


def test_wrong_ext_tool_rejected():
    file_id = _save("a.docx", _docx_bytes(["内容"]))

    result = execute("xlsx_set_cell", {"file_id": file_id, "sheet": "数据", "cell": "A1", "value": "x"})

    assert result["ok"] is False
