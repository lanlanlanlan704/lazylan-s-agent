# 联网结果的相关性过滤：只保留与本校且与当前问题相关的条目。
# 不做过滤时，"图书馆几点关门"会搜回宁波、北京的图书馆时间，或凑出无关校内新闻污染依据。

import logging
import re

from app.agent import config

logger = logging.getLogger(__name__)


def school_markers() -> tuple[str, ...]:
    """本校关键词：校名 + 校区名，命中任一即视为校内相关。

    每次调用时读取配置，部署到不同学校只需改 APP_SCHOOL_NAME / APP_CAMPUS_NAME。
    """
    return tuple({config.school_name(), config.campus_name()})

# 明显是其它城市的公共机构页面，且不含本校关键词时直接丢弃
OTHER_CITY_MARKERS = (
    "宁波图书馆",
    "杭州图书馆",
    "北京图书馆",
    "国家图书馆",
    "上海图书馆",
    "温州图书馆",
    "绍兴图书馆",
    "嘉兴图书馆",
    "湖州图书馆",
    "金华图书馆",
)

_STOPWORDS = frozenset(
    {
        "学校",
        "请问",
        "什么",
        "哪个",
        "哪些",
        "哪里",
        "在哪",
        "怎么",
        "怎样",
        "如何",
        "多少",
        "多少钱",
        "几点",
        "何时",
        "什么时候",
        "有没有",
        "是不是",
        "可以",
        "能不能",
        "需要",
        "应该",
        "今天",
        "明天",
        "现在",
        "一下",
    }
)


def _text_of(item: dict) -> str:
    return " ".join(
        str(item.get(key) or "") for key in ("title", "url", "summary", "snippet")
    ).lower()


def _topic_tokens(question: str) -> list[str]:
    """提取提问中的核心主题词（剥离校名与常见疑问词），用于校验网页是否真的在回答该问题。"""
    cleaned = (question or "").strip()
    if not cleaned:
        return []
    for marker in school_markers():
        cleaned = re.sub(re.escape(marker), " ", cleaned, flags=re.IGNORECASE)

    tokens: list[str] = []
    try:
        import jieba

        raw_tokens = jieba.lcut(cleaned)
    except Exception:
        raw_tokens = re.findall(r"[a-zA-Z0-9]{2,}|[\u4e00-\u9fff]{2,}", cleaned)

    for tok in raw_tokens:
        word = tok.strip().lower()
        if len(word) < 2 or word in _STOPWORDS:
            continue
        if not re.search(r"[a-z0-9\u4e00-\u9fff]", word):
            continue
        if word not in tokens:
            tokens.append(word)
    return tokens


def _matches_topic(text: str, tokens: list[str]) -> bool:
    if not tokens:
        return True
    for tok in tokens:
        if tok in text:
            return True
        if len(tok) >= 4:
            for idx in range(len(tok) - 1):
                if tok[idx : idx + 2] in text:
                    return True
    return False


def is_relevant(item: dict, question: str = "") -> bool:
    """判断一条搜索结果是否可以作为本校相关的依据。

    规则（宁可少留不可错留）：
    1. 命中其它城市机构且不含本校关键词 → 不相关；
    2. 文本里必须命中校名/校区关键词；
    3. 当问题可提取出主题实词时，结果标题/摘要必须至少命中其中一个主题词，
       防止"学校运动会新闻"污染宿舍/制度等无关提问的依据。
    """
    text = _text_of(item)
    has_school = any(marker.lower() in text for marker in school_markers())

    if any(marker.lower() in text for marker in OTHER_CITY_MARKERS) and not has_school:
        return False
    if not has_school:
        return False

    tokens = _topic_tokens(question)
    if tokens and not _matches_topic(text, tokens):
        return False
    return True


def filter_results(results: list[dict], question: str = "") -> list[dict]:
    """逐条过滤；被丢弃的条目只记数量，不打印正文。"""
    kept = [item for item in results if is_relevant(item, question)]
    dropped = len(results) - len(kept)
    if dropped:
        logger.info("联网结果过滤：保留 %s 条，丢弃 %s 条无关结果", len(kept), dropped)
    return kept
