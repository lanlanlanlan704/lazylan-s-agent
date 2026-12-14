# 天气（MCP）：注册成 Agent 工具，由 mcp/client.py 通过 stdio 协议调用独立 server 进程。
#
# 与 admission/tools.py 的区别：
#   - admission_scores 是普通函数，handler 直接执行业务；
#   - 这里的 handler 在本进程里只是"转发"：拉起 mcp_servers/weather_server.py 子进程，
#     发 tools/call，再把结果拿回来。工具逻辑一行都不在本进程里。
#
# 工具登记策略：清单是"拉一次、缓存住"，但拉取发生在第一次真正用到天气的轮次，
# 而不是服务启动时——没装 mcp 依赖或 server 脚本缺失时，聊天主链路不受影响。

import logging

from app.agent import config
from app.agent.mcp import client

logger = logging.getLogger(__name__)

WEATHER_TOOL_NAMES = ["get_weather", "get_forecast"]

WEATHER_HINT = (
    "本轮已接入天气工具 get_weather（此刻天气）与 get_forecast（未来几天预报）。"
    "工具数据来自真实天气服务，地点默认本校校区（坐标写在 mcp_servers/weather_server.py，可改）；"
    "用户问其它城市时把城市名传给 city。"
    "用户问“今天天气如何”“明天会下雨吗”这类问题时，先调用工具再回答，不凭印象编造。"
)

# 工具清单在首次使用时拉取一次并缓存：server 脚本随仓库发布，启动后不会变
_tools_state: str = "unknown"  # unknown / ready / unavailable


def weather_available() -> bool:
    """天气 MCP 工具是否可用：开关打开 + mcp 依赖已装 + server 脚本在。"""
    if not config.mcp_weather_enabled():
        return False
    return client.sdk_available() and client.weather_server_path().exists()


def ensure_weather_tools() -> list[str]:
    """确保天气 MCP 工具已登记进注册表；返回工具名清单（空列表表示不可用）。"""
    global _tools_state
    if _tools_state == "unavailable" or not weather_available():
        return []
    if _tools_state == "ready":
        return list(WEATHER_TOOL_NAMES)

    script = client.weather_server_path()
    try:
        specs = client.list_server_tools_sync(script)
    except Exception:
        logger.exception("天气 MCP server 工具列表获取失败")
        _tools_state = "unavailable"
        return []
    if not specs:
        _tools_state = "unavailable"
        return []

    from app.agent.documents import registry

    names: list[str] = []
    for spec in specs:
        registry.TOOLS[spec["name"]] = {
            "name": spec["name"],
            "description": spec["description"],
            "inputSchema": spec["inputSchema"],
            "handler": client.make_tool_handler(script, spec["name"]),
        }
        names.append(spec["name"])
    _tools_state = "ready"
    return names


def with_weather_tools(messages: list[dict]) -> list[dict]:
    """复制一份消息并把天气提示并入系统消息；不改动传进来的原列表。"""
    out = [dict(item) for item in messages]
    if out and out[0].get("role") == "system":
        out[0] = {**out[0], "content": f"{out[0].get('content') or ''}\n\n{WEATHER_HINT}"}
    else:
        out.insert(0, {"role": "system", "content": WEATHER_HINT})
    return out
