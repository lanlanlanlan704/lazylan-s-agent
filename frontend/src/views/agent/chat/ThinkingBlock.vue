<script setup>
// 可折叠思考过程面板：集中收纳模型推理过程、工具调用步骤与参考依据。
// 生成中默认展开，回答开始输出或结束后自动折叠；用户手动点击后以用户选择为准。

import { computed, ref, watch } from 'vue'
import ToolCallCard from '../files/ToolCallCard.vue'

const props = defineProps({
  thinking: { type: String, default: '' },
  tools: { type: Array, default: () => [] },
  sources: { type: Array, default: () => [] },
  grounding: { type: Object, default: null },
  // 本轮链路 trace：{ ttft_ms, duration_ms, llm_rounds, retrieval_ms, tool_spans, total_tokens, usage_source }
  // 只有回答结束后才有；没有时不显示耗时摘要那一行
  trace: { type: Object, default: null },
  streaming: { type: Boolean, default: false },
  hasAnswer: { type: Boolean, default: false }
})

const hasGrounding = computed(
  () => Boolean(props.grounding && props.grounding.status && props.grounding.status !== 'skipped')
)

// trace 只有回答结束后才下发；没有、或字段全空时不显示耗时摘要
const hasTrace = computed(() => Boolean(props.trace && props.trace.duration_ms))

// 尽量短：首字 1.2s · 总 3.4s · 842 tokens（预估值加 ≈）
const traceSummary = computed(() => {
  if (!hasTrace.value) return ''
  const trace = props.trace
  const parts = []
  if (trace.ttft_ms != null) parts.push(`首字 ${formatMs(trace.ttft_ms)}`)
  parts.push(`总 ${formatMs(trace.duration_ms)}`)
  const tokens = Number(trace.total_tokens) || 0
  if (tokens) {
    const prefix = trace.usage_source === 'api' ? '' : '≈'
    parts.push(`${prefix}${formatTokens(tokens)} tokens`)
  }
  return parts.join(' · ')
})

