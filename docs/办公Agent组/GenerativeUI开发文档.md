# Generative UI 开发文档

## 1. 目标与范围

办公 Agent 的回答此前只有文字（外加工具卡片、审批卡片）。课表、选课候选、历年录取分数趋势、天气这几类信息，"一张图/一张表看一眼"比读一段话清楚得多，但让模型直接输出 HTML 或 SVG 会让前端出现**可注入面**：模型（或间接指挥模型的资料）可以塞进 `<script>`、`onerror`、外链图片。

本期做的是**受白名单约束的结构化卡片**：模型只能给四类组件（`schedule_grid` / `course_picker` / `chart` / `kv_card`）的结构化字段，后端逐字段校验，前端用纯 Vue + 内联 SVG 渲染。模型给不出任意标记，注入面因此不存在。

- **本期实现**：
  1. **协议层**：`ui/models.py` 定义四类 widget、字段白名单、危险字段拒绝、条数/长度/体积上限、`WidgetError`；`build_widget` / `validate_widget` / `signature` 三个入口。
  2. **能力层**：`ui/service.py` 提供四个业务构建器（`timetable_widget` / `course_picker_widget` / `admission_widget` / `weather_widget`）与"本轮卡片收集队列"（ContextVar，按内容签名去重、每轮上限 6 张）。
  3. **工具层**：新增 `render_widget` 工具，模型按需把手上已有数据渲染成卡片；工具 docstring 直接说明何时该用/不该用。
  4. **业务工具自带卡片**：排课 4 个查询工具、录取分数工具、天气 MCP 工具在返回文本之外顺带附卡。
  5. **SSE 实时下发**：新增 `ui_widget` 事件（逐张推送，带 `tool_call_id`），`done.widgets` 汇总本轮全量卡片。
  6. **落库与历史恢复**：`agent_chat_records.widgets_json` 存本轮卡片，`GET /sessions/{id}/messages` 的 `widgets` 字段回读，刷新后由前端组件重新渲染。
  7. **老库兼容**：`ensure_record_columns()` 幂等补 `widgets_json` 列。
  8. **前端渲染**：`frontend/src/views/agent/widgets/` 五个组件 + 四个 composable，纯 Vue + SVG，不引入图表库。
  9. **交互**：选课候选卡片点击 → 输入框预填选课指令（不自动发送）。
- **本期不做**：
  - 卡片内直接执行写操作（选课仍要走"确认执行"审批，卡片只负责预填指令）；
  - 任意 HTML / Markdown / 自定义 SVG 渲染（这是刻意的安全边界，不打算放开）；
  - 图表的高级形态（堆叠柱、双 Y 轴、缩放、导出图片），当前只有柱/折线/饼；
  - 卡片数据的二次查询（卡片只展示工具已经返回过的数据，前端不再回后端请求）；
  - 卡片的用户级收藏 / 导出 / 跨会话复用；
  - 流式"边生成边改卡片"（卡片是一次性完整下发，不是增量）；
  - 为 Generative UI 单独开辟工具轮（普通闲聊不会被拖进工具循环）；
  - `backend/env.example` 补录 `UI_WIDGETS_ENABLED`（见第 8 节）。

---

## 2. 数据模型与接口设计

### 2.1 卡片对象（四种来源同一形状）

`ui/models.py: build_widget` 的返回值即 SSE `ui_widget` 事件、`done.widgets`、历史消息 `widgets`、`widgets_json` 落库**共用的同一份结构**：

