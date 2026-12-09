# 数据清洗层：字符归一化、页眉页脚/页码剔除、目录页过滤、软换行合并、空白页与扫描件拦截。
# 契约：只修改 block 的 text / rows 或剔除整块，不得修改 level / path / type / page。
# 返回 (blocks, summary)，summary 即 ingest_summary 的质量报告骨架。

import re

from app.agent import config
from app.agent.knowledge.blocks import (
    BLOCK_LIST,
    BLOCK_PARAGRAPH,
    BLOCK_TABLE,
    block_text,
    is_table,
    rows_to_lines,
)

_PUA_RE = re.compile(r"[-﻿​‌‍]")
_CID_RE = re.compile(r"\(cid:\d+\)")
_CJK_GAP_RE = re.compile(r"(?<=[一-鿿])[ \t]+(?=[一-鿿])")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")

_PAGE_NO_RE = re.compile(r"^(第\s*\d+\s*页|-{0,1}\s*\d+\s*-{0,1})$")
_ISO_PAGE_RE = re.compile(r"^-{1,2}\s*\d+\s*-{1,2}$")
_DIGITS_RE = re.compile(r"\d+")

_LEADER_RE = re.compile(r"(\.{3,}|·{3,}|-{3,}|…{2,})\s*\d+\s*$")
_TOC_HEAD_RE = re.compile(r"^目\s*录$")

_SENTENCE_END = set("。！？；：.!?;:")
_NUMBERED_RE = re.compile(r"^(\d+[.、)]|[一二三四五六七八九十]+、|#{1,6}\s)")
_MULTICOL_RE = re.compile(r"\S\s{3,}\S")

_SCANNED_MIN_TOTAL = 100
_SCANNED_MIN_PAGE = 30
_SCANNED_PAGE_RATIO = 0.8
_BLANK_PAGE_CHARS = 15


def clean_blocks(blocks: list[dict], source_type: str = "") -> tuple[list[dict], dict]:
    """清洗 Block 列表，返回 (cleaned_blocks, summary)。

    summary 字段：pages / blocks_raw / blocks_clean / raw_chars / clean_chars /
    retain_ratio / dropped_header_lines / dropped_toc_pages / dropped_toc_lines /
    dropped_blank_pages / merged_soft_lines / tables_extracted / truncated / warnings。

    页眉 / 目录页 / 空白页 / 扫描件这几条规则依赖分页信息，只对 PDF 生效；
    docx / md / txt 没有可靠页码，改用不依赖页码的「目录行」判定，
    并跳过页眉（docx 页眉不在正文树里，源头就没进来）与空白页 / 扫描件规则。
    """
    paginated = source_type == "pdf"
    raw_chars = sum(len(block_text(block)) for block in blocks)
    cleaned = [dict(block) for block in blocks]

    for block in cleaned:
        if is_table(block):
            block["rows"] = _normalize_rows(block.get("rows") or [])
        else:
            block["text"] = normalize_text(block.get("text", ""))

    dropped_header_lines = _drop_headers(cleaned) if paginated else 0
    if paginated:
        dropped_toc_pages, toc_pages = _drop_toc(cleaned)
        dropped_toc_lines = 0
    else:
        # 非 PDF 没有页码，改用「目录行」判定（docx/md/txt 的目录是普通段落）
        dropped_toc_pages, toc_pages = 0, set()
        dropped_toc_lines = _drop_toc_lines(cleaned)
    dropped_blank_pages = _drop_blank_pages(cleaned, toc_pages) if paginated else 0
    merged_soft_lines = _merge_soft_lines(cleaned)

    cleaned = [block for block in cleaned if _has_content(block)]
    clean_chars = sum(len(block_text(block)) for block in cleaned)

    warnings: list[str] = _check_scanned(cleaned) if paginated else []
    retain_ratio = (clean_chars / raw_chars) if raw_chars else 1.0
    if clean_chars == 0:
        warnings.append("清洗后没有任何有效正文")

    threshold = config.knowledge_clean_min_retain_ratio()
    if raw_chars and retain_ratio < threshold:
        warnings.append(
            f"retain_ratio {retain_ratio:.2f} 低于阈值 {threshold:.2f}"
        )

    summary = {
        "pages": _count_pages(cleaned),
        "blocks_raw": len(blocks),
        "blocks_clean": len(cleaned),
        "raw_chars": raw_chars,
        "clean_chars": clean_chars,
        "retain_ratio": round(retain_ratio, 3),
        "dropped_header_lines": dropped_header_lines,
        "dropped_toc_pages": dropped_toc_pages,
        "dropped_toc_lines": dropped_toc_lines,
        "dropped_blank_pages": dropped_blank_pages,
        "merged_soft_lines": merged_soft_lines,
        "tables_extracted": sum(1 for block in cleaned if is_table(block)),
        "truncated": False,
        "warnings": warnings,
    }
    return cleaned, summary


