# 知识库检索指标：进程内统计延迟、空结果和错误，供管理接口查看。

import threading
from collections import deque


_MAX_SAMPLES = 1000
_lock = threading.Lock()
_durations: deque[float] = deque(maxlen=_MAX_SAMPLES)
_total = 0
_empty = 0
_errors = 0


def record_search(elapsed_ms: float, hits: int, error: bool = False) -> None:
    global _total, _empty, _errors
    with _lock:
        _total += 1
        _durations.append(float(elapsed_ms))
        if hits == 0:
            _empty += 1
        if error:
            _errors += 1


def _percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * ratio))))
    return ordered[index]


def snapshot() -> dict:
    with _lock:
        values = list(_durations)
        total = _total
        empty = _empty
        errors = _errors
    return {
        "queries": total,
        "samples": len(values),
        "avg_ms": round(sum(values) / len(values), 1) if values else 0.0,
        "p50_ms": round(_percentile(values, 0.50), 1),
        "p95_ms": round(_percentile(values, 0.95), 1),
        "empty": empty,
        "empty_rate": round(empty / total, 3) if total else 0.0,
        "hits": total - empty,
        "hit_rate": round((total - empty) / total, 3) if total else 0.0,
        "errors": errors,
    }
