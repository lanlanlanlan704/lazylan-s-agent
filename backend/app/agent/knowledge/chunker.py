# 知识库切块：按 Block 的 path 分组切块；句子打包成不超过 chunk_size 的块，相邻块保留少量重叠。

import re

from app.agent import config
from app.agent.knowledge.blocks import block_text, is_table

# 句子结束符；保留分隔符本身，避免切掉句号
_SENTENCE_RE = re.compile(r"[^。！？；\n]+[。！？；\n]?")


def _sentences(text: str) -> list[str]:
    return [item.strip() for item in _SENTENCE_RE.findall(text or "") if item.strip()]


def _hard_split(text: str, size: int) -> list[str]:
    return [text[index : index + size] for index in range(0, len(text), size)]


def split_text(text: str, size: int, overlap: int) -> list[str]:
    """把一段文本切成不超过 size 的块，块间重叠 overlap 个字符。"""
    if size <= 0:
        return [text] if text else []

    pieces: list[str] = []
    for sentence in _sentences(text):
        if len(sentence) > size:
            pieces.extend(_hard_split(sentence, size))
        else:
            pieces.append(sentence)

    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if not current:
            current = piece
            continue
        if len(current) + len(piece) <= size:
            current += piece
        else:
            chunks.append(current)
            tail = current[-overlap:] if overlap > 0 else ""
            current = (tail + piece)[-size:]
    if current:
        chunks.append(current)

    return [chunk for chunk in chunks if chunk.strip()]


def build_parent_chunks(blocks: list[dict]) -> list[dict]:
    """按 path 聚合父块：返回 [{parent_index, path, section, text, is_table}]。

    同 path 的 paragraph / list 顺序拼接，累计到 KNOWLEDGE_PARENT_CHUNK_SIZE 封顶；
    表格整表单独成父块（以完整表格行为原子边界），不与正文混在一个父块。
    """
    parent_size = config.knowledge_parent_chunk_size()
    parents: list[dict] = []
    cursor: dict[str, int] = {}

    def new_parent(block: dict, text: str, table: bool) -> int:
        parents.append(
            {
                "parent_index": len(parents),
                "path": block.get("path") or "",
                "section": block.get("section") or "",
                "text": text,
                "is_table": table,
            }
        )
        return len(parents) - 1

    for block in blocks:
        text = block_text(block).strip()
        if not text:
            continue
        table = is_table(block)
        if table:
            new_parent(block, text, True)
            continue

        key = block.get("path") or block.get("section") or ""
        index = cursor.get(key)
        if index is None or len(parents[index]["text"]) + len(text) + 1 > parent_size:
            index = new_parent(block, text, False)
            cursor[key] = index
        else:
            parents[index]["text"] += "\n" + text
        if not parents[index]["section"] and block.get("section"):
            parents[index]["section"] = block["section"]
    return parents


def build_child_chunks(parents: list[dict], version_label: str = "") -> list[dict]:
    """把父块切成检索用子块，返回 [{parent_index, chunk_index, path, section, content, search_text, chunk_type}]。

    文本父块按句打包切到 KNOWLEDGE_CHILD_CHUNK_SIZE；表格父块按表头 + 每组 N 行切，
    每个表格子块首行重复表头。search_text 只拼不可变版本头（标题/版次/path 由调用方补标题）。
    """
    child_size = config.knowledge_child_chunk_size()
    child_overlap = min(config.knowledge_child_chunk_overlap(), max(0, child_size - 1))
    table_rows_per_chunk = config.knowledge_table_rows_per_chunk()

    chunks: list[dict] = []
    for parent in parents:
        if parent["is_table"]:
            lines = [line for line in parent["text"].split("\n") if line.strip()]
            header = lines[0] if lines else ""
            body = lines[1:] if len(lines) > 1 else lines
            if not body:
                body = [header]
            for start in range(0, len(body), table_rows_per_chunk):
                group = body[start : start + table_rows_per_chunk]
                content = "\n".join([header] + group) if header and header not in group else "\n".join(group)
                chunks.append(
                    {
                        "parent_index": parent["parent_index"],
                        "chunk_index": len(chunks),
                        "path": parent["path"],
                        "section": parent["section"],
                        "content": content,
                        "chunk_type": "table_row",
                        "version_label": version_label,
                    }
                )
            continue

        for piece in split_text(parent["text"], child_size, child_overlap):
            chunks.append(
                {
                    "parent_index": parent["parent_index"],
                    "chunk_index": len(chunks),
                    "path": parent["path"],
                    "section": parent["section"],
                    "content": piece,
                    "chunk_type": "text",
                    "version_label": version_label,
                }
            )
    return chunks


def split_blocks(blocks: list[dict], size: int, overlap: int) -> list[dict]:
    """把清洗后的 Block 按 path 分组切成 [{section, content, path, is_table}]。

    同一 path 的段落顺序拼接后再切；表格单独切，不与正文混切。
    """
    groups: list[dict] = []
    index: dict[str, int] = {}

    for block in blocks:
        table = is_table(block)
        text = block_text(block).strip()
        if not text:
            continue
        # 表格永远独立成组，其余按 path 聚合
        key = f"table:{block.get('block_id')}" if table else f"text:{block.get('path') or block.get('section') or ''}"
        if key not in index:
            index[key] = len(groups)
            groups.append(
                {
                    # 组内第一块的 section 可能为空（标题块），取第一个非空值
                    "section": block.get("section") or "",
                    "path": block.get("path") or "",
                    "is_table": table,
                    "texts": [],
                }
            )
        elif not groups[index[key]]["section"] and block.get("section"):
            groups[index[key]]["section"] = block["section"]
        groups[index[key]]["texts"].append(text)

    chunks: list[dict] = []
    for group in groups:
        merged = "\n".join(group["texts"])
        for content in split_text(merged, size, overlap):
            chunks.append(
                {
                    "section": group["section"],
                    "path": group["path"],
                    "content": content,
                    "is_table": group["is_table"],
                }
            )
    return chunks


def chunk_document(doc: dict) -> list[dict]:
    """把一篇知识库文档切成带元数据的块。"""
    size = config.knowledge_chunk_size()
    overlap = config.knowledge_chunk_overlap()
    chunks = split_text(doc.get("content", ""), size, overlap)

    return [
        {
            "id": f"{doc['doc_id']}#{index}",
            "doc_id": doc["doc_id"],
            "title": doc.get("title", ""),
            "content": content,
            "chunk_index": index,
            "source": "builtin",
            "section": "",
            "keywords": list(doc.get("keywords", [])),
        }
        for index, content in enumerate(chunks)
    ]


def chunk_documents(docs: list[dict]) -> list[dict]:
    chunks: list[dict] = []
    for doc in docs:
        chunks.extend(chunk_document(doc))
    return chunks
