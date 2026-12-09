# 知识库重建后台任务：进度、状态与结果放在进程内，适合单实例部署。

import threading
import time
import uuid

from app.agent.knowledge import audit_store, seed


_tasks: dict[str, dict] = {}
_lock = threading.Lock()


def _update(task_id: str, **fields) -> None:
    with _lock:
        task = _tasks.get(task_id)
        if task is not None:
            task.update(fields)


def _run(task_id: str, user_id: str) -> None:
    def progress(processed: int, total: int, failed: int, current: str) -> None:
        _update(
            task_id,
            processed=processed,
            total=total,
            failed=failed,
            current=current,
        )

    try:
        result = seed.rebuild(progress=progress)
        _update(task_id, status="done", result=result, finished_at=time.time(), current="")
        audit_store.record(
            "rebuild",
            user_id=user_id,
            detail=f"重建完成：{result.get('chunks', 0)} 块",
        )
    except Exception as exc:
        _update(task_id, status="failed", error=str(exc), finished_at=time.time(), current="")
        audit_store.record("rebuild", user_id=user_id, detail=f"重建失败：{exc}")


def start_rebuild(user_id: str = "") -> dict:
    """启动一次后台重建；已有任务在跑时直接返回该任务。"""
    with _lock:
        for task in _tasks.values():
            if task["status"] == "running":
                return dict(task)
        task_id = uuid.uuid4().hex[:8]
        task = {
            "task_id": task_id,
            "status": "running",
            "processed": 0,
            "total": 0,
            "failed": 0,
            "current": "",
            "error": "",
            "result": None,
            "started_at": time.time(),
            "finished_at": None,
        }
        _tasks[task_id] = task
    threading.Thread(target=_run, args=(task_id, user_id), daemon=True).start()
    return dict(task)


def status(task_id: str) -> dict | None:
    with _lock:
        task = _tasks.get(task_id)
        return dict(task) if task else None
