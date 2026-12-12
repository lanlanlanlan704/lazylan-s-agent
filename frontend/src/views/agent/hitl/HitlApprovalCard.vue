<script setup>
// 审批卡片：HITL 挂起的写操作在这里定点确认。
// 只负责模板与样式，状态与提交逻辑在 useHitlCard。

import { useHitlCard } from './useHitlCard'

const props = defineProps({
  // { action_id, tool_name, args, summary, risk_level, status, result, result_json, note }
  card: { type: Object, required: true }
})

const {
  submitting,
  error,
  status,
  meta,
  title,
  riskLabel,
  canResolve,
  staleNotice,
  paramEntries,
  resultText,
  noteText,
  approve,
  reject
} = useHitlCard(() => props.card)
</script>

<template>
  <div class="hitl-card" :class="meta.cls">
    <div class="hitl-head">
      <span class="hitl-dot" />
      <span class="hitl-title">{{ title }}</span>
      <span v-if="riskLabel" class="hitl-risk" :class="card.risk_level">{{ riskLabel }}</span>
      <span class="hitl-status">{{ meta.label }}</span>
    </div>

    <div class="hitl-summary">{{ card.summary || card.tool_name }}</div>

    <div v-if="paramEntries.length" class="hitl-params">
      <div v-for="entry in paramEntries" :key="entry.key" class="hitl-param">
        <span class="param-label">{{ entry.label }}</span>
        <span class="param-value" :title="entry.value">{{ entry.value }}</span>
      </div>
    </div>

    <div v-if="status === 'pending' && !staleNotice" class="hitl-actions">
      <button class="hitl-btn approve" :disabled="!canResolve" @click.stop="approve">
        {{ submitting === 'approve' ? '执行中…' : '确认执行' }}
      </button>
      <button class="hitl-btn reject" :disabled="!canResolve" @click.stop="reject">
        {{ submitting === 'reject' ? '提交中…' : '拒绝' }}
      </button>
    </div>

    <div v-else-if="status === 'pending'" class="hitl-result stale">{{ staleNotice }}</div>

    <div v-else class="hitl-result">
      <span v-if="resultText">{{ resultText }}</span>
      <span v-else-if="status === 'rejected'">已拒绝，未执行该操作</span>
      <span v-else-if="status === 'expired'">审批已过期，请重新发起操作</span>
      <span v-else-if="status === 'failed'">执行失败，可重新发起该操作</span>
      <span v-else>操作已完成</span>
    </div>

    <div v-if="noteText" class="hitl-note">备注：{{ noteText }}</div>
    <div v-if="error" class="hitl-error">{{ error }}</div>
  </div>
</template>

<style scoped>
.hitl-card {
  margin-top: 6px;
  padding: 10px 12px;
  border: 1px solid rgba(100, 116, 139, 0.35);
  border-left: 3px solid #f59e0b;
  border-radius: 8px;
  background: rgba(30, 41, 59, 0.6);
  font-size: 12px;
  line-height: 1.6;
}
.hitl-card.approved { border-left-color: #22c55e; }
.hitl-card.rejected { border-left-color: #64748b; }
.hitl-card.expired { border-left-color: #64748b; }
.hitl-card.failed { border-left-color: #ef4444; }

.hitl-head {
  display: flex;
  align-items: center;
  gap: 6px;
}
.hitl-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
  background: #f59e0b;
}
.hitl-card.approved .hitl-dot { background: #22c55e; }
.hitl-card.rejected .hitl-dot,
.hitl-card.expired .hitl-dot { background: #64748b; }
.hitl-card.failed .hitl-dot { background: #ef4444; }
.hitl-card.pending .hitl-dot { animation: hitl-pulse 1.2s infinite; }

.hitl-title {
  flex: 1;
  min-width: 0;
  font-weight: 600;
  color: #f8fafc;
}
.hitl-risk {
  flex-shrink: 0;
  padding: 0 6px;
  font-size: 10px;
  border-radius: 999px;
  color: #94a3b8;
  border: 1px solid rgba(148, 163, 184, 0.4);
}
.hitl-risk.medium {
  color: #fcd34d;
  border-color: rgba(245, 158, 11, 0.45);
}
.hitl-risk.high {
  color: #fca5a5;
  border-color: rgba(239, 68, 68, 0.5);
}
.hitl-status {
  flex-shrink: 0;
  font-size: 11px;
  color: #94a3b8;
}
.hitl-card.approved .hitl-status { color: #4ade80; }
.hitl-card.failed .hitl-status { color: #fca5a5; }

.hitl-summary {
  margin-top: 4px;
  color: #e2e8f0;
  word-break: break-word;
}
.hitl-params {
  display: flex;
  flex-direction: column;
  gap: 1px;
  margin-top: 4px;
}
.hitl-param {
  display: flex;
  gap: 6px;
  min-width: 0;
}
.param-label {
  flex-shrink: 0;
  color: #64748b;
}
.param-value {
  min-width: 0;
  color: #cbd5e1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.hitl-actions {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}
.hitl-btn {
  padding: 4px 12px;
  font-size: 12px;
  border-radius: 6px;
  cursor: pointer;
  transition: color 0.15s, background 0.15s, border-color 0.15s;
}
.hitl-btn.approve {
  color: #fff;
  background: #2563eb;
  border: 1px solid #2563eb;
}
.hitl-btn.approve:hover:not(:disabled) { background: #1d4ed8; }
.hitl-btn.reject {
  color: #cbd5e1;
  background: transparent;
  border: 1px solid rgba(100, 116, 139, 0.45);
}
.hitl-btn.reject:hover:not(:disabled) { color: #fca5a5; border-color: #ef4444; }
.hitl-btn:disabled { opacity: 0.5; cursor: not-allowed; }

.hitl-result {
  margin-top: 6px;
  color: #94a3b8;
  word-break: break-word;
  white-space: pre-wrap;
}
.hitl-card.approved .hitl-result { color: #86efac; }
.hitl-card.failed .hitl-result { color: #fca5a5; }
.hitl-note {
  margin-top: 2px;
  color: #64748b;
  word-break: break-word;
}
.hitl-error {
  margin-top: 6px;
  color: #fca5a5;
}

@keyframes hitl-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.3; }
}
</style>
