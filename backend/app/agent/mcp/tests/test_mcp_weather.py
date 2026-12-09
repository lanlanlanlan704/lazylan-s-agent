# 天气 MCP 客户端桥与意图判断测试。
# 不依赖真实网络与真实模型：协议调用全部 mock，意图判断是纯函数。

import asyncio
import sys

import pytest

from app.agent import config
from app.agent.mcp import client, tools, weather


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    monkeypatch.setattr(tools, "_tools_state", "unknown", raising=False)
    yield


def test_weather_question_with_keywords():
    assert weather.is_weather_question("今天天气如何")
    assert weather.is_weather_question("明天会下雨吗")
    assert weather.is_weather_question("现在几度")
    assert weather.is_weather_question("这周末要带伞吗")


def test_weather_question_rejects_unrelated():
    assert not weather.is_weather_question("明天开会吗")
    assert not weather.is_weather_question("帮我写一份汇报")
    assert not weather.is_weather_question("")


def test_weather_question_followup_style():
    assert weather.is_weather_question("今天怎么样")
    assert weather.is_weather_question("明天如何")


def test_weather_disabled_by_default(monkeypatch):
    # 开发者本地 .env 可能已开这个开关，这里显式清掉才能验证默认值
    monkeypatch.delenv("MCP_WEATHER_ENABLED", raising=False)
    assert config.mcp_weather_enabled() is False
    assert tools.weather_available() is False
    assert tools.ensure_weather_tools() == []


def test_weather_unavailable_without_sdk(monkeypatch):
    monkeypatch.setenv("MCP_WEATHER_ENABLED", "1")
    monkeypatch.setattr(client, "sdk_available", lambda: False)
    assert tools.weather_available() is False


def test_ensure_registers_tools_into_registry(monkeypatch):
    monkeypatch.setenv("MCP_WEATHER_ENABLED", "1")
    monkeypatch.setattr(client, "sdk_available", lambda: True)
    monkeypatch.setattr(
        client,
        "list_server_tools_sync",
        lambda script: [
            {
                "name": "get_weather",
                "description": "查天气",
                "inputSchema": {"type": "object", "properties": {"city": {"type": "string"}}},
            }
        ],
    )
    monkeypatch.setattr(client, "make_tool_handler", lambda script, name: lambda **kw: {"ok": True})

    from app.agent.documents import registry

    names = tools.ensure_weather_tools()

    assert names == ["get_weather"]
    assert "get_weather" in registry.TOOLS
    assert registry.TOOLS["get_weather"]["description"] == "查天气"


def test_ensure_caches_ready_state(monkeypatch):
    monkeypatch.setenv("MCP_WEATHER_ENABLED", "1")
    monkeypatch.setattr(client, "sdk_available", lambda: True)
    calls = {"n": 0}

    def fake_list(script):
        calls["n"] += 1
        return [{"name": "get_weather", "description": "d", "inputSchema": {"type": "object"}}]

    monkeypatch.setattr(client, "list_server_tools_sync", fake_list)
    monkeypatch.setattr(client, "make_tool_handler", lambda script, name: lambda **kw: {})

    tools.ensure_weather_tools()
    tools.ensure_weather_tools()

    assert calls["n"] == 1


def test_ensure_marks_unavailable_on_failure(monkeypatch):
    monkeypatch.setenv("MCP_WEATHER_ENABLED", "1")
    monkeypatch.setattr(client, "sdk_available", lambda: True)

    def boom(script):
        raise RuntimeError("server 崩了")

    monkeypatch.setattr(client, "list_server_tools_sync", boom)

    assert tools.ensure_weather_tools() == []
    # 失败后本轮内不再重试，避免每轮都卡在故障 server 上
    assert tools.ensure_weather_tools() == []


def test_with_weather_tools_appends_hint():
    messages = [{"role": "system", "content": "系统提示"}, {"role": "user", "content": "天气"}]
    out = tools.with_weather_tools(messages)

    assert tools.WEATHER_HINT in out[0]["content"]
    assert messages[0]["content"] == "系统提示"  # 原列表不动


def test_run_sync_bridges_from_inside_event_loop(monkeypatch):
    async def fake_call(script, name, args):
        return {"ok": True, "data": "线程里跑通了"}

    monkeypatch.setattr(client, "call_server_tool", fake_call)

    async def scenario():
        # 在事件循环内部调用同步入口，应该走独立线程而不是嵌套 asyncio.run
        return client.run_server_tool_sync(client.weather_server_path(), "get_weather", {})

    assert asyncio.run(scenario())["data"] == "线程里跑通了"


def test_backend_venv_has_mcp_sdk():
    # 这个仓库要求天气 MCP 可用时装有官方 SDK；这里只验证 import 成功
    import mcp  # noqa: F401

    assert sys.version_info >= (3, 10)
