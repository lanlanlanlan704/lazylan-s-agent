<script setup>
// 文件卡片：显示名称、类型、大小、来源会话，点击选中为当前文档，右侧可下载/删除。

import { computed } from 'vue'

const props = defineProps({
  file: { type: Object, required: true },
  active: { type: Boolean, default: false },
  busy: { type: Boolean, default: false }
})

const emit = defineEmits(['select', 'download', 'remove'])

const ICONS = { docx: '📄', xlsx: '📊', pptx: '📑', pdf: '📕' }

function icon(ext) {
  return ICONS[ext] || '📎'
}

// 只标"属于哪个对话"，查不到就留空
const sessionTitle = computed(() => props.file.session_title || '')

function sizeText(bytes) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}
</script>

<template>
  <div class="file-card" :class="{ active }" @click="emit('select', file)">
    <span class="file-icon">{{ icon(file.ext) }}</span>
    <div class="file-meta">
      <div class="file-name" :title="file.original_name">{{ file.original_name }}</div>
      <div class="file-sub">{{ file.ext.toUpperCase() }} · {{ sizeText(file.size) }}</div>
      <div v-if="sessionTitle" class="file-origin" :title="`来自「${sessionTitle}」`">
        来自「{{ sessionTitle }}」
      </div>
    </div>
    <div class="file-actions">
      <button :disabled="busy" title="下载" @click.stop="emit('download', file)">↓</button>
      <button class="close-btn" :disabled="busy" title="删除" @click.stop="emit('remove', file)">✕</button>
    </div>
  </div>
</template>

<style scoped>
.file-card {
  display: flex;
  align-items: center;
  gap: 10px;
  max-width: 78%;
  padding: 8px 10px;
  background: #1e293b;
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 10px;
  cursor: pointer;
}
.file-card.active { border-color: #2563eb; background: rgba(37, 99, 235, 0.18); }
.file-icon { font-size: 18px; }
.file-meta { min-width: 0; flex: 1; }
.file-name {
  font-size: 13px;
  color: #e2e8f0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.file-sub { font-size: 11px; color: #64748b; }
.file-origin {
  margin-top: 2px;
  padding: 1px 6px;
  display: inline-block;
  max-width: 100%;
  font-size: 10px;
  line-height: 1.5;
  border-radius: 4px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.file-origin { color: #93c5fd; background: rgba(37, 99, 235, 0.22); }
.file-actions { display: flex; gap: 4px; }
.file-actions button {
  width: 22px; height: 22px;
  font-size: 12px; line-height: 1;
  color: #cbd5e1;
  background: rgba(30, 41, 59, 0.8);
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 6px;
  cursor: pointer;
}
.file-actions button:hover { color: #fff; border-color: #2563eb; }
.file-actions .close-btn {
  transition: color 0.15s, background 0.15s, border-color 0.15s, transform 0.2s;
}
.file-actions .close-btn:hover {
  color: #fff;
  border-color: #2563eb;
  transform: rotate(90deg);
}
.file-actions .close-btn:active { transform: rotate(90deg) scale(0.92); }

.file-actions button:disabled { opacity: 0.4; cursor: not-allowed; }
</style>
