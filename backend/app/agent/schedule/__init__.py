# 排课模块：课程、课表、冲突检查、自动排课、导出 Excel。
# 导入即注册数据模型与工具。

from app.agent.schedule import models, tools  # noqa: F401

__all__ = ["models", "tools"]
