# 录取分数查询能力：不依赖 FastAPI，HTTP 路由和聊天工具共用。

from app.agent import config
from app.agent.admission import data


def available_provinces() -> list[str]:
    """已收录数据的省份列表。"""
    return sorted({record["province"] for record in data.RECORDS})


# 省名常见后缀与口语填充词，用来判断"这句话是不是在回答地区"
_PROVINCE_SUFFIXES = ("壮族自治区", "回族自治区", "维吾尔自治区", "特别行政区", "自治区", "省", "市")
_FILLERS = ("我是", "我", "来自", "在", "是", "的", "考生", "地区", "省份", "这边")


def normalize_province(name: str) -> str:
    """把「浙江省」「广西壮族自治区」这类写法归一成简称。"""
    text = (name or "").strip()
    for suffix in _PROVINCE_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            return text[: -len(suffix)]
    return text


def _looks_like_region(text: str) -> bool:
    """整句是不是在说地区：去掉省名和口语填充词后应该什么都不剩。

    「浙江省」「我是浙江的」算；「浙江有什么好玩」不算。
    """
    rest = text
    for province in data.ALL_PROVINCES:
        rest = rest.replace(province, "")
    for filler in _FILLERS:
        rest = rest.replace(filler, "")
    return not rest.strip(" ，,。.！!？?~")


def query(province: str = "", year: int = 0, major: str = "") -> dict:
    """查询本校近年各省录取分数。

    用户问本校录取分数、分数线、招生分数时使用。
    province 传省份简称（如「浙江」「河南」）；留空返回全部已收录记录。
    year 传年份（如 2024）；留空返回该省全部年份。
    major 传专业名（如「计算机科学与技术」）；留空只返回院校级最低分。
    省份不在全国行政区列表里、或问的专业没有收录时抛 ValueError，由调用方翻译成业务错误。
    """
    target = normalize_province(province)
    if target and target not in data.ALL_PROVINCES:
        raise ValueError(
            f"没有收录「{target}」，已收录的省份：{'、'.join(available_provinces())}"
        )

    records = data.RECORDS + data.MAJOR_RECORDS
    scoped = [
        record
        for record in records
        if (not target or record["province"] == target)
        and (not year or record["year"] == year)
    ]

    keyword = (major or "").strip()
    if keyword:
        items = [r for r in scoped if r.get("major") and keyword in r["major"]]
        if not items:
            names = "、".join(sorted({r["major"] for r in scoped if r.get("major")})) or "无"
            raise ValueError(
                f"{target or '全部省份'}没有收录「{keyword}」的分专业数据；已收录的专业：{names}"
            )
    else:
        # 没问专业：只给院校最低分，避免一次吐几十条
        items = [r for r in scoped if not r.get("major")]

    present_years = sorted({item["year"] for item in scoped})
    # 只在没按年份过滤时提示"缺哪几年"，否则每年都会把其它年份列成缺失
    missing_years = (
        [y for y in data.YEAR_RANGE if y not in present_years]
        if target and not year
        else []
    )
    majors = sorted({r["major"] for r in scoped if r.get("major")})

    return {
        "school": config.school_name(),
        "disclaimer": data.DISCLAIMER,
        "updated_at": data.UPDATED_AT,
        "province": target or None,
        "year": year or None,
        "major": keyword or None,
        "items": items,
        "majors": majors,
        "available_provinces": available_provinces(),
        "missing_years": missing_years,
    }


ADMISSION_KEYWORDS = ("录取", "分数线", "招生", "投档", "多少分", "能上")


def is_admission_question(question: str) -> bool:
    """判断这句提问是不是在问录取分数。

    除了关键词，整句就是省份名也要认——用户被追问"哪个地区"后，
    可能回「浙江」，也可能回「浙江省」「我是浙江的」，都要接得住。
    """
    text = (question or "").strip()
    if not text:
        return False
    if any(word in text for word in ADMISSION_KEYWORDS):
        return True
    if normalize_province(text) in data.ALL_PROVINCES:
        return True
    return len(text) <= 12 and _looks_like_region(text)
