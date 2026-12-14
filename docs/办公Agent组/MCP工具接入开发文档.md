# MCP 工具接入开发文档

> 关联文档：`docs/办公Agent组/设计文档.md`（第 16 节 MCP 取舍）、`docs/办公Agent组/历史对话开发文档.md`  
> 本文记录把 MCP server 接进 Agent 的实现：Agent 作为 MCP 客户端，工具跑在独立进程里。  
> 最后更新：2026-12-02

---

## 1. 目标与范围

### 1.1 目标

给 Agent 接入 **MCP（Model Context Protocol）工具**，证明并保留一条"工具跑在独立进程、按标准协议调用"的通道。首个接入的工具是天气查询：用户问"今天天气如何"时，Agent 拉起仓库里的天气 MCP server 子进程，拿到真实天气数据后作答。

### 1.2 为什么要有这条通道

项目里绝大多数工具用 `@tool` 装饰器登记在 `documents/registry.py`，跑在 Agent 进程内——**这仍是默认方式，本次不改**。MCP 通道存在的理由只有一个：**工具归属不同进程**。

- 进程内工具：`handler` 是被 import 的普通函数，直接调用，零开销；
- MCP 工具：`handler` 只做转发，真正逻辑在 `backend/mcp_servers/` 下的独立脚本里，通过 stdio + JSON-RPC 调用。

两者在 Agent 侧形状一致（`name / description / inputSchema / handler`），tool loop 不需要区分。

### 1.3 本期做

- MCP 客户端桥：`app/agent/mcp/client.py`（stdio 传输、`tools/list`、`tools/call`）；
- 天气 server：`backend/mcp_servers/weather_server.py`（随仓库分发）；
- 天气意图判断与按需挂载：问天气才挂工具，不拖累普通问答；
- 开关 `MCP_WEATHER_ENABLED`（默认关）；
- 测试 11 条（`app/agent/mcp/tests/test_mcp_weather.py`）。

### 1.4 本期不做

- 通用 MCP server 管理（多 server 注册表、动态发现、健康检查）——只接了一个天气 server，做通用层是过度设计；
- HTTP / SSE 传输——本机场景 stdio 足够，部署给多人用时再评估；
- MCP 鉴权——stdio 模式下"能启动进程 = 有权限"，没有远程调用面；
- 把 `@tool` 工具批量改造成 MCP。

### 1.5 仓库分发

MCP server 不是"本机私货"：脚本在 `backend/mcp_servers/` 随仓库走，依赖 `mcp==2.3.0` 写进 `requirements.txt`。别人拉代码、`pip install -r requirements.txt`、在 `.env` 开 `MCP_WEATHER_ENABLED=1` 即可用同一套流程。

---

## 2. 数据模型与接口设计

### 2.1 不新增数据表

MCP 工具是无状态的：每次调用拉起短命子进程，用完即退。不写库、不改检查点、不产生记忆。

### 2.2 进程与协议

```
┌────────────── Agent 进程（uvicorn）──────────────┐
│  chat_stream → tool loop                          │
│    → registry.execute("get_weather", args)        │
│       → client.run_server_tool_sync（转发）        │
└──────────────────┬───────────────────────────────┘
                   │ stdio：JSON-RPC 2.0
        initialize → tools/list → tools/call
┌──────────────────┴───────────────────────────────┐
│  子进程：python mcp_servers/weather_server.py      │
│    get_weather / get_forecast → Open-Meteo        │
│  返回文本 → 子进程退出                             │
└──────────────────────────────────────────────────┘
```

### 2.3 天气 server 暴露的工具

| 工具 | 参数 | 返回 |
| --- | --- | --- |
| `get_weather` | `city: str = ""`（留空 = 本校校区） | 此刻天气文本（温度/现象/湿度/风速/今日区间/降水概率） |
| `get_forecast` | `city: str = ""`（留空 = 本校校区）, `days: int = 3` | 未来 1~7 天逐日预报文本 |

`city` 传「本校 / 学校 / 校区」直接用写死在 server 里的校区坐标（30.2386, 120.0153，部署到别的学校时改），其它城市名走 Open-Meteo 地理编码。数据源 Open-Meteo：免费、免注册、免密钥，与顶栏天气同源。

### 2.4 错误口径

| 场景 | 行为 |
| --- | --- |
| 开关关闭 / 未装 mcp / 脚本缺失 | `weather_available()` 为假，本轮不挂天气工具，聊天照常 |
| 首次拉工具清单失败 | 记 `_tools_state=unavailable`，本轮及之后不再重试，避免每轮卡故障 server |
| 工具调用失败 | 转成 `{"ok": false, "error": ...}` 回灌模型，与进程内工具一致 |
| 上游天气超时 | server 返回"查询天气失败：…"文本，模型如实转告 |