def normalize_text(text: str) -> str:
    """字符与排版归一化：剥私用区、去 cid、汉字间空格、压缩空行。"""
    text = _PUA_RE.sub("", text or "")
    text = _CID_RE.sub("", text)
    text = _normalize_fullwidth(text)
    text = _CJK_GAP_RE.sub("", text)
    text = _MULTI_BLANK_RE.sub("\n\n", text)
    return text.strip()


def _normalize_fullwidth(text: str) -> str:
    """全角英数与紧邻 ASCII 的全角括号转半角，中文标点保留。"""
    chars = []
    for char in text:
        code = ord(char)
        if code == 0x3000:
            chars.append(" ")
        elif 0xFF01 <= code <= 0xFF5E:
            chars.append(chr(code - 0xFEE0))
        else:
            chars.append(char)
    return "".join(chars)


def _normalize_rows(rows: list[list[str]]) -> list[list[str]]:
    return [
        [normalize_text("" if cell is None else str(cell)) for cell in row]
        for row in rows
    ]


def _page_key(block: dict):
    return block.get("page", "")


def _drop_headers(blocks: list[dict]) -> int:
    """剔除高频重复的页眉页脚短行与页码行；只作用于非 table 块。"""
    # 候选行：每页首尾各 2 行内、长度 <= 40 的文本行
    candidates: dict[str, set] = {}
    pages_order: dict[str, list[str]] = {}
    for block in blocks:
        if is_table(block):
            continue
        page = _page_key(block)
        pages_order.setdefault(str(page), [])
        for line in (block.get("text") or "").split("\n"):
            line = line.strip()
            if not line or len(line) > 40:
                continue
            if line not in pages_order[str(page)]:
                pages_order[str(page)].append(line)

    for page, lines in pages_order.items():
        for line in lines[:2] + lines[-2:]:
            key = _DIGITS_RE.sub("#", line)
            candidates.setdefault(key, set()).add(page)

    total_pages = max(1, len(pages_order))
    min_pages = config.knowledge_header_min_pages()
    min_ratio = config.knowledge_header_min_ratio()
    header_keys = {
        key
        for key, pages in candidates.items()
        if len(pages) >= min_pages and len(pages) / total_pages >= min_ratio
    }

    dropped = 0
    kept_header_keys: set[str] = set()
    for block in blocks:
        if is_table(block):
            continue
        kept_lines = []
        for line in (block.get("text") or "").split("\n"):
            stripped = line.strip()
            if not stripped:
                kept_lines.append(line)
                continue
            if _PAGE_NO_RE.match(stripped) or _ISO_PAGE_RE.match(stripped):
                dropped += 1
                continue
            header_key = _DIGITS_RE.sub("#", stripped)
            if header_key in header_keys:
                # 重复出现的页眉 / 续页表题只保留第一处，避免整条信息丢失
                if header_key in kept_header_keys:
                    dropped += 1
                    continue
                kept_header_keys.add(header_key)
            kept_lines.append(line)
        block["text"] = "\n".join(kept_lines).strip()
    return dropped


def _drop_toc(blocks: list[dict]) -> tuple[int, set]:
    """过滤目录页（依赖页码的 PDF 版）：引导符占比高，或首行是「目录」且后续多为目录行。"""
    grouped: dict[str, list[dict]] = {}
    for block in blocks:
        if is_table(block):
            continue
        grouped.setdefault(str(_page_key(block)), []).append(block)

    page_ratio = config.knowledge_toc_ratio()
    header_ratio = config.knowledge_toc_header_ratio()
    dropped_pages: set = set()
    for page, page_blocks in grouped.items():
        lines = [
            line.strip()
            for block in page_blocks
            for line in (block.get("text") or "").split("\n")
            if line.strip()
        ]
        if not lines:
            continue
        leader_hits = sum(1 for line in lines if _LEADER_RE.search(line))
        if leader_hits / len(lines) >= page_ratio:
            dropped_pages.add(page)
            continue
        if _TOC_HEAD_RE.match(lines[0]) and len(lines) >= 3:
            numbered = sum(
                1 for line in lines[1:] if _LEADER_RE.search(line) or line[-1].isdigit()
            )
            if numbered / (len(lines) - 1) >= header_ratio:
                dropped_pages.add(page)

    if dropped_pages:
        blocks[:] = [
            block
            for block in blocks
            if is_table(block) or str(_page_key(block)) not in dropped_pages
        ]
    return len(dropped_pages), dropped_pages


