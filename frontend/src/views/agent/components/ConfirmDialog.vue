<script setup>
// 通用确认弹窗：深色大屏风格，用于删除等危险操作。

defineProps({
  title: { type: String, default: '确认操作' },
  message: { type: String, default: '' },
  confirmText: { type: String, default: '删除' },
  cancelText: { type: String, default: '取消' }
})

const emit = defineEmits(['confirm', 'cancel'])
</script>

<template>
  <div class="confirm-overlay" @click.self="emit('cancel')">
    <div class="confirm-box">
      <p class="confirm-title">{{ title }}</p>
      <p class="confirm-text">{{ message }}</p>
      <div class="confirm-actions">
        <button class="confirm-btn" @click="emit('cancel')">{{ cancelText }}</button>
        <button class="confirm-btn danger" @click="emit('confirm')">{{ confirmText }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.confirm-overlay {
  position: absolute;
  inset: 0;
  z-index: 30;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(2, 6, 23, 0.68);
  backdrop-filter: blur(2px);
}
.confirm-box {
  width: 100%;
  max-width: 280px;
  padding: 18px;
  background: rgba(15, 23, 42, 0.98);
  border: 1px solid rgba(56, 130, 246, 0.35);
  border-radius: 10px;
  box-shadow: 0 0 30px rgba(0, 0, 0, 0.65);
}
.confirm-title {
  margin: 0 0 8px;
  font-size: 15px;
  font-weight: 600;
  color: #e2e8f0;
}
.confirm-text {
  margin: 0 0 18px;
  font-size: 13px;
  line-height: 1.6;
  color: #94a3b8;
  word-break: break-word;
}
.confirm-actions { display: flex; justify-content: flex-end; gap: 8px; }
.confirm-btn {
  padding: 7px 14px;
  font-size: 13px;
  color: #cbd5e1;
  background: rgba(30, 41, 59, 0.8);
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 6px;
  cursor: pointer;
}
.confirm-btn:hover { color: #fff; border-color: #2563eb; }
.confirm-btn.danger {
  color: #fecaca;
  background: rgba(127, 29, 29, 0.45);
  border-color: rgba(239, 68, 68, 0.5);
}
.confirm-btn.danger:hover {
  background: rgba(153, 27, 27, 0.65);
  border-color: #ef4444;
}
</style>
