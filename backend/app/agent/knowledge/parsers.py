# 文件解析：把 docx / pdf / xlsx / md / txt 转成结构化 Block 列表。
# 解析只负责“认清版面”，不删改正文；清洗在 cleaner.py，切块在 chunker.py。
# parse_file() 保留旧的 [{section, text}] 投影，供关键词降级等旧调用方使用。

import re
from pathlib import Path

from app.agent.knowledge.blocks import (
    BLOCK_HEADING,
    BLOCK_LIST,
    BLOCK_PARAGRAPH,
    BLOCK_TABLE,
    block_text,
    heading_level_from_style,
    make_block,
)

PARSER_VERSION = 2
SUPPORTED_EXTENSIONS = {".docx", ".pdf", ".xlsx", ".md", ".txt"}

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


class ParseError(Exception):
    """文件无法解析，调用方负责转成可读提示。"""


class _Builder:
    """解析过程中维护标题面包屑并顺序分配 block_id。"""

    def __init__(self):
        self.blocks: list[dict] = []
        self._titles: list[tuple[int, str]] = []

    def _crumb(self, level: int, title: str) -> tuple[str, str]:
        """把标题压入面包屑，返回 (当前标题, 完整 path)。"""
        while self._titles and self._titles[-1][0] >= level:
            self._titles.pop()
        self._titles.append((level, title))
        return title, " > ".join(item[1] for item in self._titles)

    def _context(self) -> tuple[str, str, int]:
        if not self._titles:
            return "", "", 0
        level, title = self._titles[-1]
        return title, " > ".join(item[1] for item in self._titles), level

    def add_heading(self, text: str, level: int) -> None:
        title, path = self._crumb(max(1, level), text)
        self.blocks.append(
            make_block(
                f"b-{len(self.blocks) + 1:04d}",
                BLOCK_HEADING,
                level=max(1, level),
                title=title,
                path=path,
                text=text,
            )
        )

    def add_text(self, text: str, block_type: str = BLOCK_PARAGRAPH, page="") -> None:
        text = (text or "").strip()
        if not text:
            return
        title, path, level = self._context()
        self.blocks.append(
            make_block(
                f"b-{len(self.blocks) + 1:04d}",
                block_type,
                level=level,
                title=title,
                path=path,
                page=page,
                section=title or (f"第 {page} 页" if page else ""),
                text=text,
            )
        )

    def add_table(self, rows: list[list[str]], page="", table_title: str = "") -> None:
        if not rows:
            return
        title, path, level = self._context()
        self.blocks.append(
            make_block(
                f"b-{len(self.blocks) + 1:04d}",
                BLOCK_TABLE,
                level=level,
                title=title,
                path=path,
                page=page,
                section=title or (f"第 {page} 页" if page else ""),
                rows=rows,
                table_title=table_title,
            )
        )


def parse_blocks(path: Path) -> list[dict]:
    """按扩展名解析成 Block 列表；文本为空时抛 ParseError。"""
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ParseError(f"不支持的文件类型：{ext or '无扩展名'}")

    parser = {
        ".docx": _blocks_docx,
        ".pdf": _blocks_pdf,
        ".xlsx": _blocks_xlsx,
        ".md": _blocks_markdown,
        ".txt": _blocks_text,
    }[ext]
    blocks = [block for block in parser(path) if block_text(block).strip()]
    if not blocks:
        raise ParseError("文件没有可抽取的文本")
    return blocks


def parse_file(path: Path) -> list[dict]:
    """旧接口：把 Block 列表投影成 [{section, text}]，章节内按行拼接。"""
    sections: list[dict] = []
    current = ""
    buffer: list[str] = []

    def flush() -> None:
        text = "\n".join(item for item in buffer if item).strip()
        if text:
            sections.append({"section": current, "text": text})
        buffer.clear()

    for block in parse_blocks(path):
        if block["type"] == BLOCK_HEADING:
            flush()
            current = block.get("text", "").strip()
            continue
        section = block.get("section") or ""
        if section and section != current:
            flush()
            current = section
        text = block_text(block)
        if text.strip():
            buffer.append(text.strip())
    flush()
    return sections