def _drop_toc_lines(blocks: list[dict]) -> int:
    """过滤目录行（不依赖页码的 docx / md / txt 版）。

    PDF 可以按「整页占比」判定，其余格式没有页码，改用两个不依赖页的信号：

    1. 首行单独是「目录」——只删这一行标题，不动后续正文；
    2. 连续的「标题 + 引导符 + 页码」行（跨块统计）——整段删掉。

    第 2 条要跨块统计：docx 解析时每个段落是一个块，目录条目各自成块，
    在单个块内数连续行永远数不到 3。

    两个判据都比 PDF 版保守：连续段要求 ≥3 行同型，避免正文里偶然出现的省略号被误删。
    """
    minimum_run = 3

    # 逐块拆成行，记录每行属于哪个块，便于回填
    flat: list[tuple[int, int, str]] = []  # (块下标, 行下标, 行文本)
    for block_index, block in enumerate(blocks):
        if is_table(block):
            continue
        for line_index, line in enumerate((block.get("text") or "").split("\n")):
            flat.append((block_index, line_index, line))

    drop_lines: set[tuple[int, int]] = set()

    # 判据 1：孤立的「目录」标题行
    for block_index, line_index, line in flat:
        if _TOC_HEAD_RE.match(line.strip()):
            drop_lines.add((block_index, line_index))

    # 判据 2：跨块统计连续目录行
    run: list[tuple[int, int]] = []
    for block_index, line_index, line in flat:
        if _is_toc_line(line.strip()):
            run.append((block_index, line_index))
            continue
        if len(run) >= minimum_run:
            drop_lines.update(run)
        run = []
    if len(run) >= minimum_run:
        drop_lines.update(run)

    if not drop_lines:
        return 0

    result: list[dict] = []
    for block_index, block in enumerate(blocks):
        if is_table(block):
            result.append(block)
            continue
        kept = [
            line
            for line_index, line in enumerate((block.get("text") or "").split("\n"))
            if (block_index, line_index) not in drop_lines
        ]
        text = "\n".join(kept).strip()
        if text:
            block["text"] = text
            result.append(block)
    blocks[:] = result
    return len(drop_lines)


def _is_toc_line(line: str) -> bool:
    """一行是否像目录项：有引导符 + 行尾页码。"""
    if not line:
        return False
    return bool(_LEADER_RE.search(line))


def _drop_blank_pages(blocks: list[dict], skip_pages: set) -> int:
    """先剥页眉再判空白：单页有效正文 < 15 字的空白页静默丢弃。

    整篇都是短页时不执行（那属于扫描件/水印判定，交给 _check_scanned），
    避免把本来就小的文件整篇删空。
    """
    grouped: dict[str, int] = {}
    for block in blocks:
        if is_table(block):
            continue
        page = str(_page_key(block))
        grouped[page] = grouped.get(page, 0) + len(block.get("text", "").strip())

    blank = {page for page, chars in grouped.items() if chars < _BLANK_PAGE_CHARS}
    if not blank or len(blank) >= len(grouped):
        return 0
    blocks[:] = [
        block
        for block in blocks
        if is_table(block) or str(_page_key(block)) not in blank
    ]
    return len(blank)


def _looks_like_table_rows(lines: list[str]) -> bool:
    """PDF 表格识别落地前的守卫：连续多列行不是段落换行。"""
    return sum(1 for line in lines if _MULTICOL_RE.search(line)) >= 3


def _merge_soft_lines(blocks: list[dict]) -> int:
    """软换行合并：仅对 paragraph / list，跳过表格与疑似表格行。"""
    merged = 0
    for block in blocks:
        if block.get("type") not in (BLOCK_PARAGRAPH, BLOCK_LIST):
            continue
        lines = [line.strip() for line in (block.get("text") or "").split("\n") if line.strip()]
        if len(lines) < 2 or _looks_like_table_rows(lines):
            continue
        result = [lines[0]]
        for line in lines[1:]:
            previous = result[-1]
            if previous and previous[-1] not in _SENTENCE_END and not _NUMBERED_RE.match(line):
                result[-1] = previous + line
                merged += 1
            else:
                result.append(line)
        block["text"] = "\n".join(result)
    return merged


def _has_content(block: dict) -> bool:
    if is_table(block):
        return bool(rows_to_lines(block.get("rows")))
    return bool((block.get("text") or "").strip())


def _count_pages(blocks: list[dict]) -> int:
    return len({str(_page_key(block)) for block in blocks}) or (1 if blocks else 0)


def _check_scanned(blocks: list[dict]) -> list[str]:
    """扫描件/水印判定：全篇有效正文过少或绝大多数页面为空。"""
    texts = [block.get("text", "") for block in blocks if not is_table(block)]
    total = sum(len(text.strip()) for text in texts)
    if not texts:
        return ["清洗后没有任何有效正文"] if not blocks else []

    grouped: dict[str, int] = {}
    for block in blocks:
        if is_table(block):
            continue
        page = str(_page_key(block))
        grouped[page] = grouped.get(page, 0) + len(block.get("text", "").strip())

    thin = sum(1 for chars in grouped.values() if chars < _SCANNED_MIN_PAGE)
    warnings = []
    if total < _SCANNED_MIN_TOTAL:
        warnings.append(f"全篇有效正文仅 {total} 字，疑似扫描件或纯水印文档")
    elif grouped and thin / len(grouped) >= _SCANNED_PAGE_RATIO:
        warnings.append(f"{thin}/{len(grouped)} 页有效正文过少，疑似扫描件")
    return warnings


def is_scanned(summary: dict) -> bool:
    """summary 中的告警是否足以判定为不可入库的扫描件。"""
    return any("疑似扫描件" in item for item in summary.get("warnings") or [])
