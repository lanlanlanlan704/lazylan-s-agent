# 文件转 PDF 的能力层：图片 / Word / Excel → PDF。
# 不依赖 FastAPI；上层工具只负责取文件、登记产物。
#
# 选型说明：服务器上没有 LibreOffice 和 Office，所以不用"外部程序转换"，
# 而是用 ReportLab 重新排版。代价是版式会简化（字体、字号、页边距统一），
# 换来的是纯 pip 依赖、部署零额外成本。

import io
import os
import xml.sax.saxutils as saxutils
from pathlib import Path

# 支持转 PDF 的源格式
IMAGE_EXTS = {"jpg", "jpeg", "png", "webp"}
CONVERTIBLE_EXTS = {"docx", "xlsx"} | IMAGE_EXTS
UNSUPPORTED_EXTS = {"pptx"}  # 需要外部 Office/LibreOffice

_FONT_NAME = "CampusCJK"
_font_registered = False

# 按顺序找第一款能注册的中文字体：Windows 自带优先，其次 Linux 常见路径
_FONT_CANDIDATES = [
    ("C:/Windows/Fonts/msyh.ttc", 0),
    ("C:/Windows/Fonts/simhei.ttf", None),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
    ("/System/Library/Fonts/PingFang.ttc", 0),
]


class ConvertError(Exception):
    """转换失败；由工具层翻译成模型能看懂的提示。"""


def _register_cjk_font() -> str:
    """注册一款中文字体，返回字体名。找不到时报错，避免整份 PDF 出现方框。"""
    global _font_registered
    if _font_registered:
        return _FONT_NAME

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for path, index in _FONT_CANDIDATES:
        if not os.path.isfile(path):
            continue
        try:
            if index is None:
                font = TTFont(_FONT_NAME, path)
            else:
                font = TTFont(_FONT_NAME, path, subfontIndex=index)
            pdfmetrics.registerFont(font)
            _font_registered = True
            return _FONT_NAME
        except Exception:
            continue

    raise ConvertError("服务器上找不到可用的中文字体，无法生成 PDF（可安装 Noto Sans CJK）")


def _escape(text: str) -> str:
    """ReportLab 的段落文本是类 XML，& < > 需要转义。"""
    return saxutils.escape(text or "")


def _col_widths(rows: list[list[str]], total: float, min_width: float = 22) -> list[float]:
    """按每列最长内容分配列宽，并把总宽压到可用宽度内。

    不指定列宽时 ReportLab 会按内容自然宽度排版，超宽就横向切页——
    一份三行的表格能切出十几页，全部指定列宽后就不会了。
    """
    if not rows:
        return []
    ncols = max(len(row) for row in rows)
    weights = []
    for col in range(ncols):
        longest = max((len(row[col]) if col < len(row) else 0) for row in rows)
        weights.append(max(longest, 4))
    depth = sum(weights)
    widths = [max(min_width, total * weight / depth) for weight in weights]
    scale = total / sum(widths)
    return [width * scale for width in widths]


def images_to_pdf(paths: list[Path]) -> bytes:
    """把一张或多张图片合成一份 PDF，每张一页，按 A4 等比缩放居中。"""
    if not paths:
        raise ConvertError("没有可转换的图片")

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    margin = 36  # 约 1.27cm

    for path in paths:
        reader = ImageReader(str(path))
        img_w, img_h = reader.getSize()
        if not img_w or not img_h:
            raise ConvertError(f"图片尺寸异常：{path.name}")
        scale = min((width - 2 * margin) / img_w, (height - 2 * margin) / img_h)
        draw_w, draw_h = img_w * scale, img_h * scale
        pdf.drawImage(
            reader, (width - draw_w) / 2, (height - draw_h) / 2, draw_w, draw_h
        )
        pdf.showPage()

    pdf.save()
    return buffer.getvalue()


