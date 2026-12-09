# Block IR 与清洗层测试：解析结构化块、清洗规则、扫描件拦截与 dry-run。

import pytest

from app.agent import config
from app.agent.knowledge import blocks as blocks_mod
from app.agent.knowledge import cleaner, ingest, parsers


def _pdf_with_pages(tmp_path, pages: list[list[str]], name="a.pdf"):
    """生成多页 PDF，每页一组文本行。"""
    from reportlab.pdfgen import canvas

    path = tmp_path / name
    pdf = canvas.Canvas(str(path))
    for lines in pages:
        y = 780
        for line in lines:
            pdf.drawString(60, y, line)
            y -= 20
        pdf.showPage()
    pdf.save()
    return path


# ---------------------------------------------------------------- Block IR


def test_docx_blocks_have_heading_path(tmp_path):
    from docx import Document

    document = Document()
    document.add_heading("培养方案", level=1)
    document.add_heading("五、课程设置", level=2)
    document.add_paragraph("总学分不低于 160。")
    path = tmp_path / "a.docx"
    document.save(str(path))

    parsed = parsers.parse_blocks(path)

    heading = parsed[1]
    assert heading["type"] == blocks_mod.BLOCK_HEADING
    assert heading["level"] == 2
    assert heading["path"] == "培养方案 > 五、课程设置"
    paragraph = parsed[2]
    assert paragraph["type"] == blocks_mod.BLOCK_PARAGRAPH
    assert paragraph["path"] == "培养方案 > 五、课程设置"


def test_docx_merged_cells_not_duplicated(tmp_path):
    from docx import Document

    document = Document()
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "汇总"
    table.cell(1, 0).text = "十三栋"
    table.cell(1, 1).text = "601"
    path = tmp_path / "b.docx"
    document.save(str(path))

    parsed = parsers.parse_blocks(path)

    table_block = next(block for block in parsed if block["type"] == blocks_mod.BLOCK_TABLE)
    assert table_block["rows"] == [["汇总"], ["十三栋", "601"]]
    assert table_block["table_title"] in ("", "汇总")


def test_xlsx_each_sheet_is_table_block(tmp_path):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "宿舍"
    sheet.append(["楼栋", "房间"])
    sheet.append(["十三栋", "601"])
    path = tmp_path / "a.xlsx"
    workbook.save(str(path))

    parsed = parsers.parse_blocks(path)

    assert len(parsed) == 1
    assert parsed[0]["type"] == blocks_mod.BLOCK_TABLE
    assert parsed[0]["page"] == "宿舍"
    assert parsed[0]["rows"][0] == ["楼栋", "房间"]


def test_parse_file_projection_unchanged(tmp_path):
    path = tmp_path / "a.md"
    path.write_text("# 总则\n第一条内容。\n## 宿舍\n第二条内容。", encoding="utf-8")

    sections = parsers.parse_file(path)

    assert [item["section"] for item in sections] == ["总则", "宿舍"]
    assert sections[0]["text"] == "第一条内容。"


# ---------------------------------------------------------------- 清洗规则


def _blocks_with_pages(pages: list[list[str]]) -> list[dict]:
    parsed = []
    for page_index, lines in enumerate(pages, start=1):
        for line in lines:
            parsed.append(
                blocks_mod.make_block(
                    f"b-{len(parsed) + 1:04d}",
                    blocks_mod.BLOCK_PARAGRAPH,
                    page=page_index,
                    section=f"第 {page_index} 页",
                    text=line,
                )
            )
    return parsed


def test_partial_header_removed():
    header = "浙江科技大学 2026级硕士研究生培养方案"
    bodies = [
        "第一章总则说明本方案的制定依据。",
        "第二章学制与培养年限的相关规定。",
        "第三章课程设置与学分要求说明。",
        "第四章实践环节与考核方式说明。",
        "第五章学位论文与答辩要求说明。",
    ]
    pages = [[header, body] for body in bodies]
    pages += [[f"附录材料之{word}，此处为完全不同的正文内容。"] for word in "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午"]

    cleaned, summary = cleaner.clean_blocks(_blocks_with_pages(pages), source_type="pdf")

    texts = [block["text"] for block in cleaned]
    # 重复页眉只保留第一处，其余剔除
    assert texts.count(header) == 1
    assert summary["dropped_header_lines"] == 4


def test_table_credit_numbers_not_stripped():
    rows = [["课程代码", "学分"], ["01908543011", "48"], ["数字集成电路设计", "3"]]
    block = blocks_mod.make_block(
        "b-0001", blocks_mod.BLOCK_TABLE, page=10, rows=rows
    )

    cleaned, _ = cleaner.clean_blocks([block], source_type="pdf")

    assert cleaned[0]["rows"][1][1] == "48"


