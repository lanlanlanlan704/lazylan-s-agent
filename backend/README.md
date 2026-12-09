# 后端（FastAPI · 办公 Agent & 鉴权）

本目录提供独立运行的办公 Agent 与多角色鉴权服务。

## 目录说明

```
backend/
├── app/
│   ├── main.py          # FastAPI 入口，挂载 auth 与 agent 全部路由
│   ├── config.py        # 公共基础常量
│   ├── database.py      # SQLAlchemy + SQLite 连接与初始化
│   ├── auth/            # 双 Token 登录、游客注册/找回密码、学院与用户管理
│   └── agent/           # 办公 Agent（chat/knowledge/documents/memory/schedule/admission/search/vision/voice/mcp/ui/llm）
└── mcp_servers/         # 独立进程 MCP server（weather_server.py）
```

## 运行与测试

```bash
cd backend
pip install -r requirements.txt
cp env.example .env
python -m uvicorn app.main:app --reload --port 8000
python -m pytest -q
```
