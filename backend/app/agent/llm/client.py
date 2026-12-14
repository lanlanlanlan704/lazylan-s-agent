# 模型客户端：调用 OpenAI 兼容的 /chat/completions 接口。
# 只要厂商兼容该协议（通义、DeepSeek、智谱、Ollama 等），改环境变量即可切换。

from contextvars import ContextVar
from contextlib import contextmanager
import json
from typing import Iterator

import httpx

from app.agent import config
from app.agent.config import get_llm_settings

_turn_temperature: ContextVar[float | None] = ContextVar("llm_turn_temperature", default=None)
# 本轮流式调用的真实用量采集槽：setup 时放一个 list，读完流后取走。
# 用 ContextVar 是为了不改 stream_chat_completion 的签名（调用方与测试都按单参数调用）。
_usage_sink: ContextVar[list | None] = ContextVar("llm_usage_sink", default=None)


@contextmanager
def begin_usage_capture() -> Iterator[list]:
    """开启本轮真实用量采集；退出时还原，避免串到后续请求。"""
    sink: list = []
    token = _usage_sink.set(sink)
    try:
        yield sink
    finally:
        _usage_sink.reset(token)


def record_usage(usage: dict | None) -> None:
    """把一条真实用量交给当前采集槽（没有开启采集时静默丢弃）。"""
    if not isinstance(usage, dict):
        return
    sink = _usage_sink.get()
    if sink is not None:
        sink.append(usage)


def set_turn_temperature(value: float | None) -> None:
    """设置本轮流式调用的采样温度覆盖；传 None 恢复默认配置。"""
    _turn_temperature.set(value)


def _effective_temperature(temperature: float | None = None) -> float:
    if temperature is not None:
        return temperature
    ctx = _turn_temperature.get()
    return config.llm_temperature() if ctx is None else ctx

_OPEN_TAG = "<think>"
_CLOSE_TAG = "</think>"


class ThinkTagSplitter:
    """把混在正文里的 <think>...</think> 标签实时拆成 thinking 与 text 增量。

    支持标签跨 SSE 分片被截断的情况（例如 '<thi' + 'nk>'）：
    只保留可能匹配标签前缀的极短尾巴在缓冲区里，普通正文零延迟透传。
    """

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False
        self._trim_leading_newline = False

    def feed(self, chunk: str) -> Iterator[tuple[str, str]]:
        if not chunk:
            return
        self._buf += chunk
        while self._buf:
            if self._in_think:
                idx = self._buf.lower().find(_CLOSE_TAG)
                if idx >= 0:
                    thought = self._buf[:idx]
                    if thought:
                        yield ("thinking", thought)
                    self._buf = self._buf[idx + len(_CLOSE_TAG) :]
                    self._in_think = False
                    self._trim_leading_newline = True
                    continue
                hold = _partial_suffix_len(self._buf, _CLOSE_TAG)
                safe = self._buf[: len(self._buf) - hold] if hold else self._buf
                self._buf = self._buf[len(safe) :]
                if safe:
                    yield ("thinking", safe)
                break

            idx = self._buf.lower().find(_OPEN_TAG)
            if idx >= 0:
                text = self._emit_text(self._buf[:idx])
                if text:
                    yield ("text", text)
                self._buf = self._buf[idx + len(_OPEN_TAG) :]
                self._in_think = True
                continue

            hold = _partial_suffix_len(self._buf, _OPEN_TAG)
            safe = self._buf[: len(self._buf) - hold] if hold else self._buf
            self._buf = self._buf[len(safe) :]
            text = self._emit_text(safe)
            if text:
                yield ("text", text)
            break

    def flush(self) -> Iterator[tuple[str, str]]:
        if not self._buf:
            return
        rest = self._buf
        self._buf = ""
        if self._in_think:
            yield ("thinking", rest)
        else:
            text = self._emit_text(rest)
            if text:
                yield ("text", text)

    def _emit_text(self, text: str) -> str:
        if self._trim_leading_newline and text:
            text = text.lstrip("\r\n")
            if text:
                self._trim_leading_newline = False
        return text


def _partial_suffix_len(text: str, tag: str) -> int:
    """判断 text 末尾最多有多少个字符是 tag 的真前缀，防止跨分片把标签拆碎输出。"""
    lowered = text.lower()
    max_len = min(len(lowered), len(tag) - 1)
    for size in range(max_len, 0, -1):
        if lowered.endswith(tag[:size]):
            return size
    return 0


def split_think_text(raw: str) -> tuple[str, str]:
    """一次性拆分完整文本里的 <think>...</think>，返回 (正文, 思考)。"""
    splitter = ThinkTagSplitter()
    text_parts: list[str] = []
    thinking_parts: list[str] = []
    for kind, piece in splitter.feed(raw or ""):
        (thinking_parts if kind == "thinking" else text_parts).append(piece)
    for kind, piece in splitter.flush():
        (thinking_parts if kind == "thinking" else text_parts).append(piece)
    return "".join(text_parts), "".join(thinking_parts)


def extract_reasoning_delta(delta: dict) -> str:
    """提取模型流式增量里的推理字段（兼容 DeepSeek / Qwen / OpenAI 兼容字段名）。"""
    if not isinstance(delta, dict):
        return ""
    value = delta.get("reasoning_content") or delta.get("reasoning")
    return value if isinstance(value, str) else ""


