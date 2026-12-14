# Token 用量与链路追踪开发文档

## 1. 目标与范围

解决两个此前一直看不到的问题：

1. **用量是"猜"的**：以前界面上的 token 数是按字符估算出来的，厂商其实已经把真实用量随流式尾包一起发回来了，只是被丢掉了。用户和管理员都无法回答"这一轮到底花了多少 token"。
2. **慢在哪不知道**：一轮回答要经过前置检索、多轮模型调用、若干次工具执行，但只有总耗时可感知，首字延迟（TTFT）、检索耗时、每个工具步骤的耗时都没有记录，出了"回答变慢"的问题只能靠猜。

本期把一轮对话的全链路指标（首字耗时、总耗时、模型轮数、检索耗时、工具步耗时、真实 token 用量与口径来源）做成结构化 `trace`，随回答结束一起下发、落库、可回读，并提供两个聚合入口：单会话的上一轮/累计用量（`context-usage` 扩展）和跨记录的链路汇总（`GET /trace/summary`）。

- **本期实现**：
  1. **真实用量采集**：流式请求带 `stream_options.include_usage`，从尾包（`choices=[]` 的单独一包）读出真实 `usage`；非流式响应同样解析 `usage`；多轮工具调用逐轮累加。
  2. **本地估算兜底**：厂商没返回或返回不可解析时，按现有 `context_budget` 的字符估算补齐，并在 `usage_source` 标明 `estimated`，绝不把估算值伪装成真实值。
  3. **一轮 trace**：`TurnTracer` 记录首字、总耗时、模型轮数、准备阶段检索耗时、工具 span 与用量，`done` 事件与历史消息都返回同一份结构。
  4. **落库与回读**：记录表新增 `trace_json` 列，老库启动时自动补列；历史消息接口原样返回 `trace`。
  5. **聚合看板数据**：`GET /api/v1/agent/trace/summary` 返回轮数、首字均值、耗时均值与 p95、平均模型轮数、工具调用排行、token 合计与口径分布；`scope=mine` 只看自己，`scope=all` 仅管理员。
  6. **端到端评测**：新增离线可跑的 `eval_e2e`（15 道用例），一起评"工具选得对不对、该拒答有没有拒、表述有没有违规、耗时与 token 是否超预算"。
- **本期不做**：
  - 面向普通用户的前端看板页面（`fetchTraceSummary` 已提供接口封装，但没有做管理台页面）；
  - 多进程/多实例的指标聚合（汇总只读数据库里的 trace，已是跨进程可用的口径，但没有做 Prometheus 之类的实时指标）；
  - 按模型/厂商拆分计价与成本折算，trace 只记 token 数，不记单价；
  - 历史数据的用量回填（老记录没有 `trace_json`，汇总里自然不计入）。

---

## 2. 数据模型与接口设计

### 2.1 对话记录表扩展（`agent_chat_records`）

