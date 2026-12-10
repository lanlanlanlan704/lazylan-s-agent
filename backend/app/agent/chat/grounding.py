# 回答后验核查（Grounding Check）：
# 在返回给用户前，检查回答里的具体硬事实（楼宇房间号、电话、分数/名次、百分比、
# 时刻与量化规定）是否真正出现在本轮检索原文或用户对话上下文中，不依赖额外大模型调用。

import re

from app.agent.chat.citations import is_refusal

_BUILDING_CODE = r"(?:A[1-4]|B[1-5]|C[1-2]|LAB|IC|ADM|CLK)"
_BUILDING_ROOM_RE = re.compile(
    rf"(?<![A-Za-z0-9]){_BUILDING_CODE}(?:\s*(?:[-—–]\s*|\s+|(?:教学|实验|综合)?楼?\s*))(?:\d{{3,4}}|[一二三四五六七八九十1-9]\s*[层楼])(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_STANDALONE_ROOM_RE = re.compile(r"(?<!\d)\d{3,4}\s*(?:房间|教室|实验室|办公室|室)")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:0\d{2,3}[-\s]?\d{7,8}|1[3-9]\d{9}|400[-\s]?\d{3}[-\s]?\d{4})(?!\d)"
)
_LABELED_PHONE_RE = re.compile(r"(?:电话|热线|座机|分机|联系(?:方式)?)[：:\s]*(\d{4,11})")
_SCORE_RANK_RE = re.compile(r"(?<!\d)(?:\d{3}\s*分|\d{4,6}\s*位(?:次)?)")
_PERCENT_RE = re.compile(r"(?<!\d)\d+(?:\.\d+)?\s*[%％]")
_CLOCK_RE = re.compile(r"(?<!\d)(?:[01]?\d|2[0-3])[:：][0-5]\d(?!\d)")
_QUANTITY_RE = re.compile(
    r"(?<!\d)(?:\d+(?:\.\d+)?\s*(?:学分|万元|元|学年|学期|个月|小时|学时|字以上|字)|\d{1,2}(?:\.\d+)?\s*(?:年|天))"
)

_FULLWIDTH_TRANS = str.maketrans("０１２３４５６７８９：％", "0123456789:%")
_CN_DIGIT = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CN_UNIT_RE = re.compile(
    r"([零一二两三四五六七八九十]{1,3})\s*(个月|学年|学期|小时|学时|学分|年|天|层|楼|元|分)"
)


def _cn_to_int(token: str) -> str:
    if token in _CN_DIGIT:
        return str(_CN_DIGIT[token])
    if token == "十":
        return "10"
    if len(token) == 2 and token[0] == "十" and token[1] in _CN_DIGIT:
        return str(10 + _CN_DIGIT[token[1]])
    if len(token) == 2 and token[1] == "十" and token[0] in _CN_DIGIT:
        return str(_CN_DIGIT[token[0]] * 10)
    if len(token) == 3 and token[1] == "十" and token[0] in _CN_DIGIT and token[2] in _CN_DIGIT:
        return str(_CN_DIGIT[token[0]] * 10 + _CN_DIGIT[token[2]])
    return token


def _normalize(text: str) -> str:
    """统一大小写、全半角、楼栋房间连接格式、数字与单位间空白及常见中文数字，保留不同数字串之间的分隔边界。"""
    s = (text or "").translate(_FULLWIDTH_TRANS).lower()
    s = _CN_UNIT_RE.sub(lambda m: f"{_cn_to_int(m.group(1))}{m.group(2)}", s)
    s = re.sub(r"(?<!\d)0(\d:\d{2})(?!\d)", r"\1", s)
    s = re.sub(
        r"(?<![a-z0-9])(a[1-4]|b[1-5]|c[1-2]|lab|ic|adm|clk)[\s\-—–_]*(?:(?:教学|实验|综合)?楼[\s\-—–_]*)?(\d{3,4}|[1-9]\s*[层楼])",
        lambda m: f"{m.group(1)}{re.sub(r'\\s+', '', m.group(2))}",
        s,
    )
    s = re.sub(
        r"(\d)\s+(房间|教室|实验室|办公室|室|分|位次|位|%|学分|万元|元|学年|学期|个月|小时|学时|字以上|字|年|天|层|楼)",
        r"\1\2",
        s,
    )
    return re.sub(r"[\s\-—–_]+", " ", s)


def _digits_only(text: str) -> str:
    return re.sub(r"\D", "", (text or "").translate(_FULLWIDTH_TRANS))


