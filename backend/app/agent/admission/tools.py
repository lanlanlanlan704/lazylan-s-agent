# 录取分数工具：供模型调用，只查本地数据文件。

from app.agent import config
from app.agent.admission import service
from app.agent.documents.registry import ToolError, tool
from app.agent.ui import service as widget_service

# 聊天里命中录取分数意图时只暴露这个工具
ADMISSION_TOOL_NAMES = ["admission_scores"]

ADMISSION_TOOL_HINT = (
    f"本轮已接入录取分数工具 admission_scores。用户问{config.school_name()}的录取分数、分数线、"
    "招生分数时，先确认是哪个省份：用户没说地区就先问一句「你是哪个地区的？」，"
    "不要猜、也不要用 IP 推断；拿到省份后再调用工具取真实数据。"
    "用户回「浙江省」「我是浙江的」这类话也算给了地区，直接按该省查，不要再重复追问。"
    "用户问具体专业时把专业名传给 major；分专业数据目前只有浙江省 2024 年，"
    "其它情况如实说明没有收录，不要编造。"
    "但 2026 年浙江省的分专业分数（43 个专业，含位次）在知识库里，"
    "问到 2026 年浙江的具体专业时直接按知识库内容回答，工具里查不到分专业数据是正常的。"
    "回答里要带上数据来源与免责说明。"
)


@tool
def admission_scores(province: str = "", year: int = 0, major: str = "") -> dict:
    """查询本校近年各省录取分数线（院校最低分，也可查分专业）。

    province 传省份简称，如「浙江」「河南」；留空返回所有已收录省份。
    year 传年份如 2024；留空返回该省全部年份。
    major 传专业名，如「计算机科学与技术」；留空只返回院校最低分。
    用户问"某个专业多少分"时传 major；返回的 majors 字段是该省已收录的专业名单。
    目前分专业数据只有浙江省 2024 年，其它省份会如实说明没有收录。
    用户没说地区时先问清楚是哪个省份，不要猜。
    """
    try:
        result = service.query(province, year, major)
    except ValueError as exc:
        raise ToolError(str(exc))
    # 顺带产出录取分数卡片（多年份折线图 / 单年份或分专业键值卡片）
    return widget_service.attach(result, widget_service.admission_widget(result))


def with_admission_tools(messages: list[dict]) -> list[dict]:
    """复制一份消息并把录取分数提示并入系统消息；不改动传进来的原列表。"""
    out = [dict(item) for item in messages]
    if out and out[0].get("role") == "system":
        out[0] = {
            **out[0],
            "content": f"{out[0].get('content') or ''}\n\n{ADMISSION_TOOL_HINT}",
        }
    else:
        out.insert(0, {"role": "system", "content": ADMISSION_TOOL_HINT})
    return out