def _decode(raw: bytes) -> str:
    """先按 UTF-8 读，失败再试 GBK；换行统一成 \\n。"""
    for encoding in ("utf-8-sig", "gbk"):
        try:
            text = raw.decode(encoding)
            return text.replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            continue
    raise ParseError("无法识别文本编码（支持 UTF-8 / GBK）")


def _blocks_text(path: Path) -> list[dict]:
    text = _decode(path.read_bytes()).strip()
    builder = _Builder()
    for paragraph in re.split(r"\n\s*\n", text):
        builder.add_text(paragraph)
    return builder.blocks


def _blocks_markdown(path: Path) -> list[dict]:
    lines = _decode(path.read_bytes()).splitlines()
    builder = _Builder()
    buffer: list[str] = []

    def flush() -> None:
        text = "\n".join(buffer).strip()
        if text:
            builder.add_text(text)
        buffer.clear()

    for line in lines:
        match = _HEADING_RE.match(line)
        if match:
            flush()
            builder.add_heading(match.group(2).strip(), len(match.group(1)))
        else:
            buffer.append(line)
    flush()
    return builder.blocks


def _is_list_paragraph(paragraph) -> bool:
    style = (paragraph.style.name or "").lower()
    return "list" in style or "列表" in (paragraph.style.name or "")


def _docx_table_rows(table) -> tuple[list[list[str]], str]:
    """读取 docx 表格：合并单元格按底层 XML 元素去重，首行单格大标题单独返回。"""
    rows: list[list[str]] = []
    for row in table.rows:
        seen: set[int] = set()
        cells: list[str] = []
        for cell in row.cells:
            key = id(cell._tc)
            if key in seen:
                continue
            seen.add(key)
            cells.append(cell.text.strip())
        rows.append(cells)
    if not rows:
        return [], ""

    table_title = ""
    # 首行单格大标题：只有后面还有表头 + 至少一行数据时才剥离，否则会只剩表头
    if len(rows) > 2 and len(rows[0]) == 1 and len(rows[1]) > 1:
        table_title = rows[0][0]
        rows = rows[1:]
    return rows, table_title


def _blocks_docx(path: Path) -> list[dict]:
    from docx import Document

    document = Document(str(path))
    builder = _Builder()

    block_iter = (
        document.iter_inner_content()
        if hasattr(document, "iter_inner_content")
        else list(document.paragraphs) + list(document.tables)
    )
    for block in block_iter:
        if hasattr(block, "text") and hasattr(block, "style"):
            text = (block.text or "").strip()
            if not text:
                continue
            level = heading_level_from_style(block.style.name or "")
            if level:
                builder.add_heading(text, level)
            elif _is_list_paragraph(block):
                builder.add_text(text, BLOCK_LIST)
            else:
                builder.add_text(text)
        else:  # 表格
            rows, table_title = _docx_table_rows(block)
            builder.add_table(rows, table_title=table_title)
    return builder.blocks


def _blocks_pdf(path: Path) -> list[dict]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
    except Exception as exc:
        raise ParseError(f"PDF 打不开：{exc}") from exc

    builder = _Builder()
    for index, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if not text:
            continue
        for line in text.splitlines():
            builder.add_text(line, page=index)
    if not builder.blocks:
        raise ParseError("PDF 无可抽取文本，可能是扫描件")
    return builder.blocks


def _blocks_xlsx(path: Path) -> list[dict]:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(str(path), read_only=True, data_only=True)
    except Exception as exc:
        raise ParseError(f"Excel 打不开：{exc}") from exc

    builder = _Builder()
    for sheet in workbook.worksheets:
        rows = [
            ["" if cell is None else str(cell).strip() for cell in row]
            for row in sheet.iter_rows(values_only=True)
        ]
        rows = [row for row in rows if any(row)]
        if len(rows) < 2:
            continue

        title, path_text, level = builder._context()
        builder.blocks.append(
            make_block(
                f"b-{len(builder.blocks) + 1:04d}",
                BLOCK_TABLE,
                level=level,
                title=title,
                path=path_text,
                page=sheet.title,
                section=sheet.title,
                rows=rows,
            )
        )
    workbook.close()
    return builder.blocks
