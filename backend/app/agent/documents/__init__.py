# 文档修改模块：上传、下载、按自然语言指令修改。
# 导入即注册工具与数据模型，路由挂载见 router.py。

from app.agent.documents import models, tools  # noqa: F401  注册表与建表依赖这两个导入

__all__ = ["models", "tools"]
