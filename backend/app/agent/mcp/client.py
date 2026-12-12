# MCP 客户端桥：把仓库里的 MCP server 当成外部工具集接进 Agent。
#
# 为什么要有这一层：MCP server 是**独立进程**，Agent 不能像调 @tool 函数那样
# 直接 import 调用，必须按 MCP 协议对话：
#   1. 用 stdio 传输把 server 脚本拉起来（子进程，随本轮请求结束退出）
#   2. 发 tools/list 问它有哪些工具
#   3. 需要时发 tools/call 执行，把返回值转成 Agent 工具注册表的形状
#
# 与 documents/registry.py 的关系：
#   - registry 管"进程内"工具（@tool 装饰的普通函数）；
#   - 本模块管"进程外"工具（MCP server 暴露的工具）。
#   Agent 侧两者形状一致：{name, description, inputSchema, handler}，
#   所以 tool loop 不需要知道某个工具是函数还是 MCP。
#
# 注意：mcp 依赖是可选的。没装 mcp 包时，天气工具只是不挂载，聊天主链路不受影响。

import asyncio
import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

# server 脚本放在 backend/mcp_servers/ 下，随仓库分发；别人拉下来的代码跑的是同一份
MCP_SERVER_DIR = Path(__file__).resolve().parents[3] / "mcp_servers"


def weather_server_path() -> Path:
    """天气 MCP server 的脚本路径。"""
    return MCP_SERVER_DIR / "weather_server.py"


def _sdk_available() -> bool:
    try:
        import mcp  # noqa: F401

        return True
    except Exception:  # pragma: no cover - 没装 mcp 时走这里
        return False


def sdk_available() -> bool:
    """mcp 依赖是否已安装（可选依赖，没装时天气工具不挂载）。"""
    return _sdk_available()


async def list_server_tools(script: Path) -> list[dict]:
    """拉起 server、发 tools/list，返回注册表形状的工具定义（不含 handler）。

    每次调用都起一个短命的子进程：本轮用完即退，不常驻、不占端口。
    """
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    if not script.exists():
        raise FileNotFoundError(f"MCP server 不存在：{script}")

    params = StdioServerParameters(
        command=sys.executable,
        args=[str(script)],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()

    tools: list[dict] = []
    for tool in listed.tools:
        tools.append(
            {
                "name": tool.name,
                "description": tool.description or "",
                "inputSchema": dict(tool.input_schema or {"type": "object", "properties": {}}),
            }
        )
    return tools


async def call_server_tool(script: Path, name: str, arguments: dict) -> dict:
    """拉起 server、发 tools/call，把结果转成 {"ok": bool, ...} 回灌给模型。"""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=[str(script)],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(name, dict(arguments or {}))

    parts = [getattr(item, "text", str(item)) for item in result.content]
    text = "\n".join(parts)
    if getattr(result, "is_error", False):
        return {"ok": False, "error": text or "MCP 工具执行失败"}
    return {"ok": True, "data": text}


def run_server_tool_sync(script: Path, name: str, arguments: dict) -> dict:
    """同步入口：tool loop 里是普通函数调用，这里把异步协议桥成同步。

    若已经处于事件循环中（async 调用方），用独立线程跑，避免嵌套 asyncio.run。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(call_server_tool(script, name, arguments))

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(
            lambda: asyncio.run(call_server_tool(script, name, arguments))
        ).result()


def _run_coroutine_sync(factory):
    """把一个"无参、返回 coroutine"的工厂同步跑完，处理已有事件循环的情况。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(factory())).result()


def list_server_tools_sync(script: Path) -> list[dict]:
    """同步版 list_server_tools：供注册工具时调用（签名与 registry 的 handler 无关）。"""
    return _run_coroutine_sync(lambda: list_server_tools(script))


def make_tool_handler(script: Path, name: str):
    """把某个 MCP 工具包装成注册表里的 handler（普通可调用对象）。

    天气类工具顺手把返回的纯文本整理成 kv_card 卡片（Generative UI）；
    整理失败只是没有卡片，工具原文本与成败口径完全不变。
    """

    def handler(**kwargs) -> dict:
        result = run_server_tool_sync(script, name, kwargs)
        if name in ("get_weather", "get_forecast") and isinstance(result, dict):
            data = result.get("data")
            if result.get("ok") and isinstance(data, str):
                try:
                    from app.agent.ui import service as widget_service

                    widget = widget_service.weather_widget(name, data)
                except Exception:  # 卡片是附加产物，绝不能影响工具本身
                    logger.exception("weather widget failed tool=%s", name)
                else:
                    if widget:
                        result["widget"] = widget
        return result

    return handler