```json
{
  "widget_id": "W-3F9A1C7B2D4E",
  "type": "schedule_grid",
  "title": "我的课表",
  "caption": "可选说明",
  "data": { "...": "按 type 各自的结构" }
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `widget_id` | `string` | 唯一的卡片 ID，格式 `W-` + 12 位大写十六进制（`new_widget_id()`）；`validate_widget()` 会保留传入值 |
| `type` | `string` | 四类之一：`schedule_grid` / `course_picker` / `chart` / `kv_card` |
| `title` | `string` | 卡片标题，必填，≤60 字 |
| `caption` | `string` | 可选，≤160 字；为空时不出现该字段 |
| `data` | `object` | 按 `type` 走各自的字段白名单（见 2.3） |

`ui_widget` 事件额外带 `tool_call_id`（前端把卡片挂到对应工具调用上）；`done.widgets` 与 `widgets_json` 落库前会剥掉它（`chat/routes/streaming.py`），历史消息里只存卡片本身。

### 2.2 四类 widget 的 schema 白名单

字段白名单即"允许出现的键"，**未知字段一律拒绝**（不是忽略）；`DANGEROUS_KEYS` 里的键（`html` / `innerhtml` / `outerhtml` / `svg` / `script` / `style` / `iframe` / `object` / `embed` / `src` / `href` / `srcdoc` / `formaction` / `xlink:href` / `onload` / `onerror` / `onclick` / `onmouseover` / `onfocus` / `onchange` / `__proto__` / `constructor` / `prototype`）以及任何 `on*` 前缀键，拒绝时会给出"可能承载脚本/样式/外链"的明确原因，模型可据此自行修正。

所有文本字段走 `_clean_text`：去控制字符、空白压成单行、**含 `<tag>` / `</tag>` / `<!...` 即拒绝**、按字段限长。

#### 2.2.1 `schedule_grid` 课表网格

```json
{
  "days": [
    {
      "weekday": 1,
      "label": "周一",
      "items": [
        { "title": "编译原理", "subtitle": "王老师", "room": "C1-101",
          "start_period": 1, "end_period": 2, "tag": "" }
      ]
    }
  ],
  "total": 1,
  "footer": "已选 1 门，共 3.0 学分"
}
```

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `days` | `array` | 必填、非空，≤7 组；`weekday` 不可重复 |
| `days[].weekday` | `int` | 1–7 |
| `days[].label` | `string` | ≤12 字；缺省自动补 `周{weekday}` |
| `days[].items` | `array` | 可省略（缺省 `[]`），≤20 条/天，全部天数合计 ≤120 条 |
| `items[].title` | `string` | 必填，≤40 字 |
| `items[].subtitle` / `room` / `tag` | `string` | ≤40 / ≤24 / ≤12 字 |
| `items[].start_period` / `end_period` | `int` | 1–20，且 `end_period ≥ start_period` |
| `total` | `int` | 0–500；缺省取实际条目数 |
| `footer` | `string` | ≤120 字，可选 |

#### 2.2.2 `course_picker` 选课候选

```json
{
  "courses": [
    { "course_id": "C-001", "name": "数据结构", "teacher": "张老师", "credits": 3,
      "slots": ["周一 第1-2节 A1-205"], "remaining": 20,
      "enrolled": false, "conflict": false, "full": false, "tags": ["推荐"] }
  ],
  "total": 1,
  "intent": "drop",
  "hint": "共 1 门，已选 0 门、0/30 学分",
  "footer": ""
}
```

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `courses` | `array` | 必填、非空，≤20 条 |
| `courses[].course_id` / `name` | `string` | 必填，≤24 / ≤48 字 |
| `courses[].teacher` | `string` | ≤24 字 |
| `courses[].credits` | `number` | 0–30，可选，保留 4 位小数 |
| `courses[].slots` | `string[]` | ≤4 条，每条 ≤40 字，空串自动剔除 |
| `courses[].remaining` | `int` | 0–100000，可选 |
| `courses[].enrolled` / `conflict` / `full` | `bool` | 可选 |
| `courses[].tags` | `string[]` | ≤3 条，每条 ≤10 字；**不接受空串**（空标签直接拒绝） |
| `intent` | `string` | 可选，`enroll`（缺省）/ `drop`。决定每行按钮语义：`enroll` 为「选这门」、`drop` 为「退这门」；`drop` 时不再给已选课程打「已选」标签，也不按已选/冲突/满员置灰。缺省值不落字段 |
| `total` | `int` | 必填，0–500（注意：与 `schedule_grid` 不同，这里没有缺省） |
| `hint` | `string` | ≤160 字，可选 |
| `footer` | `string` | ≤120 字，可选 |

**意图来源**：`schedule_my_courses`（已选课程）产出的卡片固定 `intent="drop"`；`schedule_list_courses` 与 `render_widget` 缺省为 `enroll`。前端点按钮只预填指令（`帮我选「X」…` / `帮我退掉「X」…`），仍由用户按发送、再经审批执行。

#### 2.2.3 `chart` 图表

```json
{
  "chart_type": "line",
  "labels": ["2022", "2023", "2024"],
  "series": [{ "name": "最低分", "values": [560, 558, 561] }],
  "unit": "分",
  "footer": "数据仅供参考"
}
```

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `chart_type` | `string` | `bar` / `line` / `pie`，缺省 `bar` |
| `labels` | `string[]` | 必填、非空，≤24 条，每条 ≤16 字 |
| `series` | `array` | 必填、非空，≤4 组；`pie` **只能 1 组** |
| `series[].name` | `string` | 必填，≤24 字 |
| `series[].values` | `number[]` | 必填，条数**必须等于** `labels` 条数；每个值 −1e9～1e9 的有限数 |
| `unit` | `string` | ≤8 字，可选 |
| `footer` | `string` | ≤120 字，可选 |

#### 2.2.4 `kv_card` 键值卡片

```json
{
  "items": [
    { "label": "天气", "value": "晴", "emphasis": true },
    { "label": "气温", "value": "18°C" }
  ],
  "badge": "实时天气",
  "footer": "数据来源 Open-Meteo"
}
```

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `items` | `array` | 必填、非空，≤12 条 |
| `items[].label` | `string` | 必填，≤16 字 |
| `items[].value` | `string` | 必填，≤48 字（数值请由调用方格式化成字符串） |
| `items[].emphasis` | `bool` | 可选，前端加粗突出 |
| `badge` | `string` | ≤16 字，可选（右上角角标） |
| `footer` | `string` | ≤120 字，可选 |

**整体上限**：单张卡片 `json.dumps(..., ensure_ascii=False)` 后 ≤12000 字符（`MAX_WIDGET_CHARS`），超出抛「卡片内容过大」；一轮最多展示 **6** 张（`MAX_WIDGETS_PER_TURN`），超出直接丢弃。

### 2.3 `render_widget` 工具

定义见 [`backend/app/agent/ui/widget_tools.py`](file:///d:/project/lazylan-s-agent/backend/app/agent/ui/widget_tools.py)，参数：

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `widget_type` | `string` | 是 | 四类之一 |
| `title` | `string` | 是 | 卡片标题 |
| `data` | `object` | 是 | 按类型走白名单 |
| `caption` | `string` | 否 | 一句可选说明 |

工具返回 `{"summary": "已渲染图表「…」", "widget_type": "...", "widget_title": "..."}`，并额外挂一个 `widget` 键；**`widget` 在工具循环里会被 `pop` 掉**，不进入回灌给模型的工具消息（模型不需要重复读整份卡片数据，省 token），只用于推 `ui_widget` 事件。校验失败抛 `ToolError`（错误信息回灌给模型让它自己改参数），此时不产生卡片。

挂载口径（`chat/routes/chat_stream.py`）：`use_widget_tools = bool(tool_names) and not image_file_ids and config.ui_widgets_enabled()`。也就是说：

- 本轮本来就进工具循环（知识库/排课/录取/天气/界面动作任一工具），才追加 `render_widget`；
- 纯图片对话不挂；
- 普通闲聊**不会**为了卡片被拖进工具循环（多一轮模型调用、回答变慢）。

### 2.4 SSE `ui_widget` 与 `done.widgets`

`chat/routes/streaming.py`：

| 事件 | 数据 | 说明 |
| --- | --- | --- |
| `ui_widget` | `{widget_id, type, title, caption?, data, tool_call_id}` | 一张卡片；在产出它的那个工具的 `tool_result` **之前**推送（工具循环里先剥卡片、推事件，再推完工回执），`tool_call_id` 仅用于 SSE |
| `done.widgets` | `[{widget_id, type, title, caption?, data}]` | 本轮全量卡片，与逐条 `ui_widget` 内容一致、已剥掉 `tool_call_id` |

推送链路有两条，最终在前端按 `widget_id` / 内容签名去重：

1. **工具循环内**：`documents/loop.py` 从工具结果里 `pop("widget")` → `validate_widget` → `collect`（同签名只登记一次）→ 推 `ui_widget`（带 `tool_call_id`）。
2. **流式层兜底**：循环结束后，把 `turn_widgets()` 中"已登记但没经事件发出"的卡片按签名比对后补推一次，保证"收集到 = 前端看得到"。

流式层收到 `ui_widget` 时**再校验一次**（工具可能来自 MCP 等未受控来源），不合规的静默丢弃并记 warning，不打断本轮回答。非工具轮次（`tool_names` 为空）不产生任何 `ui_widget`，`done.widgets` 为 `[]`。

### 2.5 历史消息 `widgets` 字段

`store.recent_records()` 的每条记录新增 `widgets`：

```json
{
  "id": 120,
  "user_message": "我的课表",
  "output": "……",
  "widgets": [
    {
      "widget_id": "W-3F9A1C7B2D4E",
      "type": "schedule_grid",
      "title": "我的课表",
      "data": {
        "days": [
          { "weekday": 1, "label": "周一", "items": [{ "title": "数据结构", "room": "A1-205", "start_period": 1, "end_period": 2 }] }
        ],
        "total": 1
      }
    }
  ]
}
```

- 新记录：`set_output(..., widgets=turn["widgets"] or None)` 写入 `widgets_json`；
- 旧记录 / 本轮没有卡片：`widgets_json` 为 `NULL`，回读为 `[]`；
- `widgets_json` 内容损坏（非法 JSON 或不是数组）：`_parse_json_list` 兜底返回 `[]`，不抛错、不影响这条消息的其它字段。

### 2.6 表结构与旧库兼容迁移

`AgentChatRecord`（[`backend/app/agent/chat/models.py`](file:///d:/project/lazylan-s-agent/backend/app/agent/chat/models.py)）新增一列：

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `widgets_json` | `TEXT NULL` | 本轮卡片 JSON 数组；无卡片时为 `NULL` |

`ensure_record_columns()`（`chat/store.py`）对 SQLite 老库幂等补列：`PRAGMA table_info(agent_chat_records)` 读现有列 → 缺哪列补哪列（`thinking` / `tools_json` / `sources_json` / `grounding_json` / `trace_json` / `widgets_json`）→ `ALTER TABLE ... ADD COLUMN widgets_json TEXT`。已有数据不动，非 SQLite 直接跳过（交给迁移工具）。

### 2.7 降级与安全规则

1. **构建失败不出卡片**：`service._build()` 捕获 `WidgetError` 与其它异常，只记日志返回 `None`；业务工具照常返回文本（卡片是"锦上添花"，不能把成功的工具调用变成失败）。
2. **来源不可信也照样校验**：MCP 工具等外部来源附带的 `widget` 在工具循环里重新 `validate_widget`，不通过就丢。
3. **前端二次兜底**：`normalizeWidget()` 只做结构投影与类型对齐，异常输入返回 `null`；`WidgetRenderer` 遇未知类型渲染「暂不支持展示这类卡片」，绝不猜测内容。
4. **绝不 `v-html`**：所有卡片字段按纯文本插值；图表是前端自己算坐标画的 SVG，不是后端传 SVG。
5. **去重**：后端按 `signature`（`type + title + data` 的稳定 JSON，忽略 `widget_id`）在同一轮内去重；前端按 `key`（`widget_id`，缺省时 `sig-<签名>`）在流式与 `done.widgets` 合并时去重。
6. **开关关闭时整体闭嘴**：`UI_WIDGETS_ENABLED=0` → 不挂 `render_widget`、业务工具不附卡、SSE 不产生 `ui_widget`、`done.widgets` 为 `[]`，其余行为（文本回答、工具调用、审批）完全不变。

---

## 3. 处理流程

### 第 1 步：请求进入，决定是否挂 `render_widget`（`chat/routes/chat_stream.py`）

`tool_names` 由知识库 / 排课 / 录取 / 天气 / 界面动作各开关拼出；满足 `bool(tool_names) and not image_file_ids and config.ui_widgets_enabled()` 时追加 `render_widget`，并把 `RENDER_WIDGET_TOOL` 导入以注册工具。纯闲聊与图片对话不挂。

### 第 2 步：系统提示词注入渲染规范（`chat/routes/streaming.py` + `ui/prompt.py`）

`specs` 里出现 `render_widget` 才调用 `with_widget_tools(messages)`，把 `WIDGET_RULES` 并入系统消息：只渲染已有真实数据、业务工具已自带卡片时不重复、卡片不代替文字结论、只填结构化字段。关闭开关时这段提示词不出现（测试断言的就是这个口径）。

### 第 3 步：工具触发产卡

两条路径：

- **业务工具自带**：`schedule_list_courses` / `schedule_query` / `schedule_my_timetable` / `schedule_my_courses` 调 `widget_service.timetable_widget()` / `course_picker_widget()`；`admission_scores` 调 `admission_widget()`；天气 MCP handler（`mcp/client.py: make_tool_handler`）对 `get_weather` / `get_forecast` 调 `weather_widget()`。统一 `attach(result, widget)` 挂到工具结果上。
- **模型主动调用**：模型调 `render_widget(widget_type, title, data, caption)`，内部 `models.build_widget()` 校验后 `attach()` 到返回结果。

业务构建器（`ui/service.py`）的输入输出口径：

| 构建器 | 输入来源 | 产出 |
| --- | --- | --- |
| `timetable_widget(days, title, total, footer, caption)` | `schedule/service.py` 的 `query_timetable` / `my_timetable` 的 `days` | `schedule_grid`；空分组自动跳过，全空返回 `None` |
| `course_picker_widget(items, title, hint, footer, caption, limit=20)` | `course_catalog` / `my_courses` 的课程项 | `course_picker`；按 `enrolled` / `conflicts_with_enrolled` / `full` 自动打「已选 / 时间冲突 / 已满」标签；超过 `limit` 且无 `hint` 时自动补「清单共 N 门，卡片只展示前 20 门」 |
| `admission_widget(result)` | `admission/service.query()` | 非分专业且 ≥2 个年份 → `chart`（line，「{省} 历年最低录取分」）；否则 → `kv_card`（「{省}录取分数」，省份/年份/专业/记录数/最低分/最高分/数据更新） |
| `weather_widget(tool_name, text)` | 天气 MCP 返回的纯文本 | `kv_card`；`get_forecast` 出「{地点} 天气预报」，其余出「{地点} 当前天气」（天气/气温/湿度/风速/今日气温/降水概率按正则取）；文本以「定位失败 / 查询天气失败」开头或解析不出字段则 `None` |

### 第 4 步：工具循环校验、去重、推事件（`documents/loop.py`）

`run_turn` 入口 `widget_service.begin_turn()` 清空本轮队列；每次工具执行完：

1. `widget = result.pop("widget", None)` —— 卡片从回灌内容里剥离；
2. `validate_widget(widget)`，`WidgetError` 只记 warning；
3. `collect(clean_widget)`：同签名已存在或已满 6 张 → 返回 `False`，不推；
4. 通过则 yield `{"event": "ui_widget", "data": {**clean, "tool_call_id": call["id"]}}`。

这一步发生在推 `tool_result` **之前**：卡片先到前端，工具完工回执紧随其后。随后才 `registry_dumps(result)` 回灌给模型（此时 `widget` 已不在 result 里）。

### 第 5 步：流式层二次校验与兜底补推（`chat/routes/streaming.py`）

`stream_turn` 维护 `widgets: list[dict]`。收到 `ui_widget` 时 `_clean_widget()` 再校验一次（保留 `tool_call_id`），通过则入列表并 `yield sse("ui_widget", widget)`。工具循环结束后，用签名集合比对 `widget_service.turn_widgets()`，补推未发出的卡片。`finally` 里 `reset_turn_widgets()` 清队列，避免串到下一个请求。

### 第 6 步：落库（`chat/service.py` → `chat/store.py`）

正常跑完（未被用户停止）才写库：`turn["widgets"]` = 剥掉 `tool_call_id` 的卡片列表 → `save_answer` → `set_output(..., widgets=turn["widgets"] or None)` → `record.widgets_json = json.dumps(widgets, ensure_ascii=False)`。没有卡片时写 `NULL`。

### 第 7 步：`done` 下发

`done` 事件带 `widgets`（与逐条 `ui_widget` 一致、无 `tool_call_id`）。前端断线重连或漏事件时用它在一次里补齐。

### 第 8 步：历史恢复（`session_messages` + 前端）

`GET /sessions/{id}/messages` 的每条记录带 `widgets`（`_parse_json_list(row.widgets_json)`）。前端 `useChat` 初始化记录时 `mergeWidgets([], item.widgets)` 规范化；`ChatPanel` 用 `WidgetRenderer` 逐张渲染。历史卡片**不重新校验业务数据**（后端落库前已校验），前端只做结构投影。

---

## 4. 配置项

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `UI_WIDGETS_ENABLED` | `1` | Generative UI 总开关（`config.ui_widgets_enabled()`）。设 `0` 后不挂 `render_widget`、业务工具不再附卡、SSE 不产生 `ui_widget`、`done.widgets` 为 `[]`；文本回答与审批等其余行为不变 |

代码常量（**不是环境变量**，不提供配置，见 `ui/models.py`；改这些要改代码并跑测试）：

| 常量 | 值 | 含义 |
| --- | --- | --- |
| `WIDGET_TYPES` | `("schedule_grid", "course_picker", "chart", "kv_card")` | 支持的四类组件 |
| `MAX_WIDGETS_PER_TURN` | `6` | 一轮最多展示的卡片数 |
| `MAX_TITLE` / `MAX_CAPTION` / `MAX_FOOTER` | `60` / `160` / `120` | 标题 / 说明 / 页脚字数上限 |
| `MAX_WIDGET_CHARS` | `12000` | 单张卡片序列化后的字符上限 |
| `CHART_TYPES` | `("bar", "line", "pie")` | 图表类型 |
| `DANGEROUS_KEYS` | 23 个键 | 拒绝的字段名（html/script/style/href/on*/原型污染键等） |

提示词常量（`ui/prompt.py`）：`WIDGET_RULES` 四条规定，随 `render_widget` 挂载状态决定是否并入系统消息；`with_widget_tools()` 复制消息列表、不改动入参。

说明：

- `UI_WIDGETS_ENABLED` 定义在 [`backend/app/agent/config.py`](file:///d:/project/lazylan-s-agent/backend/app/agent/config.py)（`ui_widgets_enabled()`），读取 `backend/.env`；取值 `0` / `false` / `no` / `off` 视为关闭。
- 上限写死在代码里而不是配置，是为了让"模型能塞多少东西"有稳定边界，避免运维误调把防护放开。
- `backend/env.example` 目前**未收录** `UI_WIDGETS_ENABLED`（只有 `UI_ACTIONS_ENABLED`），新环境走默认值 `1`，行为不变；补录见第 8 节。

---

## 5. 前端交互

### 5.1 目录与分工（`frontend/src/views/agent/widgets/`）

```
widgets/
├── WidgetRenderer.vue      # 分发器：按 type 选组件，收 widget 对象，向上 emit pick
├── ScheduleGridWidget.vue  # 课表网格：CSS Grid
├── CoursePickerWidget.vue  # 选课候选：列表 + 点击
├── ChartWidget.vue         # 图表：内联 SVG + hover tooltip
├── KvCardWidget.vue        # 键值卡片：CSS Grid
├── useWidget.js            # 规范化、类型别名、去重合并
├── useScheduleGrid.js      # 课表布局（lane 分配、行号/列号）
├── useChart.js             # 图表几何（刻度、柱/折线/饼路径、配色）
└── useWidgetPick.js        # 选课点击 → 输入框指令文本
```

`.vue` 只放模板/样式与交互状态，布局计算全在同目录 composable 里。

### 5.2 数据规范化与去重（`useWidget.js`）

- `WIDGET_TYPES` 与后端四类一致；`TYPE_ALIASES` 兼容 `schedule` / `timetable` / `courses` / `kv` 等近似名；认不出的类型保留原名，交给 `WidgetRenderer` 走"暂不支持"分支。
- `normalizeWidget(raw)` 投影成 `{key, widget_id, type, title, caption, data, tool_call_id}`；标题与数据都没有时返回 `null`（安全忽略）；`title` 缺省补「信息卡片」；`key = widget_id || "sig-<签名>"`。
- `mergeWidgets(current, extra)` 先出现的顺序优先，按 `key` 去重——流式逐张收到的卡片与 `done.widgets` 重叠、历史翻页补回同一张，都不会重复渲染。
- `widgetSignature()` 用 `[type, title, data]` 的 `JSON.stringify`，与后端 `signature()` 口径一致（都忽略 `widget_id`）。

### 5.3 四类组件

| 组件 | 渲染方式 | 关键行为 |
| --- | --- | --- |
| `ScheduleGridWidget.vue` | CSS Grid，第 1 列节次、之后每天按 lane 分列，`grid-template-columns: 32px repeat(N, minmax(76px, 1fr)) …` | `useScheduleGrid.layoutScheduleGrid()` 把节次映射为行号（第 1 行是表头），同一天时间重叠的课按"放进第一个已空出来的子列"分配 lane，不会互相盖住；空数据显示空态 |
| `CoursePickerWidget.vue` | 列表 + 徽标 | 每门课显示课程号/名称/教师/学分/时段/余量；`enrolled` / `conflict` / `full` 分别显示「已选 / 时间冲突 / 已满」，仍可点击（预填后由用户自己决定发不发）；`remaining` 显示「余 N」或「无余量」；`hint` / `footer` / `total` 兜底 |
| `ChartWidget.vue` | 纯内联 SVG，`viewBox` + `preserveAspectRatio` 随气泡宽度等比缩放 | 柱/折线画布 360×200，饼图 200×200（半径 78、扇区间隙 2）；深色分类色板 8 色按系列顺序取（系列 ≤4、饼块 ≤6，实际不会重复取色）；饼图超过 6 块合并为「其他 N 项」；**饼图多系列或全零/负值时退回柱状图**，不出空白圆；hover 显示 tooltip（标签 + 各系列值 + 单位）；单系列且标签 ≤8 时直接标数值 |
| `KvCardWidget.vue` | CSS Grid 两列 | `label`/`value` 逐条渲染，`emphasis` 加粗；`badge` 右上角角标，`footer` 底部来源说明；`value` 一律 `String()` 后按纯文本插值 |

`useChart.js` 导出 `SERIES_COLORS`（8 色）、`MAX_PIE_SLICES`（6）、`toNumber` / `formatNumber` / `formatValue` / `niceScale`（1/2/5×10ⁿ 步长）与 `buildBarLayout` / `buildLineLayout` / `buildPieLayout`。

### 5.4 两处渲染（`chat/ChatPanel.vue`）

- **流式期间**：`streaming.widgets`，`ui_widget` 推一张追加一张，正文继续流式输出；
- **历史记录**：`m.widgets`，刷新后由历史接口原样恢复。

两处都是 `<WidgetRenderer v-for :key="card.key || card.widget_id" :widget="card" @pick="handleWidgetPick" />`。`hasWidgets()` 让"只有卡片、没有正文"的一轮也算有内容，不会被整轮隐藏。

`WidgetRenderer.vue` 是唯一的分发点：未知类型记一条 `console.debug('[widget] unknown type:', type)` 并显示「暂不支持展示这类卡片」；`normalized` 为空时整个卡片不渲染。

### 5.5 选课回填（不自动发送）

1. `CoursePickerWidget` 点击 → `emit('pick', {kind: 'course', courseId, name, teacher})`；
2. `WidgetRenderer` 原样透传 → `ChatPanel.handleWidgetPick(pick)` → `buildPickInstruction(pick)`（`useWidgetPick.js`）生成 `帮我选「{name}」（课程号 {courseId}）`（课程名超 24 字截断加 `…`，缺 `course_id` 或 `name` 返回空串）；
3. 文本写回输入框（`emit('update:modelValue', text)`），并 `emit('pick-widget', text, pick)`、聚焦输入框；
4. `AiAssistant.handleWidgetPick()` 收到 `pick-widget` 后退出草稿/文档模式并清空选中（`exitDraftMode()` / `clearSelection()` / `editTargetId = null`），避免这条指令被当成"替换某一轮"或"文档需求"。

**只预填、不发送**是刻意的：选课是写操作（后端还有人工审批），用户点错一门课就直接替他发出去，等于替他做决定。

### 5.6 流式状态（`chat/useChat.js` + `js/api.js`）

- `api.js: chatStream` 新增 `onUiWidget` 回调，对应 SSE `ui_widget`；
- `useChat` 本轮维护 `widgets`：`onUiWidget` → `mergeWidgets(widgets, [data])`；`onDone` → `mergeWidgets(widgets, data.widgets)` 兜底补齐；
- `done` / `error` / 流意外中断 / 用户停止四条路径都会把已收到的 `widgets` 带进界面记录，卡片不会因为一轮失败而消失；
- 历史记录初始化时 `widgets: mergeWidgets([], item.widgets)`。

---

## 6. 测试清单

测试分布：`backend/app/agent/ui/tests/` 三个文件共 **73** 个用例（`test_widget_models.py` 33、`test_widget_pipeline.py` 23、`test_ui_actions.py` 17）。其中前两个文件是本功能的 56 个用例；`test_ui_actions.py` 17 个属于此前的「界面动作」能力（同一个 `ui` 子包，一起跑）。

### 6.1 协议层（`test_widget_models.py`，33 个）

| 场景 | 用例 |
| --- | --- |
| 四类组件合法结构（课表 / 选课 / 柱线饼 / 键值） | `test_schedule_grid_valid`、`test_course_picker_valid`、`test_chart_valid_bar_line_pie`、`test_kv_card_valid` |
| 缺省 `label` 自动补「周N」 | `test_schedule_grid_defaults_label` |
| `caption` 可选且原样保留 | `test_caption_optional_and_preserved` |
| 未知类型拒绝 | `test_unknown_widget_type_rejected` |
| 危险字段（html/script/href…）拒绝并给原因 | `test_dangerous_keys_rejected` |
| 文本里含 HTML 标签拒绝 | `test_html_in_text_rejected` |
| 白名单外的未知字段拒绝 | `test_unknown_field_rejected` |
| 标题必填与各字段长度上限 | `test_title_required_and_lengths` |
| 类型错误（字符串当整数、布尔当数字）拒绝 | `test_type_errors_rejected`、`test_number_guards_reject_bool_and_inf` |
| 课表条数/星期重复/节次倒置/越界 | `test_schedule_grid_limits` |
| 图表 values 与 labels 数量不符、饼图多系列、未知图表类型、labels 过多 | `test_chart_limits` |
| 单卡 12000 字符上限 | `test_widget_size_limit` |
| 篡改 payload 重新校验失败 | `test_validate_widget_rejects_tampered_payload` |
| 本轮收集去重与 6 张上限 | `test_collect_dedupes_and_caps` |
| 签名忽略 `widget_id` | `test_signature_ignores_widget_id` |
| `render_widget` 已注册且 docstring 写明何时使用 | `test_render_widget_registered_with_description` |
| `render_widget` 返回摘要 + widget | `test_render_widget_returns_widget_and_summary` |
| 参数非法抛 `ToolError` 且不泄露 widget | `test_render_widget_rejects_invalid_and_leaks_no_widget` |
| 开关关闭时 `render_widget` 不产卡 | `test_render_widget_disabled_by_switch` |
| 课表构建器从 service `days` 出卡 | `test_timetable_widget_from_service_days` |
| 空课表不出卡 | `test_timetable_widget_empty_returns_none` |
| 选课构建器标签与 20 条截断 | `test_course_picker_tags_and_limit`、`test_course_picker_skips_items_without_id_or_name` |
| 录取多年份折线 / 单年份或分专业键值 | `test_admission_widget_line_for_multi_year`、`test_admission_widget_kv_for_single_year_or_major` |
| 天气文本解析与失败不出卡 | `test_weather_widget_parses_current_weather`、`test_weather_widget_forecast_and_failures` |
| 无卡片时 `attach` 原样返回 | `test_attach_keeps_result_without_widget` |
| 构建失败不抛异常 | `test_build_failure_does_not_raise` |

### 6.2 全链路（`test_widget_pipeline.py`，23 个）

| 场景 | 用例 |
| --- | --- |
| 录取工具保留文本并附折线图 | `test_admission_tool_keeps_text_and_adds_chart` |
| 开关关闭时录取工具不附卡 | `test_admission_tool_widget_disabled` |
| `schedule_query` 附课表网格 | `test_schedule_query_tool_adds_grid` |
| `schedule_list_courses` 附选课候选 | `test_schedule_list_courses_adds_picker` |
| 开关关闭时排课工具只有文本 | `test_schedule_tools_without_widget_keep_text` |
| 天气 handler 附卡且不改原文本 | `test_weather_handler_adds_card_without_changing_text` |
| 天气失败无卡片、卡片异常被吞 | `test_weather_handler_failure_has_no_card`、`test_weather_handler_widget_error_is_swallowed` |
| 工具循环推 `ui_widget`、卡片从模型上下文剥离、登记本轮队列 | `test_loop_emits_ui_widget_and_strips_from_model_context` |
| 未受控来源（类 MCP）的非法卡片静默丢弃 | `test_loop_drops_invalid_widget_from_mcp_like_tool` |
| 流式转发 `ui_widget`、`done.widgets` 剥掉 `tool_call_id`、同步落库 | `test_stream_forwards_ui_widget_and_done` |
| 非法卡片不推不落库 | `test_stream_drops_invalid_ui_widget` |
| 只登记未发出的卡片由流式层补推 | `test_stream_backfills_collected_widgets` |
| 非工具轮次无 `ui_widget`、`done.widgets=[]` | `test_stream_no_widget_events_outside_tool_mode` |
| 一轮结束后清空收集队列 | `test_stream_resets_collection_queue_after_turn` |
| `widgets_json` 落库并由历史接口回读 | `test_widgets_persisted_and_returned_in_session_messages` |
| 无卡片记录返回 `[]` | `test_records_without_widgets_return_empty_list` |
| `widgets_json` 脏数据返回 `[]` | `test_widgets_json_broken_content_returns_empty` |
| 老库自动补 `widgets_json` 且数据不丢 | `test_ensure_record_columns_adds_widgets_json` |
| 补列幂等 | `test_ensure_record_columns_idempotent` |
| 工具轮挂载 `render_widget` / 开关关闭不挂 / 提示词只随工具出现 | `test_render_widget_mounted_in_tool_turn`、`test_render_widget_not_mounted_when_disabled`、`test_widget_prompt_injected_only_with_render_widget` |

### 6.3 界面动作（`test_ui_actions.py`，17 个）

同目录下的既有能力用例（清单按角色过滤、界面状态解析、`open_ui` 参数校验、提示词只列本角色目的地、流式推 `ui_action`、界面状态不落库、工具挂载口径），本次未改动，随本目录一起回归。

### 6.4 回归范围

单独跑：`app/agent/ui/tests`。全量跨模块验收在本文档完成后独立执行（覆盖 `schedule` / `admission` / `chat` / `documents` / `mcp` / `ui` 等受波及目录）。

---

## 7. 文档与契约变更

- `docs/api/接口契约.md`：
  - §5.1 事件表新增 `ui_widget` 行；`done` 事件的数据结构补 `widgets`；字段说明补 `widgets` 的口径与 `tool_call_id` 只在事件里出现；
  - §5.1 验收场景补三条：业务工具自动附卡、模型主动 `render_widget`、开关关闭不出卡；
  - §5.3 历史消息响应补 `widgets` 数组，验收场景补"旧记录返回 `[]`""刷新后组件按 `type` 重新渲染"；
  - 新增 §5.35「Generative UI 卡片结构」（四类 widget 的字段表与约束），注明它不新增 HTTP 接口、因而不进第 7 节总表；
  - 第 7 节接口清单总表**不变**（本期没有新增 HTTP 路径，只有既有 5.1 / 5.3 的字段扩展）。
- 本文档与对应代码放在同一次提交。

---

## 8. 风险与限制

- **卡片不会自动重试**：模型给了不合规的 `data`（例如 `chart.labels` 与 `series.values` 数量不一致），卡片会被丢弃，模型只会从 `ToolError` 里看到原因并自行决定是否重试；如果它不重试，这一轮就没有卡片——这被当作可接受损耗，卡片不是回答的必要条件。
- **卡片数据不做二次校验（业务层）**：后端只校验结构（字段类型、条数、长度），不校验内容真实性。排课/录取/天气卡片的数据来自各自 service 的返回值，本身可靠；但模型主动调 `render_widget` 时，数据是它自己填的，结构化不等于真实——抗幻觉仍依赖"只渲染已有真实数据"的提示词约束与回答后验核查，卡片本身不是事实性保证。
- **每轮 6 张上限是硬丢弃**：不排队、不替换。一次回答里渲染 7 张不同内容的卡片时，第 7 张静默消失（工具结果文本还在）。
- **去重按 `type + title + data`**：同一轮里如果模型先后渲染"同一张课表但 footer 不同"的两张卡片，会被视为不同内容各推一次；反过来，`widget_id` 不同但内容完全相同的两张只留第一张。
- **历史卡片不做结构复验**：历史消息直接返回 `widgets_json`，旧版本（或将来字段变更）写下的卡片结构可能与前端的期望不一致；前端 `normalizeWidget` 会安全忽略坏数据，但不会"修复"它。
- **`widgets_json` 会随历史消息一次性返回**：长会话里每轮卡片都会回传，响应体比纯文本时代略大；当前没有"只返回最近 N 条"的截断。
- **图表能力有限**：只有柱/折线/饼，坐标轴与刻度自动计算（`niceScale`），没有双 Y 轴、堆叠、对数轴、缩放；饼图超过 6 类合并为「其他」，类别多时信息有损。
- **颜色按系列顺序取**：8 色色板按 `index % 8` 分配给系列（柱/折线系列 ≤4、饼块 ≤6），当前上限下不会出现同图重复色；若将来放宽系列数到 8 以上，会开始循环取色，需要同步扩色板。
- **前端没有独立测试**：`widgets/` 只有 Vue 组件与纯函数，仓库当前的前端验证方式是 `vite build`（构建期错误、模板/导入问题），交互逻辑没有单元测试或 E2E。
- **`backend/env.example` 未收录 `UI_WIDGETS_ENABLED`**：新环境走默认值 `1`（开启），行为与本文档一致；需要关闭时手动写到 `backend/.env`。
- **MCP 卡片依赖文本格式**：天气卡片靠正则解析 MCP 返回的那句中文（`气温 …°C` / `湿度 …%` 等）。MCP server 改了文案，最坏结果是"没有卡片"，工具本身与文本回答不受影响。
- **卡片不参与上下文**：卡片数据不回灌给模型（`pop` 掉了），模型下一轮不"记得"上一轮卡片里的完整数据。多轮追问需要重新调工具；这是省 token 的取舍，也避免模型把卡片当事实来源复述。

---

## 9. 实施顺序

1. 协议层：`ui/models.py` 的四类 validator、`build_widget` / `validate_widget` / `signature` / `new_widget_id`；
2. 能力层：`ui/service.py` 的四个业务构建器、`begin_turn` / `collect` / `turn_widgets` / `reset_turn_widgets`、`attach`；
3. 工具层：`ui/widget_tools.py` 的 `render_widget` 与 docstring；
4. 提示词：`ui/prompt.py` 的 `WIDGET_RULES` / `with_widget_tools`；
5. 业务接入：`schedule/tools.py` 四个查询工具、`admission/tools.py`、`mcp/client.py` 的天气 handler；
6. 工具循环：`documents/loop.py` 的 `begin_turn`、`pop("widget")`、校验、去重、推 `ui_widget`；
7. 流式层：`chat/routes/streaming.py` 的二次校验、收集、兜底补推、`done.widgets`、`finally` 清队列；`chat/routes/chat_stream.py` 的挂载口径；
8. 数据层：`chat/models.py` 加 `widgets_json`、`chat/store.py` 的 `set_output` / `ensure_record_columns` / `recent_records`、`chat/service.py` 透传；
9. 历史接口：`chat/routes/session_messages.py` 的 `widgets` 字段与 docstring；
10. 前端：`useWidget.js` → `useScheduleGrid.js` / `useChart.js` / `useWidgetPick.js` → 四个组件 → `WidgetRenderer.vue` → `ChatPanel.vue` 两处渲染 → `useChat.js` 合并与四条落界面路径 → `js/api.js` 的 `onUiWidget` → `AiAssistant.vue` 的 `pick-widget` 处理；
11. 配置与测试：`config.ui_widgets_enabled()`、`ui/tests/` 三个文件；
12. 契约与文档：`docs/api/接口契约.md` §5.1 / §5.3 / §5.35 与本文档。

**当前状态**：

- 已完成：上述 1–12 全部实现（后端 `ui` 子包、工具循环与流式层接入、`widgets_json` 落库与老库补列、前端 `widgets/` 九个文件与 `useChat` / `api.js` / `ChatPanel` / `AiAssistant` 接入）。
- 测试：`cd D:/project/lazylan-s-agent/backend && D:/project/lazylan-s-agent/backend/.venv/Scripts/python.exe -m pytest app/agent/ui/tests -q --tb=line` → **73 passed in 15.69s**（`test_widget_models.py` 33、`test_widget_pipeline.py` 23、`test_ui_actions.py` 17）。
- 已通过 Batch 3A（后端协议 / 能力 / 工具 / 链路）与 Batch 3B（前端组件与流式接入）；前端 `npm run build` 复跑通过（`✓ built in 1.56s`，exit 0）。
- 全量跨模块验收（`schedule` / `admission` / `chat` / `documents` / `mcp` / `ui` 等目录一起跑）将在本文档完成后独立执行，结果补记于提交说明。
- 未做（后续）：卡片内直接执行写操作、更多图表形态、卡片导出/收藏、历史卡片的截断、前端组件单测。