def test_toc_page_dropped():
    toc_lines = [
        "目录",
        "第一章 总则...............1",
        "第二章 学制...............3",
        "第三章 课程...............5",
        "第四章 学分...............8",
    ]
    pages = [toc_lines, ["第一章 正文内容。"]]

    cleaned, summary = cleaner.clean_blocks(_blocks_with_pages(pages), source_type="pdf")

    texts = "\n".join(block["text"] for block in cleaned)
    assert "第一章 总则" not in texts
    assert summary["dropped_toc_pages"] == 1


def test_soft_line_merge_skips_sentence_end_and_numbered():
    blocks = [
        blocks_mod.make_block(
            "b-0001",
            blocks_mod.BLOCK_PARAGRAPH,
            text="第一条总则内容\n继续说明同一句\n2. 第二项内容",
        )
    ]

    cleaned, summary = cleaner.clean_blocks(blocks, source_type="txt")

    merged = cleaned[0]["text"]
    assert "第一条总则内容继续说明同一句" in merged
    assert "\n2. 第二项内容" in merged
    assert summary["merged_soft_lines"] == 1


def test_multicolumn_lines_not_merged():
    text = "\n".join(
        [
            "01908543011    数字集成电路设计    48    3    考查",
            "01908543012    模拟集成电路设计    48    3    考查",
            "01908543013    射频电路设计        32    2    考查",
        ]
    )
    blocks = [blocks_mod.make_block("b-0001", blocks_mod.BLOCK_PARAGRAPH, text=text)]

    cleaned, summary = cleaner.clean_blocks(blocks, source_type="pdf")

    assert summary["merged_soft_lines"] == 0
    assert cleaned[0]["text"].count("\n") == 2


def test_blank_tail_page_dropped_pdf_only():
    pages = [
        ["本章说明宿舍门禁管理与一卡通使用的具体规定，共十二条。"],
        ["第 2 页"],
    ]
    cleaned, summary = cleaner.clean_blocks(_blocks_with_pages(pages), source_type="pdf")
    assert summary["dropped_blank_pages"] == 1
    assert all(str(block.get("page")) != "2" for block in cleaned)

    cleaned_txt, summary_txt = cleaner.clean_blocks(
        _blocks_with_pages(pages), source_type="txt"
    )
    assert summary_txt["dropped_blank_pages"] == 0


def test_scanned_pdf_warns():
    pages = [["图"], ["表"], ["略"]]
    _, summary = cleaner.clean_blocks(_blocks_with_pages(pages), source_type="pdf")

    assert any("疑似扫描件" in item for item in summary["warnings"])


def test_cleaner_preserves_structure_fields():
    blocks = _blocks_with_pages([["正文内容第一段。"], ["正文内容第二段。"]])
    blocks[0]["path"] = "培养方案 > 一"
    blocks[0]["level"] = 2

    cleaned, _ = cleaner.clean_blocks(blocks, source_type="txt")

    assert cleaned[0]["path"] == "培养方案 > 一"
    assert cleaned[0]["level"] == 2
    assert cleaned[0]["type"] == blocks_mod.BLOCK_PARAGRAPH