def is_llm_configured() -> bool:
    """是否配置了可用模型。未配置时由知识库兜底，方便本地先跑通链路。"""
    settings = get_llm_settings()
    return bool(settings["base_url"] and settings["api_key"])


def normalize_usage(raw) -> dict | None:
    """把厂商返回的 usage 对象归一化成 prompt/completion/total 三个整数。

    不同厂商字段名一致但类型偶尔是字符串或缺失；解析不出来就返回 None，
    由上层退回本地估算，不伪造"真实用量"。
    """
    if not isinstance(raw, dict):
        return None

    def _int(key: str) -> int:
        try:
            return max(0, int(raw.get(key) or 0))
        except (TypeError, ValueError):
            return 0

    prompt = _int("prompt_tokens")
    completion = _int("completion_tokens")
    total = _int("total_tokens")
    if not total:
        total = prompt + completion
    if not (prompt or completion or total):
        return None
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
    }


async def iter_sse_events(lines, include_usage: bool = True):
    """从 OpenAI 兼容的 SSE 行中拆出 thinking、text 与 usage 事件。

    include_usage 为真时读取尾包里的 usage；开启 include_usage 后，
    部分厂商会单独发一条 choices 为空、只带 usage 的包，必须先读 usage 再跳过。
    """
    splitter = ThinkTagSplitter()
    async for line in lines:
        line = line.strip()
        if not line or not line.startswith("data:"):
            continue

        data = line[5:].strip()
        if data == "[DONE]":
            break

        try:
            chunk = json.loads(data)
        except json.JSONDecodeError:
            continue
        if not isinstance(chunk, dict):
            continue

        if include_usage:
            usage = normalize_usage(chunk.get("usage"))
            if usage is not None:
                yield {"type": "usage", "usage": usage}

        choices = chunk.get("choices") or []
        if not choices:
            continue
        delta = choices[0].get("delta") or {}

        reasoning = extract_reasoning_delta(delta)
        if reasoning:
            yield {"type": "thinking", "text": reasoning}

        text = delta.get("content")
        if text:
            for kind, piece in splitter.feed(text):
                yield {"type": kind, "text": piece}

    for kind, piece in splitter.flush():
        yield {"type": kind, "text": piece}


async def parse_sse_deltas(lines):
    """从 OpenAI 兼容的 SSE 行中提取正文文本增量（跳过思考内容）。"""
    async for event in iter_sse_events(lines):
        if event["type"] == "text":
            yield event["text"]


def _stream_payload(messages: list[dict], temperature: float | None, include_usage: bool) -> dict:
    settings = get_llm_settings()
    payload = {
        "model": settings["model"],
        "messages": messages,
        "temperature": _effective_temperature(temperature),
        "stream": True,
    }
    if include_usage:
        payload["stream_options"] = {"include_usage": True}
    return payload


def _stream_headers() -> dict:
    settings = get_llm_settings()
    return {
        "Authorization": f"Bearer {settings['api_key']}",
        "Content-Type": "application/json",
    }


def _stream_url() -> str:
    return get_llm_settings()["base_url"].rstrip("/") + "/chat/completions"


async def stream_chat_events(messages: list[dict], temperature: float | None = None, include_usage: bool | None = None):
    """流式调用模型，逐段产出 {"type": "thinking" | "text" | "usage", ...}。

    include_usage 默认取配置开关（LLM_STREAM_INCLUDE_USAGE）；开启时尾包带真实用量，
    以 {"type": "usage", "usage": {...}} 产出，调用方据此落库。
    """
    if include_usage is None:
        include_usage = config.llm_stream_include_usage()
    settings = get_llm_settings()
    async with httpx.AsyncClient(timeout=settings["timeout"]) as client:
        async with client.stream(
            "POST",
            _stream_url(),
            headers=_stream_headers(),
            json=_stream_payload(messages, temperature, include_usage),
        ) as resp:
            resp.raise_for_status()
            async for event in iter_sse_events(resp.aiter_lines(), include_usage=include_usage):
                yield event


async def parse_sse_usage(lines, include_usage: bool = True):
    """只取流式响应里的真实用量；没有 usage 时返回 None。"""
    usage = None
    async for event in iter_sse_events(lines, include_usage=include_usage):
        if event["type"] == "usage":
            usage = event["usage"]
    return usage


async def stream_chat_completion(messages: list[dict], temperature: float | None = None):
    """流式调用模型，逐段产出文本增量。

    厂商在尾包回传真实用量时，若本轮开启了用量采集（begin_usage_capture），
    会把归一化后的用量追加进采集列表；不开采集时行为与旧版完全一致。
    """
    settings = get_llm_settings()
    include_usage = config.llm_stream_include_usage()
    async with httpx.AsyncClient(timeout=settings["timeout"]) as client:
        async with client.stream(
            "POST",
            _stream_url(),
            headers=_stream_headers(),
            json=_stream_payload(messages, temperature, include_usage),
        ) as resp:
            resp.raise_for_status()
            async for event in iter_sse_events(resp.aiter_lines(), include_usage=include_usage):
                if event["type"] == "text":
                    yield event["text"]
                elif event["type"] == "usage":
                    record_usage(event["usage"])