---

## 3. 处理流程

1. `chat_stream` 收到问题 → `is_weather_question(question)` 判断意图（关键词 + 「今天怎么样」式口语）；
2. 命中且 `weather_available()`（开关开 + 装了 mcp + 脚本在）→ `ensure_weather_tools()` 首次拉取 `tools/list` 并登记进 `registry.TOOLS`，之后命中缓存；
3. `stream_turn` 把 `with_weather_tools` 提示并入 system，tool loop 把天气工具和其它工具一起挂给模型；
4. 模型决定调用 → `registry.execute` → 注册表 handler 是 `client.make_tool_handler(...)`，它调用 `run_server_tool_sync`：
   - 若当前不在事件循环中，`asyncio.run` 直接跑；
   - 若在事件循环中（uvicorn 正常情况下 handler 在同步上下文执行，但防御性处理），用独立线程跑，避免嵌套 `asyncio.run`；
5. 子进程返回文本 → 转成 `{"ok": true, "data": text}` → 回灌模型 → 模型基于真实数据作答。

同步桥的两种路径都只拉起**一个**短命子进程，不常驻、不占端口。

---

## 4. 配置项

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `MCP_WEATHER_ENABLED` | `0` | 天气 MCP 工具开关。默认关：mcp 是可选依赖，没装的机器开了也只是每轮白拉一次清单 |

`mcp==2.3.0` 写在 `requirements.txt`，Python 3.10+（项目用 3.12）。

---

## 5. 前端交互

无前端改动。天气工具走现有 tool_call / tool_result 事件，前端照常展示"调用工具"气泡与最终回答。

---

## 6. 测试清单

`app/agent/mcp/tests/test_mcp_weather.py`（11 条，全部通过）：

| 场景 | 用例 |
| --- | --- |
| 意图判断：关键词命中 | `test_weather_question_with_keywords` |
| 意图判断：无关问题不误判 | `test_weather_question_rejects_unrelated` |
| 意图判断：口语追问 | `test_weather_question_followup_style` |
| 默认关闭 | `test_weather_disabled_by_default` |
| 未装 SDK 时不可用 | `test_weather_unavailable_without_sdk` |
| 登记进注册表 | `test_ensure_registers_tools_into_registry` |
| 清单缓存只拉一次 | `test_ensure_caches_ready_state` |
| 首次失败后不再重试 | `test_ensure_marks_unavailable_on_failure` |
| 提示并入 system 且不改原列表 | `test_with_weather_tools_appends_hint` |
| 事件循环内同步桥走线程 | `test_run_sync_bridges_from_inside_event_loop` |
| venv 有 mcp SDK | `test_backend_venv_has_mcp_sdk` |

端到端实测（真实模型 deepseek-flash + 真实 Open-Meteo）：问"今天天气如何"→ 模型自动调用 `get_weather` → 返回"本校（杭州）当前阴，气温 15.4°C，湿度 92%…" → 模型据实作答。

全量回归：`app/agent` 508 条通过。

---

## 7. 文档与契约变更

- 新增本文档；
- `backend/env.example` 增加 `MCP_WEATHER_ENABLED=0`；
- `backend/requirements.txt` 增加 `mcp==2.3.0`；
- `docs/api/接口契约.md` 无变更（没有新增 HTTP 接口）。

---

## 8. 风险与限制

1. **每次调用起一个子进程**：首次调用有 Python 冷启动 + import mcp 的开销（约 1~2 秒），天气查询可接受；高频工具应改成常驻 server + HTTP 传输。
2. **依赖维护**：mcp 2.x 与 1.x API 不兼容（`FastMCP` 改名 `MCPServer`），升级时只改 `client.py` 一处。
3. **stdio 的 stdout 是协议通道**：server 脚本里不能有 `print`，否则协议流损坏；server 已按此约定编写，加工具时保持。
4. **无鉴权面**：stdio 模式只能本机拉起，没有远程攻击面；将来换 HTTP 传输必须补鉴权。
5. **工具清单缓存**：`_tools_state` 进程级缓存，改 server 脚本需重启后端才能生效（开发时注意）。

---

## 9. 实施顺序

1. ✅ `mcp_servers/weather_server.py`（从 `D:\project\mcp server` 演练版复制进仓库）
2. ✅ `app/agent/mcp/client.py`（stdio 客户端桥）
3. ✅ `app/agent/mcp/weather.py`（意图判断）
4. ✅ `app/agent/mcp/tools.py`（登记 + 提示）
5. ✅ `chat_stream` / `streaming` 按意图挂载
6. ✅ 配置、requirements、env.example
7. ✅ 测试与端到端验证
8. ✅ 本文档

## 当前状态

全部完成。测试 11 条通过，全量回归 508 条通过；真实模型端到端验证通。
