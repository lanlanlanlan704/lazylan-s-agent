# 知识库检索指标（契约 5.30）：管理员查看延迟、空结果和错误统计。

from fastapi import Depends

from app.agent.knowledge import metrics
from app.agent.knowledge.routes.common import current_admin, ok


async def search_metrics(admin: dict = Depends(current_admin)):
    """返回进程内最近 1000 次检索的汇总指标。"""
    return ok(metrics.snapshot())
