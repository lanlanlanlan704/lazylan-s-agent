<script setup>
// 历史会话面板：展示列表，发出选择、重命名、置顶、删除事件。
// 每条会话右侧一个"⋯"按钮，点开才是置顶 / 重命名 / 删除。

import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  sessions: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  busy: { type: Boolean, default: false },
  editingSessionId: { type: String, default: '' },
  editingTitle: { type: String, default: '' },
  // 当前打开的会话，用于高亮
  currentSessionId: { type: String, default: '' }
})

const emit = defineEmits([
  'update:editingTitle',
  'select',
  'rename-start',
  'rename-save',
  'rename-cancel',
  'pin',
  'delete'
])

// 当前展开菜单的会话；空字符串表示都收起
const openMenuId = ref('')

function toggleMenu(sessionId) {
  openMenuId.value = openMenuId.value === sessionId ? '' : sessionId
}

function closeMenu() {
  openMenuId.value = ''
}

function act(kind, session) {
  openMenuId.value = ''
  if (kind === 'pin') emit('pin', session)
  else if (kind === 'rename') emit('rename-start', session)
  else emit('delete', session)
}

// 重命名输入框：进入编辑时自动聚焦并选中原文字。
// 注意 ref 写在 v-for 里会变成数组，所以用函数 ref 只拿当前这一个。
let renameEl = null
function bindRenameInput(el) {
  renameEl = el
}
watch(
  () => props.editingSessionId,
  async (id) => {
    if (!id) return
    await nextTick()
    renameEl?.focus?.()
    renameEl?.select?.()
  }
)

// 兜底：点面板外任何地方（不论有没有改字）都直接保存并退出重命名。
// 有些区域会拦住默认的焦点转移（比如 3D 画布的拖拽处理），只靠 blur 会漏掉。
function saveIfRenamingOutside(event) {
  if (!props.editingSessionId) return
  if (event.target?.closest?.('.rename-input')) return
  const target = props.sessions.find((s) => s.session_id === props.editingSessionId)
  emit('rename-save', target || { session_id: props.editingSessionId, title: props.editingTitle })
}

onMounted(() => document.addEventListener('mousedown', saveIfRenamingOutside, true))
onBeforeUnmount(() =>
  document.removeEventListener('mousedown', saveIfRenamingOutside, true)
)

function formatTime(ts) {
  const d = new Date(ts * 1000)
  const pad = (n) => String(n).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}
</script>