def docx_to_pdf(path: Path) -> bytes:
    """把 Word 转成 PDF：标题与正文按层级排版，表格转成网格表格。

    只保留内容结构（标题层级、段落、表格），字体字号统一，不对齐原文档样式。
    """
    from docx import Document
    from docx.table import Table as DocxTable
    from docx.text.paragraph import Paragraph as DocxParagraph

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Paragraph as PdfParagraph,
        Spacer,
        Table as PdfTable,
        TableStyle,
    )

    font = _register_cjk_font()
    document = Document(str(path))

    base = getSampleStyleSheet()
    body = ParagraphStyle(
        "CampusBody", parent=base["BodyText"], fontName=font, fontSize=10.5, leading=18
    )
    styles = {
        "title": ParagraphStyle(
            "CampusTitle", parent=base["Title"], fontName=font, fontSize=20, leading=28
        ),
        "h1": ParagraphStyle(
            "CampusH1", parent=base["Heading1"], fontName=font, fontSize=16, leading=24
        ),
        "h2": ParagraphStyle(
            "CampusH2", parent=base["Heading2"], fontName=font, fontSize=13, leading=20
        ),
        "h3": ParagraphStyle(
            "CampusH3", parent=base["Heading3"], fontName=font, fontSize=11.5, leading=18
        ),
    }

    def style_for(paragraph: DocxParagraph) -> ParagraphStyle:
        """按段落样式名猜层级：Title / Heading N 走对应字号，其余用正文。"""
        name = (paragraph.style.name or "").lower()
        if name == "title":
            return styles["title"]
        if name.startswith("heading"):
            digits = "".join(ch for ch in name if ch.isdigit()) or "3"
            return styles.get(f"h{min(int(digits), 3)}", styles["h3"])
        return body

    def table_flowable(table: DocxTable):
        """把 Word 表格转成 ReportLab 表格，列宽按内容分配避免横向切页。"""
        rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
        if not rows:
            return Spacer(1, 4)
        usable = A4[0] - 2 * (20 * mm)
        flowable = PdfTable(
            rows, colWidths=_col_widths(rows, usable), repeatRows=1
        )
        flowable.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, -1), font),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        return flowable

    story = []
    # iter_inner_content 按文档顺序产出段落和表格，转出来的顺序才和原文一致
    for block in document.iter_inner_content():
        if isinstance(block, DocxParagraph):
            text = block.text.strip()
            if not text:
                story.append(Spacer(1, 4))
                continue
            story.append(PdfParagraph(_escape(text), style_for(block)))
        elif isinstance(block, DocxTable):
            story.append(table_flowable(block))
            story.append(Spacer(1, 8))

    if not story:
        story.append(PdfParagraph("（原文档没有可提取的内容）", body))

    return _render(story, A4, 20 * mm)


def xlsx_to_pdf(path: Path) -> bytes:
    """把 Excel 转成 PDF：每个工作表一页，逐表渲染成网格表格。"""
    from openpyxl import load_workbook

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        PageBreak,
        Paragraph as PdfParagraph,
        Spacer,
        Table as PdfTable,
        TableStyle,
    )

    font = _register_cjk_font()
    workbook = load_workbook(str(path), data_only=True)

    base = getSampleStyleSheet()
    sheet_title = ParagraphStyle(
        "CampusSheet", parent=base["Heading2"], fontName=font, fontSize=13, leading=20
    )

    MAX_ROWS = 300  # 单个工作表最多渲染多少行，超出截断并注明
    MAX_COLS = 12

    story = []
    for index, sheet in enumerate(workbook.worksheets):
        if index:
            story.append(PageBreak())
        story.append(PdfParagraph(_escape(sheet.title or "工作表"), sheet_title))
        story.append(Spacer(1, 6))

        # 先读实际使用范围：iter_rows 传 max_col/max_row 会把空单元格"创建"出来，
        # 之后再读 max_row 就变成了上限值，导致空白页
        used_rows = sheet.max_row or 0
        used_cols = sheet.max_column or 0
        rows = []
        if used_rows:
            for row in sheet.iter_rows(
                max_row=min(used_rows, MAX_ROWS),
                max_col=min(used_cols, MAX_COLS),
                values_only=True,
            ):
                cells = ["" if value is None else str(value) for value in row]
                while cells and cells[-1] == "":
                    cells.pop()  # 去掉行尾空白，避免列宽被撑开
                rows.append(cells)
        if not rows:
            story.append(PdfParagraph("（空工作表）", base["BodyText"]))
            continue

        usable = landscape(A4)[0] - 2 * (12 * mm)
        table = PdfTable(
            rows, colWidths=_col_widths(rows, usable), repeatRows=1
        )
        table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, -1), font),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story.append(table)

        if used_rows > MAX_ROWS or used_cols > MAX_COLS:
            story.append(
                PdfParagraph(
                    _escape(f"（已截断：原表 {used_rows} 行 × {used_cols} 列）"),
                    base["BodyText"],
                )
            )

    if not story:
        raise ConvertError("工作簿里没有内容")

    # 表格类内容横向排版更好读
    return _render(story, landscape(A4), 12 * mm)


def _render(story: list, pagesize, margin) -> bytes:
    """统一渲染成 PDF 字节。"""
    from reportlab.platypus import SimpleDocTemplate

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=pagesize,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
        title="转换结果",
    )
    doc.build(story)
    return buffer.getvalue()


def convert(path: Path, ext: str) -> bytes:
    """按扩展名分派转换；不支持的格式给出可读原因。"""
    ext = (ext or "").lower()
    if ext in IMAGE_EXTS:
        return images_to_pdf([path])
    if ext == "docx":
        return docx_to_pdf(path)
    if ext == "xlsx":
        return xlsx_to_pdf(path)
    if ext in UNSUPPORTED_EXTS:
        raise ConvertError(
            "暂时不支持 PPT 转 PDF：服务器上没有 LibreOffice；"
            "可以让助手把内容重新生成一份 PDF，或先导出成图片再转"
        )
    raise ConvertError(f"不支持的格式：.{ext}")
