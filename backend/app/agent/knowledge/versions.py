# 时间版本工具：年级/日期归一化、窗口判断、文档族 ID 派生。
# 纯函数，不碰数据库，便于单独测试。

import datetime
import hashlib
import re

DEFAULT_TIMEZONE = "Asia/Shanghai"

_COMPARE_RE = re.compile(r"(对比|区别|差异|变化|演变|以前|往年|历年|旧版|老版|历史版本|和.{0,8}比)")

_GRADE_RE = re.compile(r"^(\d{2}|\d{4})\s*级?$")
_GROUP_STRIP_RE = re.compile(
    r"(20\d{2}\s*年?\s*(级|届|度|版)?|20\d{2}\s*年?\s*(修订版|试行版)"
    r"|第?[一二三四五六七八九十\d]+版|v\d+(\.\d+)?|修订版|试行版|年度报表|报表)"
)

_DATE_RE = re.compile(r"^(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?$")

STATUS_PUBLISHED = "published"
STATUS_ARCHIVED = "archived"
STATUS_DEPRECATED = "deprecated"
VALID_STATUS = {STATUS_PUBLISHED, STATUS_ARCHIVED, STATUS_DEPRECATED}

REPLACE_PARALLEL = "parallel"
REPLACE_SUPERSEDE = "supersede"
REPLACE_OVERWRITE = "overwrite"
VALID_REPLACE_MODES = {REPLACE_PARALLEL, REPLACE_SUPERSEDE, REPLACE_OVERWRITE}


class VersionError(Exception):
    """版本参数无法解析，调用方负责转成可读提示。"""


def normalize_grade(raw: str) -> str | None:
    """'2024级' / '2024' / '24级' / '24' → '2024'；无法解析返回 None。"""
    value = (raw or "").strip()
    if not value:
        return None
    match = _GRADE_RE.match(value)
    if not match:
        return None
    digits = match.group(1)
    if len(digits) == 2:
        digits = f"20{digits}"
    return digits


def normalize_grades(raw: str | list[str] | None) -> list[str]:
    """逗号分隔或列表的年级，归一化去重；任一无法解析抛 VersionError。"""
    if not raw:
        return []
    items = raw if isinstance(raw, list) else re.split(r"[,，、\s]+", raw)
    grades: list[str] = []
    for item in items:
        value = (item or "").strip()
        if not value:
            continue
        grade = normalize_grade(value)
        if grade is None:
            raise VersionError(f"无法识别的年级：{value}")
        if grade not in grades:
            grades.append(grade)
    return sorted(grades)


def parse_date(value: str, *, end_of_period: bool = False) -> str:
    """把 '2026' / '2026-09' / '2026-09-01' 规范成 ISO 日期。

    只给年份或年月时按 end_of_period 取期初或期末；空串表示不限；
    格式不认识抛 VersionError。
    """
    raw = (value or "").strip()
    if not raw:
        return ""
    match = _DATE_RE.match(raw)
    if not match:
        raise VersionError(f"无法识别的日期：{raw}")
    year = int(match.group(1))
    month = match.group(2)
    day = match.group(3)
    try:
        if month is None:
            return f"{year:04d}-12-31" if end_of_period else f"{year:04d}-01-01"
        month_value = int(month)
        if day is None:
            if end_of_period:
                last = datetime.date(
                    year + (1 if month_value == 12 else 0),
                    1 if month_value == 12 else month_value + 1,
                    1,
                ) - datetime.timedelta(days=1)
                return last.isoformat()
            return f"{year:04d}-{month_value:02d}-01"
        return datetime.date(year, month_value, int(day)).isoformat()
    except ValueError as exc:
        raise VersionError(f"无法识别的日期：{raw}") from exc


def parse_window(from_raw: str, to_raw: str) -> tuple[str, str]:
    """解析生效起止；起止颠倒时抛 VersionError。"""
    start = parse_date(from_raw, end_of_period=False)
    end = parse_date(to_raw, end_of_period=True)
    if start and end and end < start:
        raise VersionError(f"生效结束日期早于开始日期：{start} ~ {end}")
    return start, end


