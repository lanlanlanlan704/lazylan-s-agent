<script setup>
// 个人空间里的“我的记忆”：用户可查看并删除模型保存的跨会话长期记忆。
import { onMounted, ref } from 'vue'
import { deleteUserMemory, fetchUserMemories } from '../agent/js/api'

const items = ref([])
const loading = ref(false)
const error = ref('')
const deletingId = ref(null)

function formatTime(value) {
  if (!value) return '-'
  return new Date(value * 1000).toLocaleString('zh-CN', { hour12: false })
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const body = await fetchUserMemories(20)
    if (body.code === 0) items.value = body.data.items || []
    else error.value = body.message || '记忆加载失败'
  } catch (e) {
    error.value = '记忆加载失败，请稍后重试'
  } finally {
    loading.value = false
  }
}

async function remove(item) {
  deletingId.value = item.id
  error.value = ''
  try {
    const body = await deleteUserMemory(item.id)
    if (body.code === 0) {
      items.value = items.value.filter((current) => current.id !== item.id)
    } else {
      error.value = body.message || '删除失败'
    }
  } catch (e) {
    error.value = '删除失败，请稍后重试'
  } finally {
    deletingId.value = null
  }
}

onMounted(load)
</script>

<template>
  <section class="memory-panel">
    <header class="memory-head">
      <div>
        <h3>我的记忆</h3>
        <p>办公助手在不同会话中继续使用的长期信息</p>
      </div>
      <button class="refresh-btn" :disabled="loading" @click="load">
        {{ loading ? '加载中…' : '刷新' }}
      </button>
    </header>

    <p v-if="error" class="memory-error">{{ error }}</p>
    <div v-if="loading && !items.length" class="memory-state">加载中…</div>
    <div v-else-if="!items.length" class="memory-state">
      暂无长期记忆。助手只会保存以后仍可能有用的稳定信息。
    </div>
    <ul v-else class="memory-list">
      <li v-for="item in items" :key="item.id">
        <div class="memory-content">
          <span>{{ item.content }}</span>
          <time>{{ formatTime(item.created_at) }}</time>
        </div>
        <button
          class="delete-btn"
          :disabled="deletingId === item.id"
          @click="remove(item)"
        >
          {{ deletingId === item.id ? '删除中…' : '删除' }}
        </button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.memory-panel {
  margin-top: 24px;
  padding: 22px;
  color: #e2e8f0;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid rgba(56, 130, 246, 0.22);
  border-radius: 14px;
}
.memory-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
.memory-head h3 {
  margin: 0;
  font-size: 17px;
}
.memory-head p {
  margin: 5px 0 0;
  color: #94a3b8;
  font-size: 13px;
}
.refresh-btn,
.delete-btn {
  padding: 6px 12px;
  border-radius: 7px;
  cursor: pointer;
}
.refresh-btn {
  color: #bfdbfe;
  background: rgba(37, 99, 235, 0.14);
  border: 1px solid rgba(96, 165, 250, 0.35);
}
.delete-btn {
  color: #fca5a5;
  background: transparent;
  border: 1px solid rgba(248, 113, 113, 0.35);
  white-space: nowrap;
}
.refresh-btn:disabled,
.delete-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.memory-state,
.memory-error {
  margin: 18px 0 0;
  color: #64748b;
  font-size: 13px;
}
.memory-error {
  color: #fca5a5;
}
.memory-list {
  display: grid;
  gap: 10px;
  margin: 18px 0 0;
  padding: 0;
  list-style: none;
}
.memory-list li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 14px;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid rgba(56, 130, 246, 0.12);
  border-radius: 9px;
}
.memory-content {
  display: grid;
  gap: 5px;
  min-width: 0;
  font-size: 13px;
  line-height: 1.55;
}
.memory-content time {
  color: #64748b;
  font-size: 11px;
}
@media (max-width: 640px) {
  .memory-panel {
    padding: 16px;
  }
  .memory-list li {
    align-items: flex-start;
  }
}
</style>
