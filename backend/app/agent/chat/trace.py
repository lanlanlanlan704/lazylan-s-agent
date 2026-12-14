# 一轮对话的全链路 trace：首字耗时、总耗时、模型轮数、检索耗时、工具步耗时与真实 token 用量。
# 纯能力层，不依赖 FastAPI；路由只做参数解析与管理员鉴权。

import time

from app.agent.chat import store, token_calibration

# 链路里各段耗时的取整位数：毫秒保留 1 位小数即可，避免落库串太长
_MS_DIGITS = 1


def _ms(seconds: float) -> float:
    return round(max(0.0, seconds) * 1000, _MS_DIGITS)


class TurnTracer:
    """记录一轮对话的耗时与用量，最后产出可 JSON 序列化的 trace 字典。

    用法：构造后先 start()；收到第一段正文时 mark_first_token()；
    每轮模型调用返回用量时 add_usage()；工具执行前后各打一次时间点；
    结束时 finish() 得到落库 / 返回前端的 trace。
    """

    def __init__(self, session_id: str = "", record_id: int | None = None):
        self.session_id = session_id
        self.record_id = record_id
        self._started = 0.0
        self._first_token: float | None = None
        self._ended: float | None = None
        self._llm_rounds = 0
        self._retrieval_ms = 0.0
        self._tool_spans: list[dict] = []
        self._open_spans: dict[str, float] = {}
        self._prompt_tokens = 0
        self._completion_tokens = 0
        self._total_tokens = 0
        self._usage_source = "estimated"
        self._estimated_prompt = 0
        self._estimated_completion = 0
        # 第一轮模型调用实际收到的 prompt 大小（真实值）与对应的原始估算，
        # 两者相比就是本次请求的校准比；上下文用量面板用它做真实锚点
        self._first_prompt_tokens = 0
        self._prompt_estimate = 0
        # 请求里本地估算抓不到的部分：工具定义 + 运行时追加的工具提示
        self._tools_estimate = 0
        self._hints_estimate = 0
        self._calibration_fed = False
        # 间接提示词注入告警：按来源聚合，没有命中时整体为空
        self._injection_alerts: list[dict] = []

    def start(self) -> "TurnTracer":
        """开始计时（幂等：重复调用不重置）。"""
        if not self._started:
            self._started = time.perf_counter()
        return self

    def mark_first_token(self) -> None:
        """记录第一段正文到达的时刻，用于计算 ttft_ms。"""
        if self._first_token is None and self._started:
            self._first_token = time.perf_counter()

    def set_retrieval_ms(self, value: float) -> None:
        """记录本轮准备阶段的检索耗时（知识库 + 联网搜索）。"""
        self._retrieval_ms = round(max(0.0, float(value or 0)), _MS_DIGITS)

    def tool_started(self, call_id: str, name: str) -> None:
        """工具调用开始：记住起点，等 tool_result 时结算。"""
        key = call_id or name or "tool"
        self._open_spans[key] = time.perf_counter()

    def tool_finished(self, call_id: str, name: str, ok: bool) -> None:
        """工具调用结束：按 call_id 配对起点，生成一条 span。"""
        key = call_id or name or "tool"
        started = self._open_spans.pop(key, None)
        duration = _ms(time.perf_counter() - started) if started else 0.0
        self._tool_spans.append({"name": name or "", "ok": bool(ok), "ms": duration})

    def add_usage(self, usage: dict | None, source: str | None = None, rounds: int = 1) -> None:
        """累加模型调用的真实用量与轮数；usage 为空时只增加轮数。"""
        self._llm_rounds += max(0, int(rounds or 0))
        if not isinstance(usage, dict):
            return
        try:
            prompt = int(usage.get("prompt_tokens") or 0)
            completion = int(usage.get("completion_tokens") or 0)
            total = int(usage.get("total_tokens") or 0) or prompt + completion
        except (TypeError, ValueError):
            return
        if not (prompt or completion or total):
            return
        self._prompt_tokens += prompt
        self._completion_tokens += completion
        self._total_tokens += total
        # 第一轮是真正"带着完整历史发送"的请求，校准比用它算；
        # 后续轮次只是同一轮工具循环的继续（上下文更满，不能代表历史快照）。
        # 工具循环在收尾的 usage 事件里直接指明 first_prompt_tokens，优先采用。
        first = int(usage.get("first_prompt_tokens") or 0)
        if first:
            self._first_prompt_tokens = first
        elif not self._first_prompt_tokens:
            self._first_prompt_tokens = prompt
        if source:
            self._usage_source = source

    def set_prompt_estimate(self, tokens: int, tools_tokens: int = 0, hints_tokens: int = 0) -> None:
        """登记本轮发送前对 prompt 的原始估算。

        tokens 是完整请求的估算，tools_tokens / hints_tokens 是其中"本地估算抓不到"
        的两块（工具定义、运行时追加的工具提示），用量面板据此把明细补齐到真实口径；
        与真实 prompt_tokens 配对后写进 trace，供 token 校准按模型回算系数。
        """
        self._prompt_estimate = max(0, int(tokens or 0))
        self._tools_estimate = max(0, int(tools_tokens or 0))
        self._hints_estimate = max(0, int(hints_tokens or 0))

    def set_estimated_tokens(self, prompt_tokens: int, completion_tokens: int) -> None:
        """厂商没给用量时的本地估算；只在 usage_source=estimated 时进入汇总。"""
        self._estimated_prompt = max(0, int(prompt_tokens or 0))
        self._estimated_completion = max(0, int(completion_tokens or 0))

    def record_injection(self, source: str, findings: list[dict]) -> None:
        """登记一条外部文本命中的注入告警；同一来源合并，不同来源按先后排列。"""
        if not findings:
            return
        patterns = [item.get("pattern", "") for item in findings if item.get("pattern")]
        for item in self._injection_alerts:
            if item["source"] == source:
                item["patterns"] = list(dict.fromkeys(item["patterns"] + patterns))
                return
        self._injection_alerts.append(
            {
                "source": source or "",
                "patterns": list(dict.fromkeys(patterns)),
                "count": len(findings),
            }
        )

    def record_injection_findings(self, findings: list[dict]) -> None:
        """批量登记 injection.guard_untrusted 产出的告警列表。"""
        for item in findings or []:
            self.record_injection(
                item.get("source", ""),
                item.get("findings") or [],
            )

    def finish(self) -> dict:
        """结束计时并返回 trace 字典（可重复调用，返回同一份结果）。"""
        if self._ended is None:
            self._ended = time.perf_counter()

        if self._usage_source == "api" and self._total_tokens:
            prompt, completion = self._prompt_tokens, self._completion_tokens
            total = self._total_tokens
        else:
            prompt, completion = self._estimated_prompt, self._estimated_completion
            total = prompt + completion
            self._usage_source = "estimated"

        # 真实用量与本次请求的原始估算配对，写入 trace 供按模型回算校准系数
        model = token_calibration.current_model()
        measured = self._usage_source == "api" and bool(self._first_prompt_tokens)
        prompt_estimate = self._prompt_estimate if measured else 0

        duration_ms = _ms(self._ended - self._started) if self._started else 0.0
        ttft_ms = (
            _ms(self._first_token - self._started)
            if self._started and self._first_token is not None
            else None
        )
        result = {
            "ttft_ms": ttft_ms,
            "duration_ms": duration_ms,
            "llm_rounds": self._llm_rounds,
            "retrieval_ms": round(self._retrieval_ms, _MS_DIGITS),
            "tool_spans": [dict(span) for span in self._tool_spans],
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": total,
            "usage_source": self._usage_source,
            # 第一轮真实 prompt 大小：上下文用量面板用它当真值锚点
            "first_prompt_tokens": self._first_prompt_tokens if self._usage_source == "api" else 0,
            # 校准样本：真实 prompt 与发送前原始估算（消息 + 工具定义 + 工具提示）
            "model": model,
            "prompt_estimate_tokens": prompt_estimate,
            "tools_estimate_tokens": self._tools_estimate,
            "hints_estimate_tokens": self._hints_estimate,
            # 注入防护：未命中时兼容既有字段，只多一个 false 与空列表
            "injection_detected": bool(self._injection_alerts),
            "injection_alerts": [dict(item) for item in self._injection_alerts],
        }
        if not self._calibration_fed and prompt_estimate:
            self._calibration_fed = True
            token_calibration.record(model, prompt_estimate, self._first_prompt_tokens)
        return result