在 [`backend/app/agent/chat/models.py`](file:///d:/project/lazylan-s-agent/backend/app/agent/chat/models.py) 新增一个可空列：

| 字段 | 类型 | 存什么 |
| --- | --- | --- |
| `trace_json` | `TEXT NULL` | 本轮链路 trace（JSON 对象，结构见 2.2） |

[`ensure_record_columns()`](file:///d:/project/lazylan-s-agent/backend/app/agent/chat/store.py) 在启动初始化数据库时检查 SQLite 表结构，缺列自动 `ALTER TABLE` 补上，不动已有数据；`store.set_output()` 增加 `trace` 入参负责写入。

### 2.2 trace 结构（能力层产出物，`chat/trace.py`）

```json
{
  "ttft_ms": 412.3,
  "duration_ms": 1830.5,
  "llm_rounds": 2,
  "retrieval_ms": 92.4,
  "tool_spans": [{ "name": "search_knowledge", "ok": true, "ms": 41.7 }],
  "prompt_tokens": 9240,
  "completion_tokens": 318,
  "total_tokens": 9558,
  "usage_source": "api",
  "first_prompt_tokens": 6280,
  "model": "deepseek-chat",
  "prompt_estimate_tokens": 5400,
  "tools_estimate_tokens": 1480,
  "hints_estimate_tokens": 260
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ttft_ms` | `number \| null` | 从本轮开始到第一段正文到达的毫秒数；本轮没有任何正文时为 `null` |
| `duration_ms` | `number` | 本轮总耗时（毫秒，保留 1 位小数） |
| `llm_rounds` | `int` | 本轮实际调用模型的次数（工具循环的轮数） |
| `retrieval_ms` | `number` | 准备阶段（知识库 + 联网检索）耗时；工具按需检索模式且未预检索时为 `0` |
| `tool_spans` | `array` | 每个工具调用的 `{name, ok, ms}`，按结束顺序；未配对到开始事件的补 `ms=0` |
| `prompt_tokens` / `completion_tokens` / `total_tokens` | `int` | 本轮累计用量；`estimated` 口径下 `total = prompt + completion` |
| `usage_source` | `string` | `api` = 厂商真实用量；`estimated` = 本地字符估算 |
| `first_prompt_tokens` | `int` | 第一轮（带着完整历史发送的那一轮）的真实 prompt 大小；工具循环里只有它能代表"历史有多大"，上下文用量面板用它做真值锚点。`estimated` 口径下为 `0` |
| `model` | `string` | 本轮使用的模型名，token 校准按它分桶 |
| `prompt_estimate_tokens` | `int` | 发送前对整次请求的原始估算（消息 + 工具定义 + 运行时提示）；仅在拿到真实用量时有值，与 `first_prompt_tokens` 配对构成校准样本 |
| `tools_estimate_tokens` | `int` | 其中工具定义（`payload.tools`）的估算 |
| `hints_estimate_tokens` | `int` | 其中运行时追加的工具提示（排课 / 知识库 / 记忆 / 界面等 hint）的估算 |

### 2.2.1 token 校准（`chat/token_calibration.py`）

本地估算与模型分词器无关，换厂商/换模型后偏差方向和幅度都不同，所以不能写死一个系数：

- `record(model, base, real)`：每轮拿到真实用量后，以 `real / base` 为新样本；已有样本时按 0.7 旧 / 0.3 新平滑，系数夹在 0.5–3.0；估算基数低于 80 token 的轮次不采信（噪声太大）。
- `factor(model)`：进程内缓存；重启或换模型后首次用到时，从最近 200 条带 `model` / `prompt_estimate_tokens` / `first_prompt_tokens` 的真实 trace 回算（按估算量加权），无需持久化文件，也不需要数据库新表。
- 换模型时键不同、各算各的，因此"换成其它模型统计仍然准"是这套设计的直接结果，而不是靠经验调参。


### 2.3 接口变动（同步更新 `docs/api/接口契约.md` §5.1、§5.3、新增 §5.32）

- **流式对话 `POST /api/v1/agent/chat/stream`**：`done` 事件的数据里新增 `trace`，结构同 2.2。
- **历史消息 `GET /api/v1/agent/sessions/{session_id}/messages`**：每条消息新增 `trace` 字段（老记录为 `null`）。
- **上下文用量 `GET /api/v1/agent/sessions/{session_id}/context-usage`**：在原有字段之后**追加**两个字段，旧字段与旧前端逻辑完全不受影响：
  - `last_turn_usage`：最近一轮的真实链路用量，字段为 `record_id`、`created_at`、`ttft_ms`、`duration_ms`、`llm_rounds`、`retrieval_ms`、`prompt_tokens`、`completion_tokens`、`total_tokens`、`first_prompt_tokens`、`usage_source`；会话还没有完成的轮次时为 `null`。
  - `session_tokens`：整段会话累计用量 `{session_id, turns, prompt_tokens, completion_tokens, total_tokens, measured_turns, estimated_turns}`，其中 `measured_turns` 是真实用量轮数、`estimated_turns` 是估算轮数，两者之和等于 `turns`。
  - 原有 `used_tokens` / `breakdown` / `estimated` 的**口径已改为贴近真实**：见 2.5。
- **新增 `GET /api/v1/agent/trace/summary`**：见 2.4。

### 2.4 链路汇总接口

| 项目 | 内容 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/agent/trace/summary` |
| 鉴权 | 需要登录；`scope=all` 时**仅管理员** |

**查询参数：**

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `session_id` | 空 | 只统计指定会话；不传则统计该范围内全部会话 |
| `limit` | `100` | 取最近多少条带 trace 的已完成记录，取值 `1–1000` |
| `scope` | `mine` | `mine` = 只统计当前用户；`all` = 全站（仅管理员） |

**响应示例：**

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "turns": 120,
    "scope": "mine",
    "session_id": null,
    "avg_ttft_ms": 386.2,
    "p95_duration_ms": 4210.0,
    "avg_duration_ms": 1580.4,
    "avg_llm_rounds": 1.83,
    "tool_calls": 214,
    "top_tools": [{ "name": "search_knowledge", "count": 168 }],
    "prompt_tokens": 1123400,
    "completion_tokens": 48200,
    "total_tokens": 1171600,
    "avg_total_tokens": 9763.3,
    "usage_source": { "api": 118, "estimated": 2 }
  }
}
```

**错误码：** `1001` 参数错误（`scope` 不是 `mine` / `all`）；`1002` 未登录；`1003` 非管理员请求 `scope=all`。

**口径说明：** 分位数用"最近秩"算法（`trace.percentile`，与 `eval_e2e` 共用同一实现，避免两处口径漂移）；`ttft_ms` 为 `null` 的轮次不计入首字均值，但计入总耗时均值与轮数；只统计 `trace_json` 非空且已有回答的记录，因此进行中的轮次与老记录都不会进入汇总。

### 2.5 上下文用量圆圈改按真实口径（`chat/usage.py`）

旧实现有两个偏差，导致面板数字和实际发送量对不上（截图里"圆圈 875 / 本轮 3.1K"就是这么来的）：

1. 工具定义（`payload.tools`，实测约 1.5K tokens）完全没算；
2. 落库快照是回答前拍的，不含运行时追加的工具提示；且字符估算本身偏低约 1.2–1.3 倍。

新口径：

- **有真实锚点就用真值**：最近一轮 trace 是 `usage_source=api` 且带有配对样本时，取 `first_prompt_tokens / prompt_estimate_tokens` 作为换算比，把本地算出的三段明细整体等比放大到真值；`estimated=false`，前端不显示 `≈`。
- **没有真值才估算**：按 2.2.1 的模型系数换算，`estimated=true`，前端显示 `≈`；工具定义与工具提示的估算仍从最近一轮 trace 取（没有真实用量时 trace 不记配对样本，但工具开销照记）。
- **工具开销补进系统段**：`tools_estimate_tokens + hints_estimate_tokens` 加进 `system_and_tools` 后一起换算。
- **三段严格相加等于 `used_tokens`**：取整误差补在最大的一段上，`used_tokens == sum(breakdown)` 始终成立。

压缩判定（`context_budget.is_over_budget(messages, tools, model)`）也改为校准后的口径，并同时计入工具定义：准备阶段（`service.fit_budget`，由 `prepare_turn(tools=...)` 传入本轮工具定义）与工具循环每轮发送前（`streaming.before_round`）都用同一函数。


---

## 3. 处理流程（从提问到落库）

### 第 1 步：准备阶段先掐表（`chat/service.py: prepare_turn`）

在知识库检索与联网搜索前后各取一次 `time.perf_counter()`，差值记为 `retrieval_ms` 放进 `turn`。工具按需检索模式下没有预检索，该值为接近 0 的小数。

### 第 2 步：流式请求带上用量开关（`llm/client.py`、`documents/loop.py`）

- 请求体在 `stream=true` 时追加 `"stream_options": {"include_usage": true}`（由 `LLM_STREAM_INCLUDE_USAGE` 控制，默认开）。
- `include_usage` 会让部分厂商**单独发一条 `choices` 为空、只带 `usage` 的尾包**。因此解析顺序必须是**先读 `chunk["usage"]`，再判断 `choices` 是否为空**——顺序反了就会把真实用量整包丢掉，这正是旧实现的漏洞。
- `normalize_usage()` 把厂商的 usage 归一化成三个非负整数；字段缺失、类型是字符串、全为 0 时返回 `None`，交给上层估算。
- `iter_sse_events()` 多产出一种 `{"type": "usage", "usage": {...}}` 事件；`documents/stream.py` 的 `iter_stream_events()` / `parse_completion_full()` 同样把 usage 带出来（后者返回值从 3 元组变为 4 元组）。

### 第 3 步：工具循环逐轮累加（`documents/loop.py: run_turn`）

每次模型调用结束把该轮 usage 加进 `usage_totals`，只要有任意一轮拿到真实用量就把 `source` 标为 `api`。整轮结束时额外产出一个 `usage` 事件：

```json
{ "event": "usage", "data": { "prompt_tokens": 9240, "completion_tokens": 318, "total_tokens": 9558, "llm_rounds": 2, "source": "api", "first_prompt_tokens": 6280 } }
```

`llm_rounds` 用循环步数 `step`，即真正调了几次模型。`first_prompt_tokens` 取**第一轮**的 `prompt_tokens`：这一轮带着完整历史发送，最接近"当前上下文有多大"；后续轮次是在该轮基础上追加工具结果，不能代表历史规模。

### 第 3.1 步：非工具路径也要真实用量（`llm/client.py`、`chat/service.py`）

普通问答（含图片问答）以前只用 `stream_chat_completion()` 的文本增量，厂商回传的 usage 被直接丢弃，导致这些轮次永远只能估算。现在：

- `llm.client` 增加 `begin_usage_capture()` 上下文（`ContextVar`）与 `record_usage()`，`stream_chat_completion()` 协议与调用方式不变，只把尾包 usage 收进当前采集槽；
- `service.stream_answer()` 用采集槽包住模型调用，结束后把最后一条 usage 写进 `turn["plain_usage"]`；
- `stream_turn` 收到 `plain_usage` 后 `tracer.add_usage(..., source="api")`，并登记原始估算，因此**普通问答也能参与校准**。
- 视觉模型（`vision/providers.py`）同样走同一采集槽，`stream_options.include_usage` 跟随 `LLM_STREAM_INCLUDE_USAGE` 开关（不认该字段的厂商关掉开关后两条链路一起降级，不会让图片问答 400）。

### 第 4 步：流式转发时同步打点（`chat/routes/streaming.py`）

`stream_turn` 一进来就 `TurnTracer(...).start()`，并写入 `retrieval_ms`；随后在事件循环里：

| 事件 | 动作 |
| --- | --- |
| 第一段非空 `token` | `mark_first_token()`（只记第一次），随后每段都调也不会被覆盖 |
| `tool_call` | `tool_started(id, name)` 记起点 |
| `tool_result` | `tool_finished(id, name, ok)` 结算成一条 span |
| `usage` | `add_usage(...)` 累加用量与轮数，不推给前端；同时拿到 `first_prompt_tokens` |

进入工具循环前先 `tracer.set_prompt_estimate(完整请求估算, 工具定义估算, 工具提示估算)`，与真实用量配对后写进 trace，供校准使用。

### 第 5 步：收尾定口径、落库、下发（`streaming.py`、`chat/service.py`）

- 若 `usage_source` 仍是 `estimated`，用 `context_budget.estimate_request(本轮 messages, 工具定义)` 和 `estimate_text(回答)` 现场估一遍再 `set_estimated_tokens()`，保证估算口径下 `prompt/completion` 也有值（工具定义也计入）。
- `trace = tracer.finish()`（幂等，可重复调用返回同一份），同时写进 `turn["trace"]` 与 `done` 事件；第一次 `finish()` 时若本轮有真实用量与配对估算，会顺带 `token_calibration.record(...)` 更新按模型的系数（用 `_calibration_fed` 保证只记一次）。
- `service.save_answer()` 把 `trace` 交给 `store.set_output()` 写进 `trace_json`，与回答、思考、工具、依据在同一次提交里落库。
- 用户中途停止不会有 `done`，`output` 为空，`trace_json` 也不写，因此不会污染汇总。

### 第 6 步：聚合查询（`chat/trace.py: summarize_traces`）

`store.trace_rows()` 按 `id desc` 取最近 N 条 `trace_json` 非空且 `output` 非空的记录，按 `user_id` / `session_id` 过滤后用 Python 聚合出均值与分位数。能力函数本身**不做权限判断**，管理员校验放在路由层（`routes/trace_summary.py`），符合"能力与传输分离"的分层要求。

---

## 4. 配置项

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `LLM_STREAM_INCLUDE_USAGE` | `1` | 流式请求是否带 `stream_options.include_usage`（文本与视觉两条链路共用）。个别兼容接口不认这个字段时可设 `0` 降级，此时 `usage_source` 全部为 `estimated`（功能不受影响，只是用量变回估算） |

复用已有配置，无新增开关：

- `CONTEXT_WINDOW_TOKENS` / `CONTEXT_COMPACT_RATIO` / `CONTEXT_COMPACT_MAX_TOKENS`：`context-usage` 的 `window_tokens` / `threshold_tokens` 仍来自这里，与压缩逻辑完全一致。
- 汇总接口的 `limit` 上限 1000 是代码里的硬约束，不做配置。

---

## 5. 前端交互

- **回答下方的耗时摘要（`chat/ThinkingBlock.vue`）**：思考面板底部新增一行 11px 小字，例如 `首字 412ms · 总 1.8s · 9.6K tokens`，比正文和依据更淡。没有 `trace` 或 `duration_ms` 为 0 时不显示；只有当轮没有任何思考/工具/依据、仅剩耗时摘要时，面板标题显示"本轮用时"而不是"已思考"。
- **真实与估算的区分**：`usage_source=estimated` 时 token 数前加 `≈`，并在 `title` 提示"厂商未返回用量，按本地估算"；`api` 时不加符号，`title` 为"用量由模型厂商返回"。前端不解释内部原因，只做这一处标记。
- **流式与历史的字段对齐（`chat/useChat.js`、`ChatPanel.vue`）**：流式期间 `streaming.trace = null`（面板不显示耗时摘要，因为本轮还没结束）；`done` 到达时写入 `data.trace`；历史列表每条消息直接带 `trace`，刷新后回看的展示与刚答完完全一致。
- **接口封装（`js/api.js`）**：新增 `fetchTraceSummary({sessionId, limit, scope})`，对应契约 5.32；`fetchContextUsage` 无需改动即可拿到新增的 `last_turn_usage` / `session_tokens`（现有 `ContextUsage.vue` 只读旧字段，因此这两个新字段目前由前端按需取用，不影响现有用量圆圈）。
- **上下文用量圆圈（`chat/ContextUsage.vue`）**：显示"已用 / 窗口"与三段明细；`estimated=false` 时不显示 `≈`（数字来自最近一轮真实 prompt 的等比换算），估算兜底时才显示 `≈`。本轮真实用量与整会话累计是同一接口返回的补充信息，供后续做详情面板使用。

---

## 6. 测试清单

测试文件：`backend/app/agent/chat/tests/test_trace_and_usage.py`（27 个用例）、`backend/app/agent/chat/tests/test_token_calibration.py`（16 个用例，含"估算兜底仍计工具开销"回归），以及被同步修改的 `backend/app/agent/documents/tests/test_stream.py`。

| 场景 | 用例 |
| --- | --- |
| 尾包 `choices=[]` 仍能读到 usage（解析顺序回归） | `test_stream_tail_packet_with_empty_choices_carries_usage` |
| `LLM_STREAM_INCLUDE_USAGE=0` 时不解析用量 | `test_llm_sse_events_respect_include_usage_switch` |
| 只取最后一条 usage 包 | `test_parse_sse_usage_returns_last_packet` |
| 非流式响应解析 usage；无 usage 时为 `None` | `test_nonstream_completion_parses_usage`、`test_parse_completion_full_extracts_thinking` |
| usage 非法/空值一律返回 `None` | `test_normalize_usage_rejects_invalid_or_empty` |
| 工具循环多轮用量累加；无用量时标 `estimated` | `test_tool_loop_usage_sums_each_round`、`test_tool_loop_marks_estimated_without_usage` |
| `TurnTracer` 的首字/总耗时、未 start、工具 span、口径回落 | `test_tracer_measures_ttft_and_duration`、`test_tracer_without_start_returns_zero_duration_and_no_ttft`、`test_tracer_records_tool_spans_and_rounds`、`test_tracer_api_usage_sums_and_estimated_fallback` |
| 分位数算法 | `test_percentile_nearest_rank` |
| `done` 事件带 trace（真实用量 / 估算兜底），且与落库同一份 | `test_stream_turn_done_trace_uses_api_usage`、`test_stream_turn_falls_back_to_estimated_usage` |
| 工具循环的 `usage` 事件带第一轮真实 prompt | `test_tool_loop_usage_sums_each_round` |
| 流式层登记校准样本并更新模型系数 | `test_stream_turn_records_calibration_sample` |
| 非工具路径的真实用量也能进 trace 并参与校准 | `test_plain_stream_usage_is_captured` |
| 工具定义计入估算；加工具后越线 | `test_estimate_tools_counts_schema_definition`、`test_estimate_request_includes_tools`、`test_is_over_budget_counts_tools`、`test_estimate_tools_handles_unserializable` |
| 校准系数：默认 1.0、平滑、上下限、忽略小样本、按 trace 回算、换算 | `test_factor_defaults_to_one_without_samples`、`test_record_updates_factor_and_smooths`、`test_record_ignores_tiny_or_invalid_samples`、`test_record_clamps_extreme_ratios`、`test_factor_seeded_from_persisted_traces`、`test_calibrate_applies_factor` |
| 用量面板以真实 prompt 为锚点等比换算、工具开销补进系统段、三段求和一致、估算兜底与模型系数 | `test_usage_anchors_on_real_prompt_and_scales_breakdown`、`test_usage_adds_tools_and_hints_to_system_part`、`test_usage_keeps_sum_consistent_after_scaling`、`test_usage_falls_back_to_estimated_without_real_prompt`、`test_usage_estimated_fallback_uses_model_factor`、`test_usage_ignores_estimated_turns_as_anchor` |
| 落库与历史消息回读 | `test_trace_json_persisted_and_returned_in_messages` |
| 老库自动补 `trace_json` 列且数据不丢 | `test_ensure_record_columns_adds_trace_json` |
| 汇总接口 `mine` / `all` / 单会话过滤与各指标 | `test_trace_summary_mine_and_all_scope` |
| 汇总接口权限：非管理员 `all` → `1003`、非法 scope → `1001`、未登录 → `1002` | `test_trace_summary_scope_all_rejected_for_non_admin` |
| `context-usage` 新字段且旧字段不变 | `test_context_usage_exposes_last_turn_and_session_tokens` |
| `eval_e2e` 数据集结构与必需场景覆盖 | `test_eval_dataset_covers_required_scenarios` |
| 单题打分：通过/失败明细、越权拒答、缺资料拒答 | `test_score_case_passes_and_reports_failures`、`test_score_case_unauthorized_requires_tool_rejection`、`test_score_case_missing_data_refusal` |
| 整轮评测：离线 14 道全过、各维度比率计算 | `test_evaluate_e2e_offline_dataset_all_pass`、`test_evaluate_e2e_computes_rates_on_custom_cases` |

---

## 7. 文档与契约变更

- `docs/api/接口契约.md`：
  - §5.1 事件表与字段说明补充 `done.trace`；
  - §5.3 历史消息响应补充 `trace`，并新增 §5.3.1 上下文用量（含 `last_turn_usage`、`session_tokens`）；
  - 新增 §5.32 `GET /api/v1/agent/trace/summary`；
  - 第 7 节接口总表补充 `5.3.1`、`5.32` 两行。
- `backend/env.example`：补充 `LLM_STREAM_INCLUDE_USAGE=1`。
- 本文档与对应代码放在同一次提交。

---

## 8. 风险与限制

- **厂商兼容性**：`stream_options.include_usage` 并非所有 OpenAI 兼容接口都认。不认的接口一般会忽略该字段（无害，退回估算），个别接口可能直接 400；此时用 `LLM_STREAM_INCLUDE_USAGE=0` 关掉即可，不影响主流程。
- **尾包解析顺序是硬约束**：一旦有人把"先判 `choices` 为空"改回解析开头，真实用量会**静默**全部丢失（不会报错，只是 `usage_source` 全变 `estimated`）。已用专门用例锁住这一点。
- **估算与真实的偏差**：`estimated` 口径按字符数估算，中文场景偏差通常在 10%–30%，只用于展示趋势与兜底，不应作为结算依据。汇总接口同时给出 `usage_source` 分布，就是为了让人一眼看出数据可靠性。
- **校准依赖厂商回传用量**：`LLM_STREAM_INCLUDE_USAGE=0`、厂商不认该字段或图片模型不回用量时，系数停在旧值（或 1.0），用量面板退回估算并显示 `≈`。系数从 trace 回算依赖至少一条真实样本；新模型前一两轮仍可能偏，属预期。
- **锚点是"第一轮的完整请求"**：工具循环里首轮 prompt 包含完整历史，用它换算上下文占比是最接近的口径；如果首轮之后的工具结果很长，本轮实际累计消耗会明显高于面板显示，这是刻意区分"上下文有多满"与"这一轮烧了多少"。
- **系数有上下限与平滑**：极端单轮（工具输出被截断、厂商统计异常）不会把系数一次带飞；代价是偏差收敛慢，通常需要 3–5 轮。
- **汇总样本有上限**：`limit` 最大 1000 条，统计的是"最近 N 轮"而不是全量历史；跨库统计不适合拿来做月度账单。
- **聚合只读已完成轮次**：进行中、被停止、老版本没有 `trace_json` 的记录都不计入，因此 `turns` 会小于真实提问数，这是刻意的——半截数据会污染均值。
- **`eval_e2e` 的离线用例是 stub**：默认跑的是用例自带的模拟结果，验证的是"打分逻辑与数据集结构"，不等于真实模型表现；接真实模型需传 `runner`。
- **`documents/stream.py` 的签名变更**：`parse_completion_full` 从 3 元组变成 4 元组，属于内部破坏性改动，已同步全部调用点；外部模块若直接调用需一并修改。

---

## 9. 实施顺序 & 当前状态

1. 底层解析：`normalize_usage`、尾包 usage 读取、`parse_sse_usage`、非流式 usage；
2. 工具循环逐轮累加并产出 `usage` 事件；
3. `TurnTracer` 与 `percentile` / `summarize_traces` 能力层；
4. 流式路由打点、估算兜底、`done.trace` 下发与落库（含老库补列）；
5. `context-usage` 追加 `last_turn_usage` / `session_tokens`，新增 `trace/summary` 路由与管理员校验；
6. 端到端评测 `eval_e2e` 与 15 道用例；
7. 前端耗时摘要与 `fetchTraceSummary` 封装，补契约与本文档。

**当前状态**：

- 已完成：上述 1–7 全部实现；token 统计口径对齐真实值（2.2.1 校准、2.5 用量面板锚定真实 prompt、工具定义计入估算与压缩判定、非工具路径采集真实用量）。后端全量 `834 passed`（借用环境缺 `python-pptx` 时 `test_pptx_gets_logo_on_every_slide` 会报缺模块，补上依赖后通过），其中 `test_trace_and_usage.py` 27 个、`test_token_calibration.py` 16 个用例；`eval_e2e` 离线 15/15 通过；前端 `vite build` 通过。
- 未做（后续）：前端管理台看板页面、成本折算、实时指标导出、历史记录用量回填；校准系数未做持久化（重启后从 trace 回算，已够用）。
