# token 校准：用厂商返回的真实 prompt_tokens 反推本地估算的偏差系数。
#
# 本地估算（context_budget.estimate_*）与模型分词器无关，中文按 1 字 ≈ 1 token
# 粗略计，不同模型偏差方向都可能不同。这里按模型名记录「真实 / 估算」比值，
# 之后上下文用量与压缩判定都乘上该系数，换模型时系数自动分开，前几轮自动收敛。
#
# 系数来源有两处：
# 1. 进程内记录：每轮拿到真实用量后 record() 平滑更新；
# 2. 落库 trace：重启后首次用到某个模型时，从最近的真实用量回算，免持久化文件。

import logging

from app.agent import config

logger = logging.getLogger(__name__)

DEFAULT_FACTOR = 1.0
MIN_FACTOR = 0.5
MAX_FACTOR = 3.0
# 平滑系数：新样本占 30%，避免单轮异常（工具输出被截断等）把系数带偏
SMOOTH = 0.3
# 回算时最多看最近多少条 trace
SEED_LIMIT = 200
# 样本太少时不采信（低于这个 base 估算的轮次跳过）
MIN_SAMPLE_TOKENS = 80

# 缓存：model -> (factor, samples)；只作加速，缺失时按 trace 回算
_cache: dict[str, tuple[float, int]] = {}


def current_model() -> str:
    """当前配置的模型名，用作校准键。"""
    try:
        return config.get_llm_settings()["model"] or ""
    except Exception:  # 配置读取失败时退回空名，不阻断对话
        return ""


def _clamp(value: float) -> float:
    return max(MIN_FACTOR, min(MAX_FACTOR, value))


def _derive(model: str) -> tuple[float, int]:
    """从落库 trace 回算某个模型的系数：按估算量加权的真实 / 估算比。"""
    if not model:
        return DEFAULT_FACTOR, 0
    try:
        from app.agent.chat import store

        rows = store.trace_rows(limit=SEED_LIMIT)
    except Exception:  # 数据库还没建好等异常：不校准
        logger.debug("token calibration seed skipped", exc_info=True)
        return DEFAULT_FACTOR, 0

    base_total = real_total = 0
    samples = 0
    for row in rows:
        trace = row.get("trace") or {}
        if trace.get("usage_source") != "api" or trace.get("model") != model:
            continue
        base = int(trace.get("prompt_estimate_tokens") or 0)
        real = int(trace.get("prompt_tokens") or 0)
        if base < MIN_SAMPLE_TOKENS or real <= 0:
            continue
        base_total += base
        real_total += real
        samples += 1
    if not samples:
        return DEFAULT_FACTOR, 0
    return _clamp(real_total / base_total), samples


def factor(model: str | None = None) -> float:
    """某模型的校准系数；没有样本时为 1.0（即原始估算）。"""
    model = model or current_model()
    cached = _cache.get(model)
    if cached is not None:
        return cached[0]
    derived = _derive(model)
    if derived[1]:
        _cache[model] = derived
    return derived[0]


def samples(model: str | None = None) -> int:
    """某模型已采信的校准样本数。"""
    model = model or current_model()
    cached = _cache.get(model)
    if cached is not None:
        return cached[1]
    derived = _derive(model)
    if derived[1]:
        _cache[model] = derived
    return derived[1]


def record(model: str, base_tokens: int, real_tokens: int) -> float | None:
    """登记一轮真实用量，平滑更新该模型的系数；样本不合理时返回 None。"""
    model = model or current_model()
    if not model or base_tokens < MIN_SAMPLE_TOKENS or real_tokens <= 0:
        return None
    ratio = _clamp(real_tokens / base_tokens)
    cached = _cache.get(model)
    if cached is None:
        cached = _derive(model)
    old, count = cached
    if count:
        ratio = old + (ratio - old) * SMOOTH
    ratio = _clamp(ratio)
    _cache[model] = (ratio, count + 1)
    return ratio


def calibrate(tokens: int, model: str | None = None) -> int:
    """把原始估算换算成校准后的 token 数。"""
    if tokens <= 0:
        return 0
    return max(1, int(round(tokens * factor(model))))


def reset_for_tests() -> None:
    _cache.clear()