def extract_verifiable_claims(text: str) -> list[str]:
    """从回答正文中抽取可核对的硬事实片段（房间号、电话、分数/百分比、时刻、量化条款），按出现顺序去重。"""
    raw = text or ""
    if not raw.strip():
        return []

    spans: list[tuple[int, int, str, bool]] = []
    occupied: list[tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in occupied)

    def _add(start: int, end: int, value: str, is_phone: bool = False) -> None:
        cleaned = value.strip()
        if not cleaned or _overlaps(start, end):
            return
        occupied.append((start, end))
        spans.append((start, end, cleaned, is_phone))

    for match in _BUILDING_ROOM_RE.finditer(raw):
        _add(match.start(), match.end(), match.group(0))
    for match in _PHONE_RE.finditer(raw):
        _add(match.start(), match.end(), match.group(0), is_phone=True)
    for match in _LABELED_PHONE_RE.finditer(raw):
        _add(match.start(1), match.end(1), match.group(1), is_phone=True)
    for match in _STANDALONE_ROOM_RE.finditer(raw):
        _add(match.start(), match.end(), match.group(0))
    for match in _CLOCK_RE.finditer(raw):
        _add(match.start(), match.end(), match.group(0))
    for match in _SCORE_RANK_RE.finditer(raw):
        _add(match.start(), match.end(), match.group(0))
    for match in _PERCENT_RE.finditer(raw):
        _add(match.start(), match.end(), match.group(0))
    for match in _QUANTITY_RE.finditer(raw):
        _add(match.start(), match.end(), match.group(0))

    spans.sort(key=lambda item: item[0])
    seen: set[str] = set()
    claims: list[str] = []
    for _, _, value, _ in spans:
        key = _normalize(value)
        if key and key not in seen:
            seen.add(key)
            claims.append(value)
    return claims


def _contains_bounded(corpus: str, needle: str) -> bool:
    if not needle or not corpus:
        return False
    left = r"(?<!\d)" if needle[0].isdigit() else ""
    right = r"(?!\d)" if needle[-1].isdigit() else ""
    return bool(re.search(f"{left}{re.escape(needle)}{right}", corpus))


def _is_phone_claim(claim: str) -> bool:
    return bool(_PHONE_RE.fullmatch(claim.strip()) or re.fullmatch(r"\d{4,11}", claim.strip()))


def _claim_supported(claim: str, norm_corpus: str, digits_corpus: str) -> bool:
    if _is_phone_claim(claim):
        digits = _digits_only(claim)
        return bool(digits and _contains_bounded(digits_corpus, digits))

    norm = _normalize(claim)
    if _contains_bounded(norm_corpus, norm):
        return True

    stripped = re.sub(r"(?:以上|以下|左右)$", "", norm)
    if stripped and stripped != norm and _contains_bounded(norm_corpus, stripped):
        return True
    return False


def verify_grounding(
    answer: str,
    evidence_texts: list[str],
    *,
    context_texts: list[str] | None = None,
    active: bool = True,
) -> dict:
    """对模型最终回答做后验事实核查（Grounding Check）。

    何时使用：在调用了知识库或联网检索（含前置检索或工具调用）的问答结束时调用，
    将回答中的房间号、电话、分数、百分比、时刻与量化条款与检索原文及用户提问核对。
    纯闲聊、普通创作、拒答或无事实实体时返回 status="skipped"；
    全部具体事实均在原文或上下文中找到依据返回 "verified"；
    发现原文未出现的新增具体数据时返回 "warn" 与警告文案。
    """
    if not active or not (answer or "").strip():
        return {
            "status": "skipped",
            "checked_count": 0,
            "verified_claims": [],
            "unverified_claims": [],
            "warning": "",
        }

    claims = extract_verifiable_claims(answer)
    if not claims:
        return {
            "status": "skipped",
            "checked_count": 0,
            "verified_claims": [],
            "unverified_claims": [],
            "warning": "",
        }

    norm_evidence = _normalize("\n".join(evidence_texts or []))
    digits_evidence = _digits_only("\n".join(evidence_texts or []))
    norm_context = _normalize("\n".join(context_texts or []))
    digits_context = _digits_only("\n".join(context_texts or []))

    verified: list[str] = []
    unverified: list[str] = []
    for claim in claims:
        if _claim_supported(claim, norm_evidence, digits_evidence):
            verified.append(claim)
        elif _claim_supported(claim, norm_context, digits_context) or (
            _STANDALONE_ROOM_RE.fullmatch(claim.strip())
            and _digits_only(claim)
            and _contains_bounded(digits_context, _digits_only(claim))
        ):
            # 用户在当前问题或历史对话里自己提供的实体（含简写房号如 "C1 999" -> "999 房间"），不视为模型编造
            continue
        else:
            unverified.append(claim)

    if is_refusal(answer) and not unverified:
        return {
            "status": "skipped",
            "checked_count": 0,
            "verified_claims": [],
            "unverified_claims": [],
            "warning": "",
        }

    if unverified:
        preview = "、".join(f"`{item}`" for item in unverified[:5])
        if len(unverified) > 5:
            preview += f" 等 {len(unverified)} 项"
        warning = (
            f"> ⚠️ **核查提示**：回答中提及的 {preview} 未在本次检索到的参考资料原文中找到直接依据，"
            "具体房间号、电话或政策数据请以学校官方通知为准。"
        )
        return {
            "status": "warn",
            "checked_count": len(verified) + len(unverified),
            "verified_claims": verified,
            "unverified_claims": unverified,
            "warning": warning,
        }

    if not verified:
        return {
            "status": "skipped",
            "checked_count": 0,
            "verified_claims": [],
            "unverified_claims": [],
            "warning": "",
        }

    return {
        "status": "verified",
        "checked_count": len(verified),
        "verified_claims": verified,
        "unverified_claims": [],
        "warning": "",
    }
