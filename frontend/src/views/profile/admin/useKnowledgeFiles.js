// 管理员知识库文件：列表、上传、删除的状态与请求。
// .vue 只负责渲染；接口路径见契约 5.20–5.22。

import { computed, reactive, ref } from 'vue'
import { ensureSession, fetchDepartments, getToken, refreshSession, request } from '../../../api/index'

const PREFIX = '/api/v1/agent/knowledge/files'
const ROLE_OPTIONS = [
  { role: 'admin', label: '管理员' },
  { role: 'teacher', label: '教师' },
  { role: 'student', label: '学生' },
  { role: 'visitor', label: '游客' }
]
const STATUS_LABELS = { pending: '处理中', indexed: '已入库', failed: '失败' }

async function sendUpload(form) {
  const headers = {}
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  const response = await fetch(PREFIX, { method: 'POST', headers, body: form })
  try {
    const body = await response.json()
    if (body && typeof body.code === 'number') return body
    // 路由不存在等情况下后端会返回 {detail: ...}，换成可读提示
    return {
      code: response.status || 5000,
      message: body?.detail || `服务返回 ${response.status}`
    }
  } catch (e) {
    return {
      code: response.status || 5000,
      message: `服务返回 ${response.status}，请确认后端已重启`
    }
  }
}

