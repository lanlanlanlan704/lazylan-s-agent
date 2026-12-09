# MCP 客户端桥：把仓库里的 MCP server 当成外部工具集接进 Agent。

from app.agent.mcp.client import (
    MCP_SERVER_DIR,
    call_server_tool,
    list_server_tools,
    make_tool_handler,
    run_server_tool_sync,
    weather_server_path,
)
from app.agent.mcp.weather import is_weather_question

__all__ = [
    "MCP_SERVER_DIR",
    "call_server_tool",
    "list_server_tools",
    "make_tool_handler",
    "run_server_tool_sync",
    "weather_server_path",
    "is_weather_question",
]
