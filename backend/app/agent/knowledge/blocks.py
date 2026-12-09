# Block IR：解析阶段的结构化中间态。
# 解析只负责“认清版面”，清洗只改 text/rows，切块只读 Block，不再重新解析原文。

import re

BLOCK_HEADING = "heading"
BLOCK_PARAGRAPH = "paragraph"
BLOCK_TABLE = "table"
BLOCK_LIST = "list"

_TEXT_TYPES = {BLOCK_HEADING, BLOCK_PARAGRAPH, BLOCK_LIST}


def make_block(
    block_id: str,
    block_type: str,
    *,
    level: int = 0,
    title: str = "",
    path: str = "",
    page: int | str = "",
    section: str = "",
    text: str = "",
    rows: list[list[str]] | None = None,
    table_title: str = "",
) -> dict:
    """构造一个 Block；table 块用 rows，其余块用 text。"""
    return {
        "block_id": block_id,
        "type": block_type,
        "level": level,
        "title": title,
        "path": path,
        "page": page,
        "section": section,
        "text": text,
        "rows": rows,
        "table_title": table_title,
    }


def is_table(block: dict) -> bool:
    return block.get("type") == BLOCK_TABLE


def rows_to_lines(rows: list[list[str]] | None) -> str:
    """表格转成「列名: 值」的平铺行，第一行当表头；只有一行时按原值平铺。"""
    if not rows:
        return ""
    if len(rows) == 1:
        cells = [str(cell).strip() for cell in rows[0] if str(cell).strip()]
        return "；".join(cells)
    headers = ["" if cell is None else str(cell).strip() for cell in rows[0]]
    lines: list[str] = []
    for row in rows[1:]:
        pairs = [
            f"{(headers[index] if index < len(headers) else '') or f'列{index + 1}'}: {str(value).strip()}"
            for index, value in enumerate(row)
            if value not in (None, "")
        ]
        if pairs:
            lines.append("；".join(pairs))
    return "\n".join(lines)


def block_text(block: dict) -> str:
    """块的正文文本；表格按表头展开成行。"""
    if is_table(block):
        return rows_to_lines(block.get("rows"))
    return block.get("text", "") or ""


_HEADING_NO_RE = re.compile(r"(\d+)\s*$")


def heading_level_from_style(style_name: str) -> int:
    """从 docx 样式名取标题层级：Heading 2 / 标题 2 → 2；不是标题返回 0。"""
    name = (style_name or "").strip().lower()
    if not (name.startswith("heading") or name.startswith("标题")):
        return 0
    match = _HEADING_NO_RE.search(name)
    return int(match.group(1)) if match else 1
