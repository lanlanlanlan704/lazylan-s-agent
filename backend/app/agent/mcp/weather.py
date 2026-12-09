# 判断一句话是不是在问天气，决定本轮是否挂载天气 MCP 工具。
# 天气是多轮常见追问（"那明天呢？"），所以命中后本轮会持续挂载，
# 但只对当前这一轮生效，不跨会话保存。

import re

# 明确问天气的词
WEATHER_KEYWORDS = (
    "天气", "气温", "下雨", "降温", "升温", "预报", "温度", "湿度",
    "刮风", "台风", "暴雨", "雷阵雨", "下雪", "穿什么", "带伞", "几度",
)

# 「今天怎么样」「明天如何」这类口语追问：时间段 + 问法，没带天气词也算
_WINDOW = r"(今天|明天|后天|这周|本周|周末|现在|今晚|早上|下午|晚上)"
_ASK = r"(怎么样|如何|咋样|冷吗|热吗|会下)"
_FOLLOWUP = re.compile(_WINDOW + r".*" + _ASK)


def is_weather_question(question: str) -> bool:
    """这句提问是不是在问天气（含"今天天气如何"这类口语）。"""
    text = (question or "").strip()
    if not text:
        return False
    if any(word in text for word in WEATHER_KEYWORDS):
        return True
    return bool(_FOLLOWUP.search(text))