def test_retain_ratio_warning(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_CLEAN_MIN_RETAIN_RATIO", "0.99")
    header = "某某大学培养方案"
    pages = [[header, f"第 {index} 页正文。"] for index in range(4)]

    _, summary = cleaner.clean_blocks(_blocks_with_pages(pages), source_type="pdf")

    assert any("retain_ratio" in item for item in summary["warnings"])


# ---------------------------------------------------------------- 入库与 dry-run


@pytest.fixture(autouse=True)
def fake_embedding(monkeypatch):
    from app.agent.knowledge import embeddings

    monkeypatch.setattr(
        embeddings, "embed", lambda texts: [[1.0, 0.0, 0.0, 0.0] for _ in texts]
    )
    monkeypatch.setattr(embeddings, "is_available", lambda: True)


def test_ingest_summary_persisted(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("宿舍门禁刷学生一卡通。", encoding="utf-8")

    result = ingest.ingest_path(path)

    record = ingest.list_docs()[0]
    assert record["ingest_summary"]["retain_ratio"] == 1.0
    assert "blocks_raw" in record["ingest_summary"]
    assert result["truncated"] is False


def test_ingest_rejects_over_chunk_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_MAX_CHUNKS", "1")
    path = tmp_path / "a.txt"
    path.write_text("第一句。" * 400, encoding="utf-8")

    with pytest.raises(ingest.IngestError, match="超过上限"):
        ingest.ingest_path(path)

    result = ingest.ingest_path(path, allow_truncate=True)

    assert result["truncated"] is True
    assert any("截断" in item for item in result["ingest_summary"]["warnings"])


def test_dry_run_does_not_persist(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("第一段。\n\n第二段。", encoding="utf-8")

    result = ingest.dry_run(path)

    assert result["dry_run"] is True
    assert result["chunks_total"] >= 1
    assert result["chunks_preview"]
    assert ingest.list_docs() == []


def test_ingest_many_builds_fts_once(tmp_path, monkeypatch):
    calls = {"count": 0}
    original = ingest.store.create_fts_index

    def counting():
        calls["count"] += 1
        original()

    monkeypatch.setattr(ingest.store, "create_fts_index", counting)
    folder = tmp_path / "docs"
    folder.mkdir()
    for name in ("a.txt", "b.txt", "c.txt"):
        (folder / name).write_text(f"{name} 门禁刷一卡通。", encoding="utf-8")

    results = ingest.ingest_many(folder)

    assert all(item["ok"] for item in results)
    assert calls["count"] == 1


def test_embed_buckets_keep_order(monkeypatch):
    from app.agent.knowledge import embeddings

    class FakeSession:
        def run(self, _, feed):
            import numpy as np

            batch = feed["input_ids"].shape[0]
            out = np.zeros((batch, 4, 2), dtype=np.float32)
            out[:, 0, 0] = feed["input_ids"].shape[1]  # 用长度区分批次
            return [out]

    class FakeTokenizer:
        def enable_truncation(self, max_length):
            pass

        def encode(self, text):
            class Enc:
                ids = [1] * max(1, len(text))

            return Enc()

    monkeypatch.setenv("KNOWLEDGE_EMBED_BATCH_SIZE", "2")
    monkeypatch.setattr(embeddings, "_session", FakeSession())
    monkeypatch.setattr(embeddings, "_tokenizer", FakeTokenizer())

    vectors = embeddings.embed(["a", "bbbb", "cc"])

    assert len(vectors) == 3


# ---------------------------------------------------------------- 目录过滤（2026-11-29）

def test_toc_header_ratio_lowered_to_03():
    """首行是「目录」时，后续 30% 像目录行就整页丢弃（原先 50% 会漏判）。"""
    pages = [
        [
            "目录",
            "第一章 总则...............1",
            "第二章 学制...............3",
            "说明一：本方案自 2026 级起执行。",
            "说明二：解释权归教务处。",
        ],
        ["第一章 正文内容。"],
    ]

    _, summary = cleaner.clean_blocks(_blocks_with_pages(pages), source_type="pdf")

    # 5 行里 2 行像目录行 = 0.4 ≥ 0.3，整页丢弃
    assert summary["dropped_toc_pages"] == 1


def test_toc_line_filter_for_docx():
    """docx 目录是普通段落，逐行删除，不影响正文。"""
    blocks = [
        blocks_mod.make_block("b-0001", blocks_mod.BLOCK_PARAGRAPH, text="目录"),
        blocks_mod.make_block("b-0002", blocks_mod.BLOCK_PARAGRAPH, text="第一章 总则...............1"),
        blocks_mod.make_block("b-0003", blocks_mod.BLOCK_PARAGRAPH, text="第二章 学制...............3"),
        blocks_mod.make_block("b-0004", blocks_mod.BLOCK_PARAGRAPH, text="第三章 课程...............5"),
        blocks_mod.make_block("b-0005", blocks_mod.BLOCK_HEADING, level=1, text="第一章 总则"),
        blocks_mod.make_block("b-0006", blocks_mod.BLOCK_PARAGRAPH, text="为规范管理，特制定本规定。"),
    ]

    cleaned, summary = cleaner.clean_blocks(blocks, source_type="docx")

    texts = [block["text"] for block in cleaned]
    assert "目录" not in texts
    assert not any("....." in text for text in texts)
    # 归一化会把中文标点转半角，断言用不含标点的片段
    assert any("为规范管理" in text for text in texts)
    assert summary["dropped_toc_lines"] == 4


def test_toc_line_filter_keeps_single_ellipsis():
    """正文里偶然出现一两行省略号，不能当目录删。"""
    blocks = [
        blocks_mod.make_block("b-0001", blocks_mod.BLOCK_PARAGRAPH, text="步骤一.......1"),
        blocks_mod.make_block("b-0002", blocks_mod.BLOCK_PARAGRAPH, text="正文说明内容。"),
    ]

    cleaned, summary = cleaner.clean_blocks(blocks, source_type="docx")

    assert summary["dropped_toc_lines"] == 0
    assert len(cleaned) == 2


def test_toc_line_filter_md():
    """md 的目录同样按行删除。"""
    blocks = [
        blocks_mod.make_block("b-0001", blocks_mod.BLOCK_PARAGRAPH, text="目录"),
        blocks_mod.make_block("b-0002", blocks_mod.BLOCK_PARAGRAPH, text="- [总则](#总则)"),
        blocks_mod.make_block("b-0003", blocks_mod.BLOCK_PARAGRAPH, text="## 总则"),
        blocks_mod.make_block("b-0004", blocks_mod.BLOCK_PARAGRAPH, text="第一条内容。"),
    ]

    cleaned, summary = cleaner.clean_blocks(blocks, source_type="md")

    texts = [block["text"] for block in cleaned]
    assert "目录" not in texts
    assert "第一条内容。" in texts
