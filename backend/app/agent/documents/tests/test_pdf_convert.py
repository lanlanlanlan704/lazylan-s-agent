# 文件转 PDF 的测试：图片合成、Word/Excel 重排、不支持格式的提示、工具层登记。
# 转换用真实文件跑一遍（ReportLab 很快），不依赖外部 Office。

import io

import pytest
from PIL import Image

from app.agent.documents import pdf_convert, registry, store

USER = "u1"


@pytest.fixture(autouse=True)
def user_context():
    registry.set_current_user(USER)


def _png(color=(200, 60, 60), size=(400, 300)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _docx_bytes(text: str = "测试标题") -> bytes:
    from docx import Document

    doc = Document()
    doc.add_heading(text, level=1)
    doc.add_paragraph("这是一段中文正文。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "列1"
    table.cell(0, 1).text = "列2"
    table.cell(1, 0).text = "值1"
    table.cell(1, 1).text = "值2"
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "成绩"
    sheet.append(["学号", "姓名", "分数"])
    sheet.append(["001", "张三", 92])
    sheet.append(["002", "李四", 88])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _page_count(data: bytes) -> int:
    from pypdf import PdfReader

    return len(PdfReader(io.BytesIO(data)).pages)


def _page_text(data: bytes, index: int = 0) -> str:
    from pypdf import PdfReader

    return PdfReader(io.BytesIO(data)).pages[index].extract_text() or ""


def test_images_to_pdf_one_page_each(tmp_path):
    first = tmp_path / "a.png"
    second = tmp_path / "b.png"
    first.write_bytes(_png())
    second.write_bytes(_png(color=(60, 60, 200)))

    data = pdf_convert.images_to_pdf([first, second])

    assert _page_count(data) == 2


def test_docx_to_pdf_keeps_heading_and_table(tmp_path):
    path = tmp_path / "a.docx"
    path.write_bytes(_docx_bytes())

    data = pdf_convert.docx_to_pdf(path)
    text = _page_text(data)

    assert _page_count(data) == 1
    assert "测试标题" in text
    assert "这是一段中文正文" in text
    assert "列1" in text and "值1" in text


def test_xlsx_to_pdf_stays_one_page(tmp_path):
    """小表不能被切成很多页（openpyxl 的行列上限曾把空行也算进去）。"""
    path = tmp_path / "a.xlsx"
    path.write_bytes(_xlsx_bytes())

    data = pdf_convert.xlsx_to_pdf(path)

    assert _page_count(data) == 1
    assert "张三" in _page_text(data)


def test_pptx_reports_unsupported(tmp_path):
    path = tmp_path / "a.pptx"
    path.write_bytes(b"PK\x03\x04fake")

    with pytest.raises(pdf_convert.ConvertError) as excinfo:
        pdf_convert.convert(path, "pptx")

    assert "PPT" in str(excinfo.value)


def test_convert_tool_registers_pdf_file(tmp_path):
    source = store.save_bytes(
        user_id=USER, original_name="图片.png", ext="png", content=_png(), source="upload"
    )

    result = registry.execute("convert_to_pdf", {"file_ids": [source["file_id"]]})

    assert result["ok"] is True
    row = store.get_owned(result["file_id"], USER)
    assert row["ext"] == "pdf"
    assert row["source"] == "derived"
    assert row["parent_file_id"] == source["file_id"]
    assert row["original_name"] == "图片.pdf"


def test_convert_tool_rejects_mixed_multi_file(tmp_path):
    image = store.save_bytes(
        user_id=USER, original_name="a.png", ext="png", content=_png(), source="upload"
    )
    doc = store.save_bytes(
        user_id=USER, original_name="b.docx", ext="docx", content=_docx_bytes(), source="upload"
    )

    result = registry.execute(
        "convert_to_pdf", {"file_ids": [image["file_id"], doc["file_id"]]}
    )

    assert result["ok"] is False
    assert "图片" in result["error"]
