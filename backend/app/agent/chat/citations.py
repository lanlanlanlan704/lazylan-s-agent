# 引用标记剥离与真实依据过滤：
# 1. 从流式回答末尾剥离 [[CITE:...]]，避免协议标记泄露给用户
# 2. 按模型声明或拒答兜底过滤候选依据，只保留真用到的来源

import re

_PREFIX = "[[CITE:"
_MAX_TAG_LEN = 128
REFUSAL_MARKERS = (
    "没有相关信息",
    "没有查询到",
    "没有查到",
    "未查询到",
    "未查到",
    "未找到",
    "没有找到",
    "未能查到",
    "暂未查到",
    "知识库中没有",
    "知识库里没有",
    "无法确定",
    "信息不足",
    "无可参考",
)


def is_refusal(text: str) -> bool:
    """判断回答是否为明确拒答 / 说明未查到。"""
    raw = text or ""
    return any(marker in raw for marker in REFUSAL_MARKERS)


class CitationTagStripper:
    """流式输出中实时剥离 `[[CITE:...]]` 标记，普通文字零延迟输出。"""

    def __init__(self) -> None:
        self._buf = ""
        self._in_tag = False
        self.cited_refs: list[str] | None = None

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buf += chunk
        out: list[str] = []

        while self._buf:
            if self._in_tag:
                end = self._buf.find("]]")
                if end >= 0:
                    self._parse_refs(self._buf[:end])
                    self._buf = self._buf[end + 2 :]
                    self._in_tag = False
                    continue
                if len(self._buf) > _MAX_TAG_LEN:
                    # 异常未闭合标记：安全退回正文，避免死缓冲
                    out.append(_PREFIX + self._buf)
                    self._buf = ""
                    self._in_tag = False
                break

            idx = self._buf.upper().find(_PREFIX)
            if idx >= 0:
                before = self._buf[:idx]
                if before:
                    out.append(before)
                self._buf = self._buf[idx + len(_PREFIX) :]
                self._in_tag = True
                continue

            hold = _partial_prefix_len(self._buf)
            safe = self._buf[: len(self._buf) - hold] if hold else self._buf
            self._buf = self._buf[len(safe) :]
            if safe:
                out.append(safe)
            break

        return "".join(out)

    def flush(self) -> str:
        if not self._buf:
            return ""
        rest = self._buf
        self._buf = ""
        if self._in_tag:
            self._in_tag = False
            return _PREFIX + rest
        return rest

    def _parse_refs(self, raw: str) -> None:
        items = [part.strip().upper() for part in re.split(r"[,，\s]+", raw) if part.strip()]
        self.cited_refs = items


def _partial_prefix_len(text: str) -> int:
    upper = text.upper()
    max_len = min(len(upper), len(_PREFIX) - 1)
    for size in range(max_len, 0, -1):
        if upper.endswith(_PREFIX[:size]):
            return size
    return 0


def _clean_source(item: dict) -> dict:
    return {k: v for k, v in item.items() if k != "ref"}


def resolve_turn_sources(
    candidates: dict[str, dict],
    cited_refs: list[str] | None,
    answer_text: str,
) -> list[dict]:
    """按模型实际引用过滤候选依据。

    - 若回答明确表示未查到/无法确定（即使误带了引用标签）→ 返回 `[]`；
    - 若模型显式输出了 `[[CITE:NONE]]` → 返回 `[]`；
    - 若模型输出了 `[[CITE:K1,W1]]` → 仅保留非 `low_confidence` 的对应条目（显式引用也不得放行低置信噪声）；
    - 若模型未输出引用标记：同样过滤掉 `low_confidence` 噪声。
    """
    if not candidates or is_refusal(answer_text):
        return []

    if cited_refs is not None:
        if not cited_refs or "NONE" in cited_refs:
            return []
        selected: list[dict] = []
        seen: set[str] = set()
        for ref in cited_refs:
            item = candidates.get(ref)
            if item and ref not in seen and not item.get("low_confidence"):
                seen.add(ref)
                selected.append(_clean_source(item))
        return selected

    return [
        _clean_source(item)
        for item in candidates.values()
        if not item.get("low_confidence")
    ]
