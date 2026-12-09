# 活跃对话轮次登记：停止接口置标志，流式生成器在检查点自己退出。
# 只存在进程内存，后端重启即清空；多实例部署需要换共享存储。

import asyncio
from dataclasses import dataclass, field


@dataclass
class _Turn:
    user_id: str
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)


_active: dict[str, _Turn] = {}


def register(turn_id: int | str, user_id: str) -> None:
    """一轮开始生成时登记，供停止接口查找。"""
    _active[str(turn_id)] = _Turn(user_id=user_id)


def cancel(turn_id: int | str, user_id: str) -> bool:
    """给指定轮次置取消标志；不是自己的轮次返回 False。"""
    entry = _active.get(str(turn_id))
    if entry is None or entry.user_id != user_id:
        return False
    entry.cancelled.set()
    return True


def is_cancelled(turn_id: int | str) -> bool:
    """生成器在检查点调用；轮次已注销时视为未取消。"""
    entry = _active.get(str(turn_id))
    return bool(entry and entry.cancelled.is_set())


def unregister(turn_id: int | str) -> None:
    """轮次结束时清理，避免内存表越积越大。"""
    _active.pop(str(turn_id), None)