def percentile(values: list[float], ratio: float) -> float:
    """最近秩百分位；空列表返回 0。链路汇总与端到端评测共用同一算法。"""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(ratio * (len(ordered) - 1)))))
    return round(ordered[index], 1)


def summarize_traces(
    user_id: str | None = None,
    session_id: str | None = None,
    limit: int = 100,
    scope: str = "mine",
) -> dict:
    """汇总最近的对话链路指标，给运维看板与端到端评测用，不返回任何聊天正文。

    什么时候该用我：需要判断"助手最近变慢了吗 / 首字太慢是不是检索拖的 /
    token 消耗是否异常"时调用。可按用户（scope=mine，必须传 user_id）或
    全站（scope=all，调用方负责校验管理员）过滤，也可只统计单个会话。
    返回轮数、首字均值/分位、总耗时均值与 p95、工具调用数、token 总量与口径来源。
    """
    rows = store.trace_rows(
        user_id=user_id if scope != "all" else None,
        session_id=session_id,
        limit=limit,
    )

    ttfts = [row["trace"].get("ttft_ms") for row in rows if row["trace"].get("ttft_ms") is not None]
    durations = [float(row["trace"].get("duration_ms") or 0) for row in rows]
    totals = [int(row["trace"].get("total_tokens") or 0) for row in rows]
    tool_counts: dict[str, int] = {}
    tool_calls = 0
    for row in rows:
        for span in row["trace"].get("tool_spans") or []:
            tool_calls += 1
            name = span.get("name") or "unknown"
            tool_counts[name] = tool_counts.get(name, 0) + 1

    turns = len(rows)
    return {
        "turns": turns,
        "scope": scope,
        "session_id": session_id,
        "avg_ttft_ms": round(sum(ttfts) / len(ttfts), 1) if ttfts else 0.0,
        "p95_duration_ms": percentile(durations, 0.95),
        "avg_duration_ms": round(sum(durations) / turns, 1) if turns else 0.0,
        "avg_llm_rounds": (
            round(sum(int(row["trace"].get("llm_rounds") or 0) for row in rows) / turns, 2)
            if turns
            else 0.0
        ),
        "tool_calls": tool_calls,
        "top_tools": [
            {"name": name, "count": count}
            for name, count in sorted(tool_counts.items(), key=lambda item: -item[1])[:5]
        ],
        "prompt_tokens": sum(int(row["trace"].get("prompt_tokens") or 0) for row in rows),
        "completion_tokens": sum(int(row["trace"].get("completion_tokens") or 0) for row in rows),
        "total_tokens": sum(totals),
        "avg_total_tokens": round(sum(totals) / turns, 1) if turns else 0.0,
        "usage_source": {
            "api": sum(1 for row in rows if row["trace"].get("usage_source") == "api"),
            "estimated": sum(
                1 for row in rows if row["trace"].get("usage_source") != "api"
            ),
        },
    }