export function useKnowledgeFiles() {
  const items = ref([])
  const loading = ref(false)
  const uploading = ref(false)
  const retrying = ref('')
  const error = ref('')
  const notice = ref('')
  const noticeOk = ref(false)
  const editing = ref(null)
  const editForm = reactive({
    title: '',
    roles: [],
    department: '',
    versionLabel: '',
    grades: '',
    effectiveFrom: '',
    effectiveTo: '',
    lifecycleStatus: ''
  })
  const savingEdit = ref(false)
  const auditLogs = ref([])
  const auditOpen = ref(false)
  const auditLoading = ref(false)
  const rebuildTask = ref(null)

  const departments = ref([])
  const departmentError = ref('')

  const form = reactive({
    file: null,
    title: '',
    roles: [],
    department: '',
    versionOpen: false,
    groupId: '',
    versionLabel: '',
    grades: '',
    effectiveFrom: '',
    effectiveTo: '',
    replaceMode: 'parallel',
    replaceDocId: ''
  })

  const groups = ref([])
  const summaryDetail = ref(null)
  const truncatedNotice = reactive({ pending: false, message: '' })

  const totalChunks = computed(() =>
    items.value.reduce((sum, item) => sum + (item.chunk_count || 0), 0)
  )

  function setNotice(message, okMessage = true) {
    notice.value = message
    noticeOk.value = okMessage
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

  async function load() {
    if (!departments.value.length) loadDepartments()
    loading.value = true
    error.value = ''
    try {
      const body = await request('/agent/knowledge/files')
      if (body.code === 0) {
        items.value = body.data.items
        if (!groups.value.length) loadGroups()
      } else {
        error.value = body.message || '加载失败'
      }
    } catch (e) {
      error.value = '网络异常，稍后重试'
    } finally {
      loading.value = false
    }
  }

  function chooseFile(event) {
    const file = event.target.files && event.target.files[0]
    form.file = file || null
    if (file && !form.title) {
      form.title = file.name.replace(/\.[^.]+$/, '')
    }
  }

  function toggleRole(role) {
    const index = form.roles.indexOf(role)
    if (index >= 0) {
      form.roles.splice(index, 1)
    } else {
      form.roles.push(role)
    }
  }

  async function submit() {
    if (!form.file) {
      setNotice('先选择要上传的文件', false)
      return
    }
    uploading.value = true
    error.value = ''
    try {
      await ensureSession()
      const data = new FormData()
      data.append('file', form.file)
      data.append('title', form.title.trim())
      data.append('roles', form.roles.join(','))
      data.append('department', form.department)
      if (form.versionOpen) {
        data.append('group_id', form.groupId ? form.groupId.trim() : '')
        data.append('version_label', form.versionLabel.trim())
        data.append('grades', form.grades.trim())
        data.append('effective_from', form.effectiveFrom)
        data.append('effective_to', form.effectiveTo)
        data.append('replace_mode', form.replaceMode)
        if (form.replaceMode === 'overwrite') {
          data.append('replace_doc_id', form.replaceDocId)
        }
      }
      let body = await sendUpload(data)
      if (body.code === 1002 && (await refreshSession())) {
        body = await sendUpload(data)
      }
      if (body.code !== 0) {
        if (body.code === 1001 && String(body.message || '').includes('超过上限')) {
          truncatedNotice.pending = true
          truncatedNotice.message = body.message
          setNotice(body.message, false)
          return
        }
        setNotice(body.message || '上传失败', false)
        return
      }
      const summary = body.data.ingest_summary || {}
      const warnings = summary.warnings || []
      summaryDetail.value = summary
      if (body.data.skipped) {
        setNotice(`已跳过：${body.data.message || '相同内容已在知识库中'}`)
      } else {
        const ratio =
          summary.retain_ratio != null
            ? `，保留率 ${(summary.retain_ratio * 100).toFixed(0)}%`
            : ''
        setNotice(
          `已入库：${body.data.chunks} 个块${ratio}${warnings.length ? `，${warnings.length} 条告警` : ''}`,
          warnings.length === 0
        )
      }
      resetForm()
      await load()
      await loadGroups()
    } catch (e) {
      setNotice('网络异常，稍后重试', false)
    } finally {
      uploading.value = false
    }
  }

  function resetForm() {
    form.file = null
    form.title = ''
    form.roles = []
    form.department = ''
    form.groupId = ''
    form.versionLabel = ''
    form.grades = ''
    form.effectiveFrom = ''
    form.effectiveTo = ''
    form.replaceMode = 'parallel'
    form.replaceDocId = ''
  }

  async function confirmTruncate() {
    truncatedNotice.pending = false
    uploading.value = true
    try {
      const data = new FormData()
      data.append('file', form.file)
      data.append('title', form.title.trim())
      data.append('roles', form.roles.join(','))
      data.append('department', form.department)
      data.append('allow_truncate', 'true')
      const body = await sendUpload(data)
      if (body.code === 0) {
        setNotice(`已截断入库：${body.data.chunks} 个块`, false)
        summaryDetail.value = body.data.ingest_summary || null
        resetForm()
        await load()
      } else {
        setNotice(body.message || '上传失败', false)
      }
    } finally {
      uploading.value = false
    }
  }

  async function loadGroups() {
    try {
      const body = await request('/agent/knowledge/groups')
      if (body.code === 0) groups.value = body.data.items
    } catch (e) {
      // 版本时间线是辅助信息，失败不打断主流程
    }
  }

  const groupOptions = computed(() => {
    const seen = new Map()
    for (const group of groups.value) {
      if (!group.doc_group_id) continue
      seen.set(group.doc_group_id, group.title || group.doc_group_id)
    }
    return [...seen.entries()].map(([doc_group_id, title]) => ({ doc_group_id, title }))
  })

  function versionText(item) {
    const version = item.version || {}
    const parts = []
    if (version.version_label) parts.push(version.version_label)
    if ((version.applicable_grades || []).length) {
      parts.push(version.applicable_grades.map((g) => `${g}级`).join('、'))
    }
    if (version.effective_from || version.effective_to) {
      parts.push(`${version.effective_from || '不限'}~${version.effective_to || '至今'}`)
    }
    return parts.join(' / ')
  }

  function statusLabel(status) {
    return { published: '现行', archived: '归档', deprecated: '废止' }[status] || status || ''
  }

  function summaryText(item) {
    const summary = item.ingest_summary || {}
    if (summary.retain_ratio == null) return ''
    return `保留率 ${(summary.retain_ratio * 100).toFixed(0)}%`
  }

  function warningsText(item) {
    const warnings = (item.ingest_summary || {}).warnings || []
    return warnings.join('；')
  }

  async function remove(docId) {
    const body = await request(`/agent/knowledge/files/${encodeURIComponent(docId)}`, {
      method: 'DELETE'
    })
    if (body.code === 0) {
      setNotice('已删除')
      await load()
    } else {
      setNotice(body.message || '删除失败', false)
    }
  }

  async function retry(docId) {
    retrying.value = docId
    try {
      const body = await request(`/agent/knowledge/files/${encodeURIComponent(docId)}/retry`, {
        method: 'POST'
      })
      if (body.code === 0) {
        setNotice(body.data?.skipped ? '文件已经入库，无需重试' : `重试成功：${body.data.chunks} 个块`)
        await load()
      } else {
        setNotice(body.message || '重试失败', false)
      }
    } catch (e) {
      setNotice('网络异常，稍后重试', false)
    } finally {
      retrying.value = ''
    }
  }

  function startEdit(item) {
    editing.value = item.doc_id
    editForm.title = item.title
    editForm.roles = [...(item.roles || [])]
    editForm.department = item.department_name || ''
    const version = item.version || {}
    editForm.versionLabel = version.version_label || ''
    editForm.grades = (version.applicable_grades || []).join(',')
    editForm.effectiveFrom = version.effective_from || ''
    editForm.effectiveTo = version.effective_to || ''
    editForm.lifecycleStatus = version.lifecycle_status || ''
  }

  function cancelEdit() {
    editing.value = null
  }

  function toggleEditRole(role) {
    const index = editForm.roles.indexOf(role)
    if (index >= 0) editForm.roles.splice(index, 1)
    else editForm.roles.push(role)
  }

  async function saveEdit(docId) {
    savingEdit.value = true
    try {
      const body = await request(`/agent/knowledge/files/${encodeURIComponent(docId)}`, {
        method: 'PATCH',
        body: JSON.stringify({
          title: editForm.title.trim(),
          roles: editForm.roles,
          department: editForm.department,
          version_label: editForm.versionLabel,
          applicable_grades: editForm.grades,
          effective_from: editForm.effectiveFrom,
          effective_to: editForm.effectiveTo,
          lifecycle_status: editForm.lifecycleStatus || undefined
        })
      })
      if (body.code === 0) {
        setNotice('可见范围已更新')
        editing.value = null
        await load()
      } else {
        setNotice(body.message || '更新失败', false)
      }
    } catch (e) {
      setNotice('网络异常，稍后重试', false)
    } finally {
      savingEdit.value = false
    }
  }

  async function toggleAudit() {
    auditOpen.value = !auditOpen.value
    if (!auditOpen.value) return
    auditLoading.value = true
    try {
      const body = await request('/agent/knowledge/audit')
      if (body.code === 0) auditLogs.value = body.data.items
      else setNotice(body.message || '审计日志加载失败', false)
    } catch (e) {
      setNotice('审计日志加载失败', false)
    } finally {
      auditLoading.value = false
    }
  }

  async function rebuild() {
    try {
      const body = await request('/agent/knowledge/rebuild', { method: 'POST' })
      if (body.code !== 0) {
        setNotice(body.message || '重建启动失败', false)
        return
      }
      rebuildTask.value = body.data
      setNotice('重建任务已启动')
      pollRebuild(body.data.task_id)
    } catch (e) {
      setNotice('重建启动失败', false)
    }
  }

  function pollRebuild(taskId) {
    setTimeout(async () => {
      try {
        const body = await request(`/agent/knowledge/rebuild/${encodeURIComponent(taskId)}`)
        if (body.code !== 0) return
        rebuildTask.value = body.data
        if (body.data.status === 'running') {
          pollRebuild(taskId)
        } else if (body.data.status === 'done') {
          setNotice(`重建完成：${body.data.result?.chunks || 0} 个块`)
          await load()
        } else {
          setNotice(body.data.error || '重建失败', false)
        }
      } catch (e) {
        setNotice('重建状态查询失败', false)
      }
    }, 1000)
  }

  function statusText(status) {
    return STATUS_LABELS[status] || status
  }

  function rolesText(roles) {
    if (!roles || roles.length === 0) return '所有登录用户'
    return roles.map((role) => ROLE_OPTIONS.find((item) => item.role === role)?.label || role).join('、')
  }

  function formatSize(size) {
    if (!size) return '-'
    if (size < 1024) return `${size} B`
    if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
    return `${(size / 1024 / 1024).toFixed(1)} MB`
  }

  function formatTime(value) {
    if (!value) return '-'
    return new Date(value * 1000).toLocaleString('zh-CN', { hour12: false })
  }

  return {
    ROLE_OPTIONS,
    departments,
    departmentError,
    items,
    loading,
    uploading,
    retrying,
    error,
    notice,
    noticeOk,
    editing,
    editForm,
    savingEdit,
    auditLogs,
    auditOpen,
    auditLoading,
    rebuildTask,
    form,
    groups,
    groupOptions,
    summaryDetail,
    truncatedNotice,
    totalChunks,
    load,
    confirmTruncate,
    loadGroups,
    versionText,
    statusLabel,
    summaryText,
    warningsText,
    chooseFile,
    toggleRole,
    submit,
    remove,
    retry,
    startEdit,
    cancelEdit,
    toggleEditRole,
    saveEdit,
    toggleAudit,
    rebuild,
    statusText,
    rolesText,
    formatSize,
    formatTime
  }
}
