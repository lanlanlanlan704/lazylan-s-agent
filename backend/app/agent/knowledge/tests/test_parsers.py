# 解析器测试：五种格式各造一个临时文件，验证抽取结果与章节信息。

import pytest

from app.agent.knowledge import parsers


def test_parse_txt_utf8(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("第一段。\n第二段。", encoding="utf-8")

    sections = parsers.parse_file(path)

    assert sections == [{"section": "", "text": "第一段。\n第二段。"}]


def test_parse_txt_gbk(tmp_path):
    path = tmp_path / "gbk.txt"
    path.write_bytes("宿舍管理".encode("gbk"))

    sections = parsers.parse_file(path)

    assert sections[0]["text"] == "宿舍管理"


def test_parse_markdown_by_heading(tmp_path):
    path = tmp_path / "a.md"
    path.write_text("# 总则\n第一条内容。\n## 宿舍\n第二条内容。", encoding="utf-8")

    sections = parsers.parse_file(path)

    assert [item["section"] for item in sections] == ["总则", "宿舍"]
    assert sections[0]["text"] == "第一条内容。"
    assert sections[1]["text"] == "第二条内容。"


def test_parse_docx_paragraphs_and_table(tmp_path):
    from docx import Document

    document = Document()
    document.add_heading("第一章 总则", level=1)
    document.add_paragraph("宿舍门禁刷一卡通。")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "楼栋"
    table.cell(0, 1).text = "房间"
    table.cell(1, 0).text = "十三栋"
    table.cell(1, 1).text = "601"
    path = tmp_path / "a.docx"
    document.save(str(path))

    sections = parsers.parse_file(path)

    assert sections[0]["section"] == "第一章 总则"
    assert "宿舍门禁刷一卡通" in sections[0]["text"]
    assert "楼栋: 十三栋；房间: 601" in sections[0]["text"]


def test_parse_xlsx_sheets(tmp_path):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "宿舍"
    sheet.append(["楼栋", "房间"])
    sheet.append(["十三栋", "601"])
    path = tmp_path / "a.xlsx"
    workbook.save(str(path))

    sections = parsers.parse_file(path)

    assert sections == [{"section": "宿舍", "text": "楼栋: 十三栋；房间: 601"}]


def test_parse_pdf_pages(tmp_path):
    from reportlab.pdfgen import canvas

    path = tmp_path / "a.pdf"
    pdf = canvas.Canvas(str(path))
    pdf.drawString(72, 720, "Campus dormitory policy")
    pdf.showPage()
    pdf.drawString(72, 720, "Second page text")
    pdf.save()

    sections = parsers.parse_file(path)

    assert len(sections) == 2
    assert sections[0]["section"] == "第 1 页"
    assert "dormitory policy" in sections[0]["text"]
    assert sections[1]["section"] == "第 2 页"


def test_parse_scanned_pdf_raises(tmp_path):
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    path = tmp_path / "blank.pdf"
    with path.open("wb") as handle:
        writer.write(handle)

    with pytest.raises(parsers.ParseError, match="无可抽取文本"):
        parsers.parse_file(path)


def test_parse_unsupported_extension(tmp_path):
    path = tmp_path / "a.doc"
    path.write_bytes(b"legacy")

    with pytest.raises(parsers.ParseError, match="不支持"):
        parsers.parse_file(path)


def test_parse_empty_text_raises(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("   \n", encoding="utf-8")

    with pytest.raises(parsers.ParseError, match="没有可抽取的文本"):
        parsers.parse_file(path)
