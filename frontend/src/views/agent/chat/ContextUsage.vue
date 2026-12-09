<script setup>
// 上下文用量小圆圈：放在输入框右侧，类似主流 Agent 的上下文指示。
// 圆圈按"占模型窗口的比例"填充；点开显示已用 / 窗口 / 压缩线等详情。

import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps({
  usage: { type: Object, default: null }
})

const expanded = ref(false)
const rootRef = ref(null)

const used = computed(() => props.usage?.used_tokens || 0)
const windowTokens = computed(() => props.usage?.window_tokens || 0)
const threshold = computed(() => props.usage?.threshold_tokens || 0)
// 空对话占位：还没拿到后端数据（窗口和压缩线都为 0）时只画一个空环
const isPlaceholder = computed(() => !windowTokens.value)

// 圆圈填充按“占模型窗口的比例”，而不是占压缩线的比例：
// 窗口 1M 时用了 40K 就是 4%，压缩线 150K 只是窗口里的一个刻度。
const windowPercent = computed(() => {
  if (!windowTokens.value) return 0
  return Math.min(100, (used.value / windowTokens.value) * 100)
})

// 压缩线在圆圈里的位置（相对于窗口），用于画刻度
const thresholdMark = computed(() => {
  if (!windowTokens.value || !threshold.value) return null
  return Math.min(100, (threshold.value / windowTokens.value) * 100)
})

const level = computed(() => {
  if (!threshold.value) return 'normal'
  if (used.value >= threshold.value) return 'over'
  if (used.value >= threshold.value * 0.9) return 'near'
  return 'normal'
})

// 圆周长（半径 10）
const CIRC = 2 * Math.PI * 10
const dash = computed(() => `${(windowPercent.value / 100) * CIRC} ${CIRC}`)

// 压缩线刻度：在圆周上画一小段
const markDash = computed(() => {
  if (thresholdMark.value === null) return null
  const offset = (thresholdMark.value / 100) * CIRC
  return { dasharray: `1.5 ${CIRC}`, dashoffset: -offset }
})

const summary = computed(() => {
  if (!props.usage) return ''
  if (isPlaceholder.value) return '新对话'
  return `${formatK(used.value)} / ${formatK(windowTokens.value)}`
})

const breakdown = computed(() => props.usage?.breakdown || {})
const hasCompressed = computed(() => !!props.usage?.compressed_at)

function formatK(value) {
  const n = Number(value) || 0
  if (n >= 1000000) return `${(n / 1000000).toFixed(2)}M`
  if (n >= 1000) return `${(n / 1000).toFixed(1)}K`
  return String(n)
}

function toggle() {
  expanded.value = !expanded.value
}

function onDocClick(event) {
  if (!expanded.value) return
  if (rootRef.value?.contains(event.target)) return
  expanded.value = false
}

onMounted(() => document.addEventListener('mousedown', onDocClick))
onBeforeUnmount(() => document.removeEventListener('mousedown', onDocClick))
</script>