<template>
  <div class="history-panel" @click="closeMenu">
    <div v-if="loading" class="history-empty">加载中…</div>
    <div v-else-if="sessions.length === 0" class="history-empty">暂无历史对话</div>

    <div
      v-for="s in sessions"
      :key="s.session_id"
      class="history-item"
      :class="{ pinned: s.pinned, active: s.session_id === currentSessionId }"
    >
      <input
        v-if="editingSessionId === s.session_id"
        class="rename-input"
        :ref="bindRenameInput"
        :value="editingTitle"
        maxlength="50"
        @input="emit('update:editingTitle', $event.target.value)"
        @keydown.enter="emit('rename-save', s)"
        @keydown.esc="emit('rename-cancel')"
        @blur="emit('rename-save', s)"
      />
      <template v-else>
        <button class="history-main" @click="emit('select', s)">
          <span class="history-title">
            <svg v-if="s.pinned" class="pin-mark" viewBox="0 0 24 24" width="11" height="11" aria-hidden="true">
              <path fill="currentColor" d="M16 9V4h1c.55 0 1-.45 1-1s-.45-1-1-1H7c-.55 0-1 .45-1 1s.45 1 1 1h1v5c0 1.66-1.34 3-3 3v2h5.97v7l1 1 1-1v-7H19v-2c-1.66 0-3-1.34-3-3z" />
            </svg>
            {{ s.title }}
          </span>
          <span class="history-meta">{{ formatTime(s.updated_at) }} · {{ s.message_count }} 轮</span>
        </button>

        <button
          class="item-menu-btn"
          :class="{ active: openMenuId === s.session_id }"
          title="更多"
          :disabled="busy"
          @click.stop="toggleMenu(s.session_id)"
        >
          <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
            <circle cx="5" cy="12" r="1.8" fill="currentColor" />
            <circle cx="12" cy="12" r="1.8" fill="currentColor" />
            <circle cx="19" cy="12" r="1.8" fill="currentColor" />
          </svg>
        </button>

        <div v-if="openMenuId === s.session_id" class="item-menu" @click.stop>
          <button :disabled="busy" @click="act('pin', s)">{{ s.pinned ? '取消置顶' : '置顶' }}</button>
          <button :disabled="busy" @click="act('rename', s)">重命名</button>
          <button class="danger" :disabled="busy" @click="act('delete', s)">删除</button>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.history-panel {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: rgba(100, 116, 139, 0.45) transparent;
}
.history-panel::-webkit-scrollbar { width: 6px; }
.history-panel::-webkit-scrollbar-track { background: transparent; }
.history-panel::-webkit-scrollbar-thumb {
  background: rgba(100, 116, 139, 0.45);
  border-radius: 3px;
}
.history-panel::-webkit-scrollbar-thumb:hover { background: rgba(148, 163, 184, 0.65); }
.history-empty { padding: 14px; text-align: center; font-size: 12px; color: #64748b; }
.history-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 2px;
  border-bottom: 1px solid rgba(100, 116, 139, 0.15);
}
.history-item:hover { background: rgba(37, 99, 235, 0.15); }
/* 当前打开的会话：底色加深 + 左侧竖条，一眼能看出在哪一条 */
.history-item.active {
  background: rgba(37, 99, 235, 0.3);
  box-shadow: inset 3px 0 0 #38bdf8;
}
.history-item.active .history-title { color: #fff; }
.history-item.active .history-meta { color: #cbd5e1; }
.history-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  padding: 9px 2px 9px 12px;
  text-align: left;
  background: transparent;
  border: none;
  cursor: pointer;
}
.item-menu-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  margin-right: 6px;
  padding: 0;
  color: #94a3b8;
  background: transparent;
  border: none;
  border-radius: 4px;
  cursor: pointer;
}
.item-menu-btn:hover,
.item-menu-btn.active { color: #fff; background: rgba(100, 116, 139, 0.35); }
.item-menu-btn:disabled { opacity: 0.4; cursor: not-allowed; }

.item-menu {
  position: absolute;
  right: 4px;
  top: 34px;
  z-index: 5;
  display: flex;
  flex-direction: column;
  min-width: 92px;
  padding: 3px;
  background: rgba(15, 23, 42, 0.99);
  border: 1px solid rgba(100, 116, 139, 0.45);
  border-radius: 6px;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
}
.item-menu button {
  padding: 7px 10px;
  font-size: 12px;
  text-align: left;
  color: #cbd5e1;
  background: transparent;
  border: none;
  border-radius: 4px;
  cursor: pointer;
  white-space: nowrap;
}
.item-menu button:hover { color: #fff; background: rgba(37, 99, 235, 0.25); }
.item-menu button:disabled { opacity: 0.4; cursor: not-allowed; }
.item-menu button.danger { color: #fca5a5; }
.item-menu button.danger:hover { background: rgba(127, 29, 29, 0.4); }

.rename-input {
  flex: 1;
  margin: 8px 8px 8px 12px;
  padding: 6px 8px;
  font-size: 12px;
  color: #e2e8f0;
  background: rgba(30, 41, 59, 0.9);
  border: 1px solid #2563eb;
  border-radius: 6px;
  outline: none;
}
.history-title {
  display: flex;
  align-items: center;
  gap: 3px;
  font-size: 12px;
  color: #e2e8f0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pin-mark { flex-shrink: 0; color: #fbbf24; }
.history-meta { font-size: 10px; color: #64748b; }
/* 置顶会话用左侧色条再强调一次 */
.history-item.pinned { box-shadow: inset 2px 0 0 #fbbf24; }
</style>
