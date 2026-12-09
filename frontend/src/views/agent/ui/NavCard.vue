<script setup>
// 导航卡片：显示 Agent 把界面带到了哪里，位置文字来自后端清单原文（不是模型自己说的）。
// 失败时显示真实原因；「再指一次」重新执行，弹窗关了找不到地方时很有用。

import { computed, ref } from 'vue'
import { runAction } from './executor'

const props = defineProps({
  // { id, type, target?, action?, args?, title, location, ok, message, running }
  item: { type: Object, required: true }
})

const retrying = ref(false)

const status = computed(() => {
  if (props.item.running) return { text: '正在打开…', cls: 'running' }
  if (props.item.ok === false) return { text: '未能打开', cls: 'failed' }
  return { text: '已打开', cls: 'ok' }
})

const retryable = computed(() => props.item.type === 'navigate' && !!props.item.target)

async function retry() {
  if (retrying.value || !retryable.value) return
  retrying.value = true
  try {
    const action = {
      type: 'navigate',
      target: props.item.target,
      title: props.item.title,
      location: props.item.location
    }
    const result = await runAction(action)
    props.item.ok = result.ok
    props.item.message = result.message
  } finally {
    retrying.value = false
  }
}
</script>

<template>
  <div class="nav-card" :class="status.cls">
    <div class="nav-head">
      <span class="nav-dot" />
      <span class="nav-title">{{ status.text }} · {{ item.title }}</span>
      <button v-if="retryable" class="nav-retry" :disabled="retrying" @click="retry">
        {{ retrying ? '正在…' : item.ok === false ? '重试' : '再指一次' }}
      </button>
    </div>
    <div v-if="item.location" class="nav-location">{{ item.location }}</div>
    <div v-if="item.ok === false && item.message" class="nav-message">{{ item.message }}</div>
  </div>
</template>

<style scoped>
.nav-card {
  margin-top: 6px;
  padding: 8px 10px;
  border: 1px solid rgba(100, 116, 139, 0.35);
  border-left: 3px solid #64748b;
  border-radius: 8px;
  background: rgba(30, 41, 59, 0.6);
  font-size: 12px;
  line-height: 1.6;
}
.nav-card.ok { border-left-color: #22c55e; }
.nav-card.failed { border-left-color: #ef4444; }
.nav-card.running { border-left-color: #38bdf8; }

.nav-head {
  display: flex;
  align-items: center;
  gap: 6px;
}
.nav-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #64748b;
  flex-shrink: 0;
}
.nav-card.ok .nav-dot { background: #22c55e; }
.nav-card.failed .nav-dot { background: #ef4444; }
.nav-card.running .nav-dot { background: #38bdf8; animation: pulse 1.2s infinite; }
.nav-title {
  flex: 1;
  min-width: 0;
  color: #e2e8f0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.nav-retry {
  flex-shrink: 0;
  padding: 2px 8px;
  font-size: 11px;
  color: #7dd3fc;
  background: rgba(37, 99, 235, 0.18);
  border: 1px solid rgba(37, 99, 235, 0.45);
  border-radius: 999px;
  cursor: pointer;
}
.nav-retry:hover:not(:disabled) { color: #fff; border-color: #2563eb; }
.nav-retry:disabled { opacity: 0.5; cursor: not-allowed; }
.nav-location { margin-top: 3px; color: #94a3b8; }
.nav-message { margin-top: 3px; color: #fca5a5; }

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.3; }
}
</style>
