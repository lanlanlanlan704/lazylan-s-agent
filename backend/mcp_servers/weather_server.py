# 一个最小的 MCP Server：提供浙江科技大学（杭州·小和山）的实时天气与短期预报。
#
# 数据源 Open-Meteo：免费、免注册、免密钥。
# 依赖只有官方 mcp SDK；HTTP 用标准库 urllib，不额外装包。
#
# 运行方式（stdio 传输，由客户端拉起或手动调试）：
#   .venv\Scripts\python.exe weather_server.py
# 调试（网页里手填参数试调用）：
#   .venv\Scripts\mcp.exe dev weather_server.py

from __future__ import annotations

import json
import urllib.parse
import urllib.request

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("zust-weather")

# 学校常被叫的几种名字，直接映射到小和山校区坐标，省一次地理编码请求
DEFAULT_LAT = 30.2386
DEFAULT_LON = 120.0153
SCHOOL_ALIASES = {
    "浙科": "浙江科技大学（杭州·小和山）",
    "浙江科技大学": "浙江科技大学（杭州·小和山）",
    "浙科大": "浙江科技大学（杭州·小和山）",
    "小和山": "浙江科技大学（杭州·小和山）",
    "zust": "浙江科技大学（杭州·小和山）",
}

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# WMO 天气码 → 中文，够用即可，未收录的按码给兜底
WMO_TEXT = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴",
    45: "雾", 48: "霜雾",
    51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨",
    66: "冻雨", 67: "强冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "小阵雨", 81: "阵雨", 82: "强阵雨",
    85: "小阵雪", 86: "大阵雪",
    95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "强雷暴伴冰雹",
}


def _get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=10) as resp:
        return json.loads(resp.read().decode())


def _locate(city: str) -> tuple[float, float, str]:
    """城市名换成坐标；学校别名直接用固定坐标，其余走 Open-Meteo 地理编码。"""
    key = (city or "").strip() or "杭州"
    if key.lower() in SCHOOL_ALIASES:
        return DEFAULT_LAT, DEFAULT_LON, SCHOOL_ALIASES[key.lower()]
    query = urllib.parse.urlencode(
        {"name": key, "count": 1, "language": "zh", "format": "json"}
    )
    results = (_get_json(f"{GEOCODE_URL}?{query}").get("results") or [])
    if not results:
        raise ValueError(f"找不到城市「{city}」，换个说法再试，比如只写城市名")
    top = results[0]
    name = top.get("name") or city
    if top.get("admin1"):
        name = f"{name}（{top['admin1']}）"
    return top["latitude"], top["longitude"], name


def _weather_text(code: int | None) -> str:
    return WMO_TEXT.get(code if code is not None else -1, f"天气码 {code}")


@mcp.tool()
def get_weather(city: str = "浙科") -> str:
    """查询某个地点此刻的天气，返回温度、天气现象、湿度、风速与今日气温区间。

    city 传城市名或学校简称；用户问「浙科/学校/小和山」的天气时不用传，默认就是，
    问其它城市时传城市名，如「杭州」「宁波」。
    用户只是问现在天气怎么样时用这个；问未来几天才用 get_forecast。
    """
    try:
        lat, lon, name = _locate(city)
    except Exception as exc:
        return f"定位失败：{exc}"

    query = urllib.parse.urlencode(
        {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "Asia/Shanghai",
            "forecast_days": 1,
        }
    )
    try:
        data = _get_json(f"{FORECAST_URL}?{query}")
    except Exception as exc:
        return f"查询天气失败：{exc}"

    cur = data.get("current") or {}
    daily = data.get("daily") or {}
    high = (daily.get("temperature_2m_max") or [None])[0]
    low = (daily.get("temperature_2m_min") or [None])[0]
    rain = (daily.get("precipitation_probability_max") or [None])[0]

    parts = [
        f"{name} 当前{_weather_text(cur.get('weather_code'))}",
        f"气温 {cur.get('temperature_2m')}°C",
        f"湿度 {cur.get('relative_humidity_2m')}%",
        f"风速 {cur.get('wind_speed_10m')} km/h",
    ]
    if high is not None and low is not None:
        parts.append(f"今日 {low}~{high}°C")
    if rain is not None:
        parts.append(f"降水概率 {rain}%")
    return "，".join(parts) + "。（数据来源 Open-Meteo）"


@mcp.tool()
def get_forecast(city: str = "浙科", days: int = 3) -> str:
    """查询未来几天的逐日天气预报，返回每天的最高/最低气温、天气现象与降水概率。

    city 规则同 get_weather；days 传 1~7，用户没说天数时用默认 3 天。
    用户问「明天/后天/这周天气」时用这个，不要用 get_weather。
    """
    days = max(1, min(int(days or 3), 7))
    try:
        lat, lon, name = _locate(city)
    except Exception as exc:
        return f"定位失败：{exc}"

    query = urllib.parse.urlencode(
        {
            "latitude": lat,
            "longitude": lon,
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "Asia/Shanghai",
            "forecast_days": days,
        }
    )
    try:
        data = _get_json(f"{FORECAST_URL}?{query}")
    except Exception as exc:
        return f"查询天气失败：{exc}"

    daily = data.get("daily") or {}
    dates = daily.get("time") or []
    lines = [f"{name} 未来 {len(dates)} 天预报："]
    labels = ["今天", "明天", "后天"]
    for index, day in enumerate(dates):
        label = labels[index] if index < len(labels) else f"第{index + 1}天"
        code = (daily.get("weather_code") or [None] * len(dates))[index]
        high = (daily.get("temperature_2m_max") or [None] * len(dates))[index]
        low = (daily.get("temperature_2m_min") or [None] * len(dates))[index]
        rain = (daily.get("precipitation_probability_max") or [None] * len(dates))[index]
        lines.append(
            f"- {label}（{day}）：{_weather_text(code)}，{low}~{high}°C，降水概率 {rain}%"
        )
    return "\n".join(lines) + "\n（数据来源 Open-Meteo）"


if __name__ == "__main__":
    mcp.run()
