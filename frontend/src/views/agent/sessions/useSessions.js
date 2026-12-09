// 历史会话模块的状态与逻辑：列表、重命名、置顶、删除。
// 会话切换本身由页面组合层处理，这里只负责数据操作。

import { ref } from 'vue'
import { deleteSession, fetchSessions, updateSession } from '../js/api'

const PAGE_SIZE = 20

export function useSessions({ isBusy, getCurrentSessionId, onCurrentDeleted }) {
  const sessions = ref([])
  const sessionsLoading = ref(false)
  const editingSessionId = ref('')
  const editingTitle = ref('')
  const pendingDelete = ref(null)

  async function loadSessions() {
    sessionsLoading.value = true
    try {
      const res = await fetchSessions(PAGE_SIZE)
      if (res.code === 0) {
        sessions.value = res.data.items
      }
    } finally {
      sessionsLoading.value = false
    }
  }

  function startRename(session) {
    if (isBusy()) return
    editingSessionId.value = session.session_id
    editingTitle.value = session.title
  }

  function cancelRename() {
    editingSessionId.value = ''
    editingTitle.value = ''
  }

  async function saveRename(session) {
    const title = editingTitle.value.trim()
    if (!title || title === session.title) {
      cancelRename()
      return
    }

    const res = await updateSession(session.session_id, { title })
    if (res.code === 0) {
      session.title = res.data.title
    }
    cancelRename()
  }

  async function togglePin(session) {
    if (isBusy()) return

    const res = await updateSession(session.session_id, { pinned: !session.pinned })
    if (res.code === 0) {
      session.pinned = res.data.pinned
      sessions.value.sort(
        (a, b) => Number(b.pinned) - Number(a.pinned) || b.updated_at - a.updated_at
      )
    }
  }

  function removeSession(session) {
    if (isBusy()) return
    pendingDelete.value = session
  }

  function cancelDelete() {
    pendingDelete.value = null
  }

  async function confirmDelete() {
    const session = pendingDelete.value
    if (!session) return
    pendingDelete.value = null

    const res = await deleteSession(session.session_id)
    if (res.code !== 0) return

    sessions.value = sessions.value.filter((s) => s.session_id !== session.session_id)
    if (getCurrentSessionId() === session.session_id) {
      onCurrentDeleted()
    }
  }

  return {
    sessions,
    sessionsLoading,
    editingSessionId,
    editingTitle,
    pendingDelete,
    loadSessions,
    startRename,
    cancelRename,
    saveRename,
    togglePin,
    removeSession,
    cancelDelete,
    confirmDelete
  }
}
