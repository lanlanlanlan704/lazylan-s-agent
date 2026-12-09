# 联网结果的相关性过滤：只保留与浙江科技大学相关的条目。
# 不做过滤时，"图书馆几点关门"会搜回宁波、北京的图书馆时间，既误导模型又污染前端依据。

import logging
import re

logger = logging.getLogger(__name__)

# 校名/校区的多种写法；命中任一即视为校内相关
SCHOOL_MARKERS = (
    "浙江科技大学",
    "浙江科技学院",
    "浙科大",
    "zust",
    "小和山",
    "安吉校区",
)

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


def _text_of(item: dict) -> str:
    return " ".join(
        str(item.get(key) or "") for key in ("title", "url", "summary", "snippet")
    ).lower()


def is_relevant(item: dict, question: str = "") -> bool:
    """判断一条搜索结果是否可以作为浙科相关的依据。

    规则（宁可少留不可错留）：
    1. 文本里命中校名 / 校区关键词 → 相关；
    2. 命中"其它城市图书馆"这类明确外校/外地机构 → 不相关；
    3. 问题里明确提到学校（本校 / 浙科 / 小和山等）时，结果也必须至少命中考勤标记；
    4. 其余无法判断的，视为不相关——学校专属问题不拿外地信息充数。
    """
    text = _text_of(item)
    asked_about_school = any(marker.lower() in (question or "").lower() for marker in SCHOOL_MARKERS)

    if any(marker.lower() in text for marker in SCHOOL_MARKERS):
        return True
    if any(marker.lower() in text for marker in OTHER_CITY_MARKERS):
        return False
    if asked_about_school:
        return False
    # 问题没提学校、结果也没命中任何城市机构：保守起见仍不采用，
    # 因为本模块只回答校园问题，外地通用信息由模型自带常识覆盖。
    return False


def filter_results(results: list[dict], question: str = "") -> list[dict]:
    """逐条过滤；被丢弃的条目只记数量，不打印正文。"""
    kept = [item for item in results if is_relevant(item, question)]
    dropped = len(results) - len(kept)
    if dropped:
        logger.info("联网结果过滤：保留 %s 条，丢弃 %s 条无关结果", len(kept), dropped)
    return kept