def timezone_name() -> str:
    """版本窗口判定使用的时区；由 KNOWLEDGE_TIMEZONE 配置，默认 Asia/Shanghai。"""
    from app.agent import config

    return config.knowledge_timezone()


def today() -> str:
    """按配置时区取今天（ISO 日期）。"""
    try:
        from zoneinfo import ZoneInfo

        return datetime.datetime.now(ZoneInfo(timezone_name())).date().isoformat()
    except Exception:
        return datetime.date.today().isoformat()


def window_covers(effective_from: str, effective_to: str, day: str) -> bool:
    """窗口是否覆盖指定日期；空串表示不限。"""
    if effective_from and effective_from > day:
        return False
    if effective_to and effective_to < day:
        return False
    return True


def window_covers_year(effective_from: str, effective_to: str, year: str) -> bool:
    """窗口是否与某个 4 位年份有交集。"""
    start = f"{year}-01-01"
    end = f"{year}-12-31"
    if effective_from and effective_from > end:
        return False
    if effective_to and effective_to < start:
        return False
    return True


def derive_group_id(title: str) -> str:
    """按去掉年份/版次后的规范化标题派生文档族 ID。"""
    base = _GROUP_STRIP_RE.sub("", title or "").strip(" -_（）()·，,。")
    if not base:
        base = (title or "").strip()
    return "grp-" + hashlib.sha256(base.encode("utf-8")).hexdigest()[:8]


def previous_day(iso_date: str) -> str:
    """ISO 日期的前一天；用于 supersede 收窄旧版窗口。"""
    if not iso_date:
        return ""
    value = datetime.date.fromisoformat(iso_date)
    return (value - datetime.timedelta(days=1)).isoformat()


def grades_label(grades: list[str]) -> str:
    """年级列表转展示文案。"""
    if not grades:
        return "全年级"
    return "、".join(f"{grade}级" for grade in grades)


def window_label(effective_from: str, effective_to: str) -> str:
    return f"{effective_from or '不限'}~{effective_to or '至今'}"


def context_header(record: dict) -> str:
    """查询返回时动态拼装的版本信息头（不含可变状态以外的推测）。"""
    version = record.get("version_label") or ""
    grades = record.get("applicable_grades") or []
    status_labels = {
        STATUS_PUBLISHED: "现行",
        STATUS_ARCHIVED: "历史归档",
        STATUS_DEPRECATED: "已废止",
    }
    parts = [record.get("title", "")]
    if version:
        parts.append(f"版本:{version}")
    if grades:
        parts.append(f"适用:{grades_label(grades)}")
    if record.get("effective_from") or record.get("effective_to"):
        parts.append(
            f"生效:{window_label(record.get('effective_from', ''), record.get('effective_to', ''))}"
        )
    status = record.get("lifecycle_status") or STATUS_PUBLISHED
    effective_to = record.get("effective_to") or ""
    expired = bool(effective_to) and effective_to < today()
    if status != STATUS_PUBLISHED:
        parts.append(status_labels.get(status, status))
    elif expired:
        # 窗口已过但未归档：同样按历史记录标注，避免被当成现行
        parts.append("历史归档")
    return "【" + " | ".join(item for item in parts if item) + "】"


def current_year() -> int:
    return int(today()[:4])


def extract_target_year(question: str) -> str | None:
    """从提问里提取点名的年份或年级；没有返回 None。

    支持「2024级 / 2024届 / 2024年 / 2024版」，以及「去年 / 前年 / 今年」。
    对比类问法（「2024版和2026版区别」「往年」「旧版」）不是单一年份，
    由 is_compare_question 判定。
    """
    text = question or ""
    grade_match = re.search(r"(20\d{2})\s*(级|届|版|年)", text)
    if grade_match:
        return grade_match.group(1)
    year = current_year()
    if re.search(r"今年", text):
        return str(year)
    if re.search(r"去年", text):
        return str(year - 1)
    if re.search(r"前年", text):
        return str(year - 2)
    return None


def is_compare_question(question: str) -> bool:
    """对比 / 演变 / 旧版问法：需要同组多版本并列返回。"""
    text = question or ""
    if len(set(re.findall(r"(20\d{2})", text))) >= 2:
        return True
    return bool(_COMPARE_RE.search(text))
