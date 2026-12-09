// 管理员用户管理：列表、页签、新增 / 编辑 / 重置 / 删除的状态与请求。
// .vue 只负责渲染，业务逻辑集中在这里。

import { computed, reactive, ref } from 'vue'
import {
  createAdminUser,
  deleteAdminUser,
  fetchAdminUsers,
  fetchDepartments,
  resetAdminUserPassword,
  updateAdminUser
} from '../../../api/index'

// 页签顺序与后端 counts 的 key 一致
export const ROLE_TABS = [
  { role: 'admin', label: '管理员' },
  { role: 'teacher', label: '教师' },
  { role: 'student', label: '学生' },
  { role: 'visitor', label: '游客' }
]

const ROLE_LABELS = { admin: '管理员', teacher: '教师', student: '学生', visitor: '游客' }
const USERNAME_RE = /^[A-Za-z0-9_-]{2,32}$/
const PAGE_SIZE = 100 // 账号量级小，一次取满；后端支持分页，界面暂不做翻页

export function useAdminUsers(currentUserId) {
  const activeRole = ref('admin')
  const counts = ref({ admin: 0, teacher: 0, student: 0, visitor: 0 })
  const departments = ref([])
  const departmentError = ref('')
  const items = ref([])
  const loading = ref(false)
  const error = ref('')
  const notice = ref('')
  const noticeOk = ref(false)

  // 新增 / 编辑弹窗
  const formOpen = ref(false)
  const formMode = ref('create')
  const formBusy = ref(false)
  const formError = ref('')
  const editingUserId = ref('')
  const form = reactive({
    role: 'teacher',
    username: '',
    name: '',
    grade: '',
    title: '',
    department: '',
    status: 'normal'
  })

  // 重置 / 删除确认弹窗
  const confirmOpen = ref(false)
  const confirmBusy = ref(false)
  const confirmError = ref('')
  const confirmKind = ref('') // reset | delete
  const confirmTarget = ref(null)

  const activeLabel = computed(
    () => ROLE_TABS.find((tab) => tab.role === activeRole.value)?.label || ''
  )
  const canCreate = computed(() => activeRole.value !== 'visitor')
  const confirmText = computed(() => {
    const target = confirmTarget.value
    if (!target) return ''
    if (confirmKind.value === 'reset') {
      return `把「${target.username}」的密码重置为 123456？重置后该账号所有登录状态会失效。`
    }
    return `删除「${target.username}」？该账号的会话、文档、选课记录会一并删除，且无法恢复。`
  })

  function roleLabel(role) {
    return ROLE_LABELS[role] || role
  }

  function statusText(status) {
    return status === 'disabled' ? '已停用' : '正常'
  }

  function extraText(item) {
    if (item.role === 'student') return item.grade || '—'
    if (item.role === 'teacher') return item.title || '—'
    return '—'
  }

  function formatTime(value) {
    const seconds = Number(value)
    if (!seconds) return '—'
    const date = new Date(seconds * 1000)
    const pad = (number) => String(number).padStart(2, '0')
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
      date.getHours()
    )}:${pad(date.getMinutes())}`
  }

  function isSelf(item) {
    return item.user_id === currentUserId
  }

  function showNotice(message, ok = true) {
    notice.value = message
    noticeOk.value = ok
  }

  async function loadDepartments() {
    try {
      const body = await fetchDepartments()
      if (body && body.code === 0) {
        departments.value = body.data.items
        departmentError.value = ''
      } else {
        departmentError.value = body?.message || '学院列表加载失败，请确认后端已重启'
      }
    } catch (e) {
      departmentError.value = '学院列表加载失败，请检查网络'
    }
  }

  async function load(role = activeRole.value) {
    if (!departments.value.length) loadDepartments()
    loading.value = true
    error.value = ''
    try {
      const res = await fetchAdminUsers(role, 1, PAGE_SIZE)
      if (res.code === 0) {
        items.value = res.data.items
        counts.value = res.data.counts
      } else {
        error.value = res.message || '用户列表加载失败'
      }
    } catch (e) {
      error.value = '用户列表加载失败，请稍后重试'
    } finally {
      loading.value = false
    }
  }

  function switchTab(role) {
    if (role === activeRole.value) return
    activeRole.value = role
    notice.value = ''
    load(role)
  }

  function resetForm(role) {
    form.role = role
    form.username = ''
    form.name = ''
    form.grade = ''
    form.title = ''
    form.department = ''
    form.status = 'normal'
  }

  function openCreate() {
    if (!canCreate.value) return
    if (!departments.value.length) loadDepartments()
    formMode.value = 'create'
    editingUserId.value = ''
    resetForm(activeRole.value === 'visitor' ? 'teacher' : activeRole.value)
    formError.value = ''
    formOpen.value = true
  }

  function openEdit(item) {
    if (item.role === 'admin') return
    if (!departments.value.length) loadDepartments()
    formMode.value = 'edit'
    editingUserId.value = item.user_id
    form.role = item.role
    form.username = item.username
    form.name = item.name || ''
    form.grade = item.grade || ''
    form.title = item.title || ''
    form.department = item.department || ''
    form.status = item.status || 'normal'
    formError.value = ''
    formOpen.value = true
  }

  function closeForm() {
    if (formBusy.value) return
    formOpen.value = false
  }

  function validate() {
    if (formMode.value === 'create' && !USERNAME_RE.test(form.username.trim())) {
      return '账号需为 2–32 位字母、数字、下划线或短横线'
    }
    if (form.role === 'admin' || form.role === 'visitor') return ''
    if (!form.name.trim()) return '请输入姓名'
    return ''
  }

  function buildPayload() {
    if (form.role === 'visitor') return { status: form.status }
    const payload = { name: form.name.trim(), department: form.department.trim() }
    if (form.role === 'student') payload.grade = form.grade.trim()
    if (form.role === 'teacher') payload.title = form.title.trim()
    if (formMode.value === 'create') {
      payload.role = form.role
      payload.username = form.username.trim()
    }
    return payload
  }

  async function submitForm() {
    const problem = validate()
    if (problem) {
      formError.value = problem
      return
    }

    formBusy.value = true
    formError.value = ''
    try {
      const payload = buildPayload()
      const res =
        formMode.value === 'create'
          ? await createAdminUser(payload)
          : await updateAdminUser(editingUserId.value, payload)

      if (res.code !== 0) {
        formError.value = res.message || '保存失败'
        return
      }

      formOpen.value = false
      if (formMode.value === 'create') {
        // 跳到新账号所在类型，才能看到刚建的用户
        activeRole.value = form.role
        await load(form.role)
        showNotice(`已新增${roleLabel(form.role)}账号「${form.username}」，初始密码 123456`)
      } else {
        await load()
        showNotice(`已保存「${form.username}」的信息`)
      }
    } catch (e) {
      formError.value = '网络异常，请稍后重试'
    } finally {
      formBusy.value = false
    }
  }

  function askReset(item) {
    confirmKind.value = 'reset'
    confirmTarget.value = item
    confirmError.value = ''
    confirmOpen.value = true
  }

  function askDelete(item) {
    confirmKind.value = 'delete'
    confirmTarget.value = item
    confirmError.value = ''
    confirmOpen.value = true
  }

  function closeConfirm() {
    if (confirmBusy.value) return
    confirmOpen.value = false
  }

  async function confirmAction() {
    const target = confirmTarget.value
    if (!target) return

    confirmBusy.value = true
    confirmError.value = ''
    try {
      const res =
        confirmKind.value === 'reset'
          ? await resetAdminUserPassword(target.user_id)
          : await deleteAdminUser(target.user_id)

      if (res.code !== 0) {
        confirmError.value = res.message || '操作失败'
        return
      }

      confirmOpen.value = false
      await load()
      if (confirmKind.value === 'reset') {
        showNotice(`已把「${target.username}」的密码重置为 123456`)
      } else {
        showNotice(`已删除账号「${target.username}」`)
      }
    } catch (e) {
      confirmError.value = '网络异常，请稍后重试'
    } finally {
      confirmBusy.value = false
    }
  }

  return {
    ROLE_TABS,
    activeRole,
    activeLabel,
    counts,
    departments,
    departmentError,
    items,
    loading,
    error,
    notice,
    noticeOk,
    canCreate,
    formOpen,
    formMode,
    formBusy,
    formError,
    form,
    confirmOpen,
    confirmBusy,
    confirmError,
    confirmKind,
    confirmText,
    roleLabel,
    statusText,
    extraText,
    formatTime,
    isSelf,
    load,
    switchTab,
    openCreate,
    openEdit,
    closeForm,
    submitForm,
    askReset,
    askDelete,
    closeConfirm,
    confirmAction
  }
}