<template>
  <div v-if="usage" ref="rootRef" class="usage-dot" :class="level">
    <button class="dot-btn" :title="`上下文 ${summary}`" @click="toggle">
      <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
        <circle cx="12" cy="12" r="10" class="track" />
        <!-- 压缩线刻度 -->
        <circle
          v-if="markDash"
          cx="12"
          cy="12"
          r="10"
          class="mark"
          :stroke-dasharray="markDash.dasharray"
          :stroke-dashoffset="markDash.dashoffset"
        />
        <circle
          cx="12"
          cy="12"
          r="10"
          class="fill"
          :stroke-dasharray="dash"
          transform="rotate(-90 12 12)"
        />
      </svg>
    </button>

    <div v-if="expanded" class="usage-pop">
      <div class="pop-head">
        上下文用量<span v-if="usage.estimated && !isPlaceholder" class="approx">≈</span>
      </div>
      <template v-if="isPlaceholder">
        <div class="pop-line muted">新对话，还没有发送消息</div>
        <div class="pop-line muted">发送第一条后会显示已用 token 与窗口占比</div>
      </template>
      <template v-else>
        <div class="pop-row">
          <span>已用</span>
          <b>{{ formatK(used) }} / {{ formatK(windowTokens) }}</b>
          <span class="pct">{{ windowPercent.toFixed(1) }}%</span>
        </div>
        <div class="pop-bar">
          <div class="pop-fill" :style="{ width: windowPercent + '%' }"></div>
          <div
            v-if="thresholdMark"
            class="pop-mark"
            :style="{ left: thresholdMark + '%' }"
            :title="`压缩线 ${formatK(threshold)}`"
          ></div>
        </div>
        <div class="pop-line">压缩线 <b>{{ formatK(threshold) }}</b>（超线自动压缩早期对话）</div>
        <div class="pop-breakdown">
          <span>热摘要 {{ formatK(breakdown.summary) }}</span>
          <span>未压缩原文 {{ formatK(breakdown.history) }}</span>
          <span>系统与工具 {{ formatK(breakdown.system_and_tools) }}</span>
        </div>
        <div v-if="hasCompressed" class="pop-line muted">本会话已发生过上下文压缩</div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.usage-dot {
  position: relative;
  display: flex;
  align-items: center;
}
.dot-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  padding: 0;
  background: transparent;
  border: none;
  border-radius: 50%;
  cursor: pointer;
  color: #94a3b8;
}
.dot-btn:hover {
  background: rgba(148, 163, 184, 0.12);
}
svg circle {
  fill: none;
  stroke-width: 2;
}
svg .track {
  stroke: rgba(148, 163, 184, 0.25);
}
svg .fill {
  stroke: #64748b;
  stroke-linecap: round;
  transition: stroke-dasharray 0.3s ease;
}
svg .mark {
  stroke: rgba(245, 158, 11, 0.9);
  stroke-width: 2;
}
.usage-dot.near svg .fill {
  stroke: #f59e0b;
}
.usage-dot.over svg .fill {
  stroke: #ef4444;
}

.usage-pop {
  position: absolute;
  right: 0;
  bottom: 38px;
  z-index: 30;
  width: 230px;
  padding: 10px 12px;
  background: #0f172a;
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 10px;
  box-shadow: 0 12px 32px rgba(2, 6, 23, 0.55);
  font-size: 12px;
  color: #cbd5e1;
}
.pop-head {
  font-size: 12px;
  color: #94a3b8;
  margin-bottom: 8px;
}
.pop-head .approx {
  margin-left: 2px;
  color: #64748b;
}
.pop-row {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin-bottom: 6px;
}
.pop-row b {
  color: #e2e8f0;
  font-variant-numeric: tabular-nums;
}
.pop-row .pct {
  margin-left: auto;
  color: #38bdf8;
  font-variant-numeric: tabular-nums;
}
.pop-bar {
  position: relative;
  height: 4px;
  border-radius: 2px;
  background: rgba(148, 163, 184, 0.22);
  overflow: hidden;
  margin-bottom: 8px;
}
.pop-fill {
  height: 100%;
  border-radius: 2px;
  background: #3b82f6;
}
.usage-dot.near .pop-fill {
  background: #f59e0b;
}
.usage-dot.over .pop-fill {
  background: #ef4444;
}
.pop-mark {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  background: rgba(245, 158, 11, 0.9);
}
.pop-line {
  color: #94a3b8;
  margin-bottom: 6px;
}
.pop-line b {
  color: #e2e8f0;
}
.pop-line.muted {
  color: #64748b;
  margin-bottom: 0;
}
.pop-breakdown {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  padding-top: 6px;
  border-top: 1px solid rgba(100, 116, 139, 0.25);
  color: #94a3b8;
}
</style>
