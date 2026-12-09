# 前端（Vue 3 + Vite · 办公 Agent & 个人空间）

本目录提供认证页、个人空间管理台与全局常驻悬浮窗 AI 助手。

## 目录说明

```
frontend/
├── index.html
├── vite.config.js        # /api 代理到后端（默认 8000，支持 VITE_API_TARGET）
├── package.json
└── src/
    ├── main.js
    ├── App.vue           # 顶栏框架 + 全局挂载 AiAssistant
    ├── api/index.js      # 认证与公共请求封装（含 refresh Cookie 自动续期）
    ├── router/index.js   # /login /register /forgot /profile
    └── views/
        ├── agent/        # AI 助手（chat / sessions / files / ui / window）
        ├── profile/      # 个人空间、长期记忆、管理员用户与知识库管理
        └── login/        # 登录、游客注册、忘记密码
```

## 运行与构建

```bash
cd frontend
npm install
npm run dev
npm run build
```
