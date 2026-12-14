# 办公 Agent（Campus Office Agent）

**办公 Agent 与用户鉴权/个人空间全栈模块**：校园问答、文档处理与课程表等服务，可独立运行、测试和构建，也是后续竞赛/项目迭代的基础底座。

> 部署到具体学校时，用 `APP_SCHOOL_NAME` / `APP_CAMPUS_NAME` 配置校名与校区名（默认「示例大学 / 主校区」），提示词、联网过滤、录取分数与文档扉页会一起生效；校徽换成 `backend/app/agent/documents/assets/school_logo.png` 即可。

## 核心能力

- **流式对话与上下文工程**：SSE 流式输出、原地替换重编辑/重发、消息队列、轮数导航、输入预算估算与剪枝、四段式滚动热摘要检查点、SQLite FTS5 跨会话历史检索。
- **混合检索知识库（RAG）**：LanceDB 向量检索（`bge-small-zh-v1.5`）+ `jieba` 全文检索（FTS）+ RRF 块级融合 + `bge-reranker-base` 重排 + LLM 改写兜底；支持入库清洗、父子块切分、时间版本与年级优先级、角色/学院权限隔离、三端一致性巡检（`doctor`）与检索评测（`eval`）。
- **工具系统与文档沙箱**：Pydantic 自动 Schema 推导（对齐 MCP `tools/list`）、工作副本重定向沙箱；支持 Word/Excel/PPT 上传修改与生成、学校模板与扉页、`ppt-master` 本地 SVG → PPTX 渲染、转 PDF。
- **多模态与业务工具**：本地 FunASR Paraformer 语音转写、多图视觉理解、跨会话用户级长期记忆、排课与对话式选课、游客录取分数查询、DeepSeek 联网搜索、独立进程 MCP 天气工具。
- **Agent × UI 双向协同**：悬浮窗全局挂载，支持 `open_ui` 跨路由导航定位、目标高亮、浮窗遮挡避让与失败回传自我纠正。
- **多角色鉴权与个人空间**：access + HttpOnly refresh 双 Token 鉴权，学生 / 教师 / 管理员 / 游客权限隔离，个人空间管理文件、课表、记忆、用户与知识库。

## 目录结构

```
lazylan-s-agent/
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI 入口，挂载 auth 与 agent 全部模块
│   │   ├── database.py      # SQLAlchemy + SQLite（campus.db）与 FTS5 初始化
│   │   ├── agent/           # 12 个 Agent 功能子包及各自 tests/
│   │   └── auth/            # 登录鉴权、学院、个人档案与用户管理
│   └── mcp_servers/         # 独立进程 MCP server（weather_server.py）
├── frontend/
│   └── src/
│       ├── App.vue          # 顶栏框架与全局常驻 AiAssistant
│       └── views/
│           ├── agent/       # AI 助手浮窗（chat / sessions / files / ui / window）
│           ├── profile/     # 个人空间、长期记忆、管理员用户与知识库面板
│           └── login/       # 登录、游客注册、忘记密码
├── .claude/skills/ppt-master/ # PPT 生成与保版式编辑技能包
├── docs/                    # 设计总览、各功能开发文档、接口契约
└── scripts/                 # 启动脚本与长期摘要演示脚本
```

## 本地运行

### 1. 后端

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate            # macOS / Linux 用 source .venv/bin/activate
pip install -r requirements.txt
cp env.example .env               # 按需填写 LLM_* 等配置
python -m uvicorn app.main:app --port 8000
```

### 2. 本地嵌入与重排模型（可选，不进仓库）

未下载模型时检索自动回退关键词，不影响启动和对话：

```bash
cd backend
python -m app.agent.knowledge.cli download
python -m app.agent.knowledge.cli download --model rerank
python -m app.agent.knowledge.cli rebuild
python -m app.agent.knowledge.cli eval --k 5
```

### 3. PPT 技能依赖（可选）

```bash
pip install -r .claude/skills/ppt-master/requirements.txt
```

### 4. 前端

```bash
cd frontend
npm install
npm run dev                       # 开发端口 5173，接口代理到后端 8000
npm run build                     # 构建 dist/ 由后端同源托管
```

### 5. 运行后端测试

```bash
cd backend
python -m pytest -q
```