function formatMs(value) {
  const ms = Number(value) || 0
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`
  return `${Math.round(ms)}ms`
}

function formatTokens(value) {
  const n = Number(value) || 0
  if (n >= 1000) return `${(n / 1000).toFixed(1)}K`
  return String(n)
}

const hasContent = computed(
  () =>
    Boolean(props.thinking) ||
    props.tools.length > 0 ||
    props.sources.length > 0 ||
    hasGrounding.value ||
    hasTrace.value
)

const open = ref(props.streaming && !props.hasAnswer)
let manualToggled = false

watch(
  () => [props.streaming, props.hasAnswer],
  ([isStreaming, answerReady]) => {
    if (manualToggled) return
    if (!isStreaming || answerReady) {
      open.value = false
    } else {
      open.value = true
    }
  }
)

function toggle() {
  manualToggled = true
  open.value = !open.value
}

const summaryLabel = computed(() => {
  const parts = []
  if (props.tools.length) parts.push(`调用 ${props.tools.length} 个工具`)
  if (props.sources.length) parts.push(`参考 ${props.sources.length} 条依据`)
  const detail = parts.length ? `（${parts.join(' · ')}）` : ''
  if (props.streaming && !props.hasAnswer) {
    return `正在思考${detail}`
  }
  // 没有思考过程、只剩耗时摘要时，不要说"已思考"
  if (!props.thinking && !props.tools.length && !props.sources.length && !hasGrounding.value && hasTrace.value) {
    return '本轮用时'
  }
  return `已思考${detail}`
})

const groundingLabel = computed(() => {
  if (!hasGrounding.value) return ''
  return props.grounding.status === 'warn' ? '含未核实细节' : '事实核查通过'
})
</script>

<template>
  <div v-if="hasContent" class="thinking-box" :class="{ open, active: streaming && !hasAnswer }">
    <button
      type="button"
      class="thinking-toggle"
      :aria-expanded="open"
      @click="toggle"
    >
      <span class="thinking-dot" />
      <span class="thinking-summary">{{ summaryLabel }}</span>
      <span
        v-if="hasGrounding"
        class="grounding-badge"
        :class="grounding.status === 'warn' ? 'warn' : 'ok'"
      >
        {{ groundingLabel }}
      </span>
      <span class="thinking-chevron" aria-hidden="true">{{ open ? '▾' : '▸' }}</span>
    </button>

    <div v-if="open" class="thinking-body">
      <div v-if="tools.length" class="thinking-tools">
        <ToolCallCard v-for="(tool, idx) in tools" :key="tool.id || idx" :tool="tool" />
      </div>

      <div v-if="thinking" class="thinking-text">{{ thinking }}</div>

      <div v-if="sources.length" class="thinking-sources">
        <div class="sources-title">参考依据</div>
        <div
          v-for="s in sources"
          :key="s.url || s.doc_id || s.title"
          class="source-row"
        >
          <a v-if="s.url" :href="s.url" target="_blank" rel="noopener noreferrer">{{ s.title }}</a>
          <span v-else>
            {{ s.title }}<template v-if="s.section"> · {{ s.section }}</template>
            <template v-if="s.version">（{{ s.version }}）</template>
            <span v-if="s.low_confidence" class="source-low">低置信</span>
          </span>
        </div>
      </div>

      <div v-if="hasGrounding" class="thinking-grounding" :class="grounding.status === 'warn' ? 'warn' : 'ok'">
        <div class="grounding-title">后验事实核查</div>
        <div v-if="grounding.status === 'warn'" class="grounding-detail">
          未在检索原文中找到直接依据：{{ (grounding.unverified_claims || []).join('、') }}
        </div>
        <div v-else class="grounding-detail">
          已核对 {{ grounding.checked_count }} 项具体数据（{{ (grounding.verified_claims || []).join('、') }}），均有依据支撑。
        </div>
      </div>

      <!-- 链路耗时与用量：低调的一行小字，回答结束后才有 -->
      <div v-if="hasTrace" class="thinking-trace" :title="trace.usage_source === 'api' ? '用量由模型厂商返回' : '厂商未返回用量，按本地估算'">
        {{ traceSummary }}
      </div>
    </div>
  </div>
</template>

<style scoped>
.thinking-box {
  align-self: flex-start;
  max-width: 100%;
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid rgba(100, 116, 139, 0.28);
  overflow: hidden;
}
.thinking-toggle {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 5px 10px;
  font-size: 12px;
  color: #94a3b8;
  background: transparent;
  border: none;
  cursor: pointer;
  text-align: left;
}
.thinking-toggle:hover {
  color: #e2e8f0;
  background: rgba(30, 41, 59, 0.5);
}
.thinking-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #64748b;
  flex-shrink: 0;
}
.thinking-box.active .thinking-dot {
  background: #22d3ee;
  animation: think-pulse 1.2s infinite;
}
.thinking-summary {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.thinking-chevron {
  font-size: 11px;
  color: #64748b;
  flex-shrink: 0;
}
.thinking-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px 10px 10px;
  border-top: 1px solid rgba(100, 116, 139, 0.2);
}
.thinking-tools {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.thinking-text {
  font-size: 12px;
  line-height: 1.55;
  color: #94a3b8;
  white-space: pre-wrap;
  word-break: break-word;
  padding-left: 8px;
  border-left: 2px solid rgba(34, 211, 238, 0.35);
}
.thinking-sources {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 11px;
  line-height: 1.5;
  color: #94a3b8;
}
.sources-title {
  color: #64748b;
}
.source-row {
  color: #7dd3fc;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.source-row a {
  color: #7dd3fc;
  text-decoration: none;
}
.source-row a:hover {
  text-decoration: underline;
}
.source-low {
  margin-left: 6px;
  padding: 0 4px;
  border-radius: 4px;
  font-size: 11px;
  color: #94a3b8;
  border: 1px solid #475569;
}
.grounding-badge {
  flex-shrink: 0;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 11px;
  line-height: 1.4;
}
.grounding-badge.ok {
  color: #86efac;
  background: rgba(22, 163, 74, 0.18);
  border: 1px solid rgba(74, 222, 128, 0.3);
}
.grounding-badge.warn {
  color: #fcd34d;
  background: rgba(217, 119, 6, 0.18);
  border: 1px solid rgba(251, 191, 36, 0.35);
}
.thinking-grounding {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-radius: 6px;
  font-size: 11px;
  line-height: 1.5;
}
.thinking-grounding.ok {
  color: #bbf7d0;
  background: rgba(22, 163, 74, 0.12);
}
.thinking-grounding.warn {
  color: #fde68a;
  background: rgba(217, 119, 6, 0.14);
}
.grounding-title {
  font-weight: 600;
}
.grounding-detail {
  overflow-wrap: anywhere;
  word-break: break-word;
}

/* 链路耗时与用量：12px 以下的小字，比正文和依据更淡，不抢注意力 */
.thinking-trace {
  font-size: 11px;
  line-height: 1.5;
  color: #64748b;
  letter-spacing: 0.02em;
}

@keyframes think-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}
</style>
