<script setup>
// 个人空间：展示账号信息；修改头像和密码放在「修改个人信息」弹窗里。
// 每次进入都重新取 /auth/me，避免换账号后显示旧数据。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  changePassword,
  ensureSession,
  fetchAvatarUrl,
  fetchMe,
  exportMyTimetable,
  fetchMyCourses,
  fetchMyTimetable,
  uploadAvatar
} from '../../api/index'
// 「我的文件」复用 Agent 模块已有的接口封装，避免重复实现下载/删除
import { deleteFile, downloadFile, fetchFiles } from '../agent/js/api'
// 管理员专用的用户管理面板
import AdminUsersPanel from './admin/AdminUsersPanel.vue'
// 管理员专用的知识库文件管理面板
import KnowledgeFilesPanel from './admin/KnowledgeFilesPanel.vue'
// 当前用户自己的跨会话长期记忆；与后台会话记忆管理分开。
import UserMemoriesPanel from './UserMemoriesPanel.vue'
// 界面动作：Agent 能带用户到修改密码、课表、文件等位置（见 docs/办公Agent组/界面动作开发文档.md）
import { registerPage } from '../agent/ui/registry'
// 数据变更通知：助手侧选课 / 退课 / 排课完成后，就地重拉课表，不必刷新整页
import { onScheduleChanged } from '../agent/ui/dataSync'

const router = useRouter()

const user = ref(null)
const loading = ref(true)
const failed = ref(false)

// 头像：从 /auth/avatar/me 取，没上传过时后端回退角色默认图
const avatarSrc = ref('')
const avatarFailed = ref(false)
const avatarInput = ref(null)
const avatarMsg = ref('')
const avatarBusy = ref(false)
const showAvatarImage = computed(() => !!avatarSrc.value && !avatarFailed.value)

const ROLE_LABELS = { admin: '管理员', teacher: '教师', student: '学生', visitor: '游客' }
const roleLabel = computed(() => ROLE_LABELS[user.value?.role] || '未知')

// 游客的账号就是手机号，显示时打码中间四位
// 大字显示姓名（来自学生 / 教师档案）；没有档案时退回账号
const displayName = computed(() => {
  const profileName = user.value?.profile?.name
  if (profileName) return profileName
  const name = user.value?.username || ''
  if (user.value?.role === 'visitor' && /^\d{11}$/.test(name)) {
    return `${name.slice(0, 3)}****${name.slice(7)}`
  }
  return name
})

// 副行里展示的账号：游客手机号打码，其余原样
const accountLabel = computed(() => {
  const name = user.value?.username || ''
  if (user.value?.role === 'visitor' && /^\d{11}$/.test(name)) {
    return `${name.slice(0, 3)}****${name.slice(7)}`
  }
  return name
})

// 档案里的补充信息：学院的、年级/职称
const profileExtras = computed(() => {
  const profile = user.value?.profile || {}
  return [profile.grade, profile.title, profile.department].filter(Boolean)
})

const avatarText = computed(() => (displayName.value || '我').slice(0, 1).toUpperCase())

// 文档功能对教师 / 学生开放，游客没有文档能力；管理员不使用「我的文件」
const canSeeFiles = computed(
  () => !!user.value && user.value.role !== 'visitor' && user.value.role !== 'admin'
)

// 「我的会话」聚合入口管理员不用
const canSeeSessions = computed(() => !!user.value && user.value.role !== 'admin')

// 管理员才显示下方的用户管理面板
const isAdmin = computed(() => user.value?.role === 'admin')

// 我的课表：只有学生账号有
const isStudent = computed(() => user.value?.role === 'student')
const timetableOpen = ref(false)
const timetable = ref(null)
const timetableLoading = ref(false)
const timetableError = ref('')

// 课表 / 课程 / 文件 / 修改信息四个弹窗互斥：同一时间只开一个。
// 助手一句话里连做两件事（"改密码，再看课表"）时，后开的会关掉前一个，
// 不会两个遮罩叠在一起。
function closeAllModals() {
  timetableOpen.value = false
  coursesOpen.value = false
  filesOpen.value = false
  editorOpen.value = false
}

// 周一到周五固定五列；节次行按实际数据延伸到最大结束节次
const timetableColumns = [
  { weekday: 1, label: '周一' },
  { weekday: 2, label: '周二' },
  { weekday: 3, label: '周三' },
  { weekday: 4, label: '周四' },
  { weekday: 5, label: '周五' }
]

const timetableRows = computed(() => {
  const days = timetable.value?.days || []
  const maxEnd = days.reduce(
    (max, day) => Math.max(max, ...day.items.map((item) => Number(item.end_period) || 0)),
    8
  )
  const rows = []
  for (let start = 1; start <= maxEnd; start += 2) {
    rows.push({ start, end: Math.min(start + 1, maxEnd) })
  }
  return rows
})

// 某天某节次格子里的课；同一格只放一门（选课时已保证不冲突）
function cellOf(weekday, row) {
  const day = timetable.value?.days.find((item) => item.weekday === weekday)
  if (!day) return null
  return day.items.find(
    (item) => Number(item.start_period) === row.start || Number(item.start_period) === row.end
  ) || day.items.find(
    (item) => Number(item.start_period) <= row.end && row.start <= Number(item.end_period)
  ) || null
}

// 助手侧执行了选课 / 退课 / 排课：课表与「我的课程」的数据已变。
// 不必刷新整页；弹窗开过或正开着时原地重拉，没打开过的等用户点开时再取。
let stopScheduleSync = null

// 请求序号：并发时只认最后一次请求的结果，避免旧响应把新数据覆盖回去
let timetableSeq = 0

async function loadTimetable({ keepExisting = false } = {}) {
  const seq = ++timetableSeq
  timetableLoading.value = true
  timetableError.value = ''
  // 已有数据时保留旧画面，避免每次点开弹窗都闪一下「加载中」
  if (!keepExisting) timetable.value = null
  try {
    const res = await fetchMyTimetable()
    if (seq !== timetableSeq) return
    if (res.code === 0) timetable.value = res.data
    else timetableError.value = res.message || '课表加载失败'
  } catch (e) {
    if (seq !== timetableSeq) return
    timetableError.value = '课表加载失败，请稍后重试'
  } finally {
    if (seq === timetableSeq) timetableLoading.value = false
  }
}

// 导出：直接下载 xlsx；名下有课才会生成文件，空课表由后端拦下并给出原因
const timetableExporting = ref(false)
const coursesExporting = ref(false)

async function handleExportTimetable() {
  if (timetableExporting.value) return
  timetableExporting.value = true
  timetableError.value = ''
  try {
    const res = await exportMyTimetable()
    if (res.code !== 0) timetableError.value = res.message || '导出失败，请稍后再试'
  } catch (e) {
    timetableError.value = '导出失败，请稍后再试'
  } finally {
    timetableExporting.value = false
  }
}

async function handleExportCourses() {
  if (coursesExporting.value) return
  coursesExporting.value = true
  teachingError.value = ''
  try {
    const res = await exportMyTimetable()
    if (res.code !== 0) teachingError.value = res.message || '导出失败，请稍后再试'
  } catch (e) {
    teachingError.value = '导出失败，请稍后再试'
  } finally {
    coursesExporting.value = false
  }
}

// 每次打开都重新拉一次：选课 / 退课可能在助手侧刚发生，缓存下来的旧课表会误导用户
function openTimetable() {
  closeAllModals()
  timetableOpen.value = true
  return loadTimetable({ keepExisting: !!timetable.value })
}

// 收到数据变更通知时刷新：弹窗此前打开过（有缓存）或正在打开才重拉；
// 没打开过的不预取，等用户点开时自然会取最新数据。
function refreshTimetable() {
  if (!timetableOpen.value && !timetable.value) return
  loadTimetable({ keepExisting: true })
}

// 我的课程：只有教师账号有；按登录工号查关联到自己的课程
const isTeacher = computed(() => user.value?.role === 'teacher')
const coursesOpen = ref(false)
const teaching = ref(null)
const teachingLoading = ref(false)
const teachingError = ref('')

async function openTeaching() {
  closeAllModals()
  coursesOpen.value = true
  return loadTeaching({ keepExisting: !!teaching.value })
}

let teachingSeq = 0

async function loadTeaching({ keepExisting = false } = {}) {
  const seq = ++teachingSeq
  teachingLoading.value = true
  teachingError.value = ''
  if (!keepExisting) teaching.value = null
  try {
    const res = await fetchMyCourses()
    if (seq !== teachingSeq) return
    if (res.code === 0) teaching.value = res.data
    else teachingError.value = res.message || '课程加载失败'
  } catch (e) {
    if (seq !== teachingSeq) return
    teachingError.value = '课程加载失败，请稍后重试'
  } finally {
    if (seq === teachingSeq) teachingLoading.value = false
  }
}

// 排课 / 导入学生等写操作后刷新：弹窗开过或正开着才重拉，未打开的不预取
function refreshTeaching() {
  if (!coursesOpen.value && !teaching.value) return
  loadTeaching({ keepExisting: true })
}

// 我的课程也按周视图展示：把各门课的排课时段摊平，和「我的课表」一致
const teachingEntries = computed(() => {
  const items = teaching.value?.items || []
  return items.flatMap((course) =>
    (course.entries || []).map((entry) => ({
      ...entry,
      course_id: course.course_id,
      course_name: course.name
    }))
  )
})

// 节次行按实际数据延伸到最大结束节次，默认到第 8 节
const teachingRows = computed(() => {
  const maxEnd = teachingEntries.value.reduce(
    (max, entry) => Math.max(max, Number(entry.end_period) || 0),
    8
  )
  const rows = []
  for (let start = 1; start <= maxEnd; start += 2) {
    rows.push({ start, end: Math.min(start + 1, maxEnd) })
  }
  return rows
})

// 窄屏按天列出
const teachingDays = computed(() => {
  const days = {}
  for (const entry of teachingEntries.value) {
    if (!days[entry.weekday]) days[entry.weekday] = []
    days[entry.weekday].push(entry)
  }
  return Object.keys(days)
    .map(Number)
    .sort((a, b) => a - b)
    .map((weekday) => ({
      weekday,
      weekday_name: days[weekday][0].weekday_name,
      items: days[weekday].sort((a, b) => a.start_period - b.start_period)
    }))
})

// 有课程但还没排课的，单独列出来，避免在周视图里“消失”
const teachingUnscheduled = computed(() =>
  (teaching.value?.items || []).filter((course) => !(course.entries || []).length)
)

// 同一格可能有多门课（数据异常或历史冲突时），全部返回
function teachingCells(weekday, row) {
  return teachingEntries.value.filter(
    (entry) =>
      entry.weekday === weekday &&
      Number(entry.start_period) <= row.end &&
      row.start <= Number(entry.end_period)
  )
}

// 只有真的出现同格多门课时才提示冲突
const teachingHasClash = computed(() =>
  [1, 2, 3, 4, 5].some((weekday) =>
    teachingRows.value.some((row) => teachingCells(weekday, row).length > 1)
  )
)

// 我的文件：与聊天面板同源，只列最近 20 个（后端会清理更早的）
const filesOpen = ref(false)
const files = ref([])
const filesLoading = ref(false)
const filesError = ref('')
const deletingFileId = ref('')

function sizeText(bytes) {
  const size = Number(bytes) || 0
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

async function openFiles() {
  closeAllModals()
  filesOpen.value = true
  await loadFiles()
}

async function loadFiles() {
  filesLoading.value = true
  filesError.value = ''
  try {
    const res = await fetchFiles(20)
    if (res.code === 0) files.value = res.data.items
    else filesError.value = res.message || '文件加载失败'
  } catch (e) {
    filesError.value = '文件加载失败，请稍后重试'
  } finally {
    filesLoading.value = false
  }
}

async function handleDownload(file) {
  const ok = await downloadFile(file.file_id, file.original_name)
  if (!ok) filesError.value = '下载失败，请稍后重试'
}

async function handleDeleteFile(file) {
  deletingFileId.value = file.file_id
  try {
    const res = await deleteFile(file.file_id)
    if (res.code === 0) {
      files.value = files.value.filter((item) => item.file_id !== file.file_id)
    } else {
      filesError.value = res.message || '删除失败'
    }
  } catch (e) {
    filesError.value = '删除失败，请稍后重试'
  } finally {
    deletingFileId.value = ''
  }
}

// 修改个人信息弹窗
const editorOpen = ref(false)
const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const pwdMsg = ref('')
const pwdOk = ref(false)
const pwdBusy = ref(false)

function openEditor() {
  closeAllModals()
  avatarMsg.value = ''
  pwdMsg.value = ''
  pwdOk.value = false
  oldPassword.value = ''
  newPassword.value = ''
  confirmPassword.value = ''
  editorOpen.value = true
}

function closeEditor() {
  editorOpen.value = false
}

async function loadAvatar() {
  const url = await fetchAvatarUrl()
  if (avatarSrc.value) URL.revokeObjectURL(avatarSrc.value)
  avatarSrc.value = url || ''
  avatarFailed.value = false
}

function pickAvatar() {
  avatarInput.value?.click()
}

async function handleAvatarChange(event) {
  const file = event.target.files?.[0]
  event.target.value = '' // 允许连续选同一个文件
  if (!file) return

  avatarMsg.value = ''
  avatarBusy.value = true
  try {
    const res = await uploadAvatar(file)
    if (res.code === 0) {
      await loadAvatar()
      // 通知顶栏同步刷新
      window.dispatchEvent(new CustomEvent('avatar-updated'))
      avatarMsg.value = '头像已更新'
    } else {
      avatarMsg.value = res.message || '上传失败'
    }
  } catch (e) {
    avatarMsg.value = '上传失败，请稍后重试'
  } finally {
    avatarBusy.value = false
  }
}

async function submitPassword() {
  pwdMsg.value = ''
  pwdOk.value = false

  if (!oldPassword.value) {
    pwdMsg.value = '请输入原密码'
    return
  }
  if (newPassword.value.length < 6) {
    pwdMsg.value = '新密码至少 6 位'
    return
  }
  if (newPassword.value !== confirmPassword.value) {
    pwdMsg.value = '两次输入的新密码不一致'
    return
  }

  pwdBusy.value = true
  try {
    const res = await changePassword(oldPassword.value, newPassword.value)
    if (res.code === 0) {
      pwdOk.value = true
      pwdMsg.value = '密码已修改，下次登录请使用新密码'
      oldPassword.value = ''
      newPassword.value = ''
      confirmPassword.value = ''
    } else {
      pwdMsg.value = res.message || '修改失败'
    }
  } catch (e) {
    pwdMsg.value = '网络异常，请稍后重试'
  } finally {
    pwdBusy.value = false
  }
}

// 界面动作登记：Agent 的"打开器"表。卸载时注销，避免离开页面后还被调用
let unregister = null
// 卸载标记：onMounted 里有 await，组件可能在 await 期间就被卸载，
// 这之后再挂监听器就永远没人解绑了
let disposed = false

onMounted(async () => {
  try {
    if (!(await ensureSession())) {
      failed.value = true
      return
    }
    const res = await fetchMe()
    if (res.code === 0) {
      user.value = res.data
      await loadAvatar()
    } else {
      failed.value = true
    }
  } catch (e) {
    failed.value = true
  } finally {
    loading.value = false
  }
  // await 期间组件已被卸载：注册表与监听器都没人解绑，直接不挂
  if (disposed) return
  // 数据加载完才登记：Agent 的执行器会等这一步，顺带等到了 fetchMe 返回、弹窗入口渲染出来
  unregister = registerPage('profile', {
    openers: {
      editor: openEditor,
      timetable: openTimetable,
      teaching: openTeaching,
      files: openFiles
    },
    // 密码框里已有输入时不让 Agent 把页面跳走（跳走就丢了）
    isBusy: () =>
      editorOpen.value && !!(oldPassword.value || newPassword.value || confirmPassword.value)
  })
  // 助手侧写操作完成后的实时联动；角色已确定，按学生 / 教师分别刷新对应视图
  stopScheduleSync = onScheduleChanged(() => {
    if (isStudent.value) refreshTimetable()
    if (isTeacher.value) refreshTeaching()
  })
})

onBeforeUnmount(() => {
  disposed = true
  stopScheduleSync?.()
  if (avatarSrc.value) URL.revokeObjectURL(avatarSrc.value)
  unregister?.()
})
</script>

<template>
  <div class="profile-page">
    <div class="profile-inner">
      <header class="page-head">
        <h1>个人空间</h1>
        <p>PERSONAL SPACE</p>
      </header>

      <div v-if="loading" class="state-card">加载中…</div>
      <div v-else-if="failed" class="state-card">账号信息加载失败，请刷新重试</div>

      <template v-else>
        <!-- 英雄区：头像 + 账号 + 角色 -->
        <section class="hero">
          <img
            v-if="showAvatarImage"
            class="hero-avatar"
            :src="avatarSrc"
            alt=""
            @error="avatarFailed = true"
          />
          <span v-else class="hero-avatar fallback">{{ avatarText }}</span>

          <div class="hero-main">
            <h2>{{ displayName }}</h2>
            <div class="hero-meta">
              <span class="role-tag">{{ roleLabel }}</span>
              <span class="meta-item">账号 {{ accountLabel }}</span>
              <span class="meta-sep">·</span>
              <span class="meta-item">用户 ID {{ user.user_id }}</span>
              <template v-for="extra in profileExtras" :key="extra">
                <span class="meta-sep">·</span>
                <span class="meta-item">{{ extra }}</span>
              </template>
            </div>
          </div>

          <div class="hero-actions">
            <button class="ghost" @click="openEditor">修改个人信息</button>
          </div>
        </section>

        <!-- 后续功能入口：文档与课表按角色显示 -->
        <div v-if="!isAdmin" class="tile-grid">
          <article v-if="canSeeFiles" class="tile">
            <h3>我的文件</h3>
            <p>上传与生成的文档</p>
            <button class="tile-action" @click="openFiles">查看文件 →</button>
          </article>
          <article v-if="isStudent" class="tile">
            <h3>我的课表</h3>
            <p>选课结果与每周上课安排</p>
            <button class="tile-action" @click="openTimetable">查看课表 →</button>
          </article>
          <article v-if="isTeacher" class="tile">
            <h3>我的课程</h3>
            <p>我任教的课程与上课安排</p>
            <button class="tile-action" @click="openTeaching">查看课程 →</button>
          </article>
          <article v-if="canSeeSessions" class="tile">
            <h3>我的会话</h3>
            <p>办公助手的历史对话</p>
            <span class="soon">即将上线</span>
          </article>
        </div>

        <!-- 所有登录用户都可查看、删除自己的跨会话长期记忆 -->
        <UserMemoriesPanel data-agent-target="profile.memories" />

        <!-- 管理员：按类型管理全部账号 -->
        <AdminUsersPanel v-if="isAdmin" :current-user-id="user.user_id" data-agent-target="profile.admin_users" />

        <!-- 管理员：上传 / 删除知识库文件 -->
        <KnowledgeFilesPanel v-if="isAdmin" data-agent-target="profile.knowledge_files" />
      </template>
    </div>

    <!-- 我的课表弹窗 -->
    <div v-if="timetableOpen" class="modal-mask" @click.self="timetableOpen = false">
      <div class="modal timetable-modal" data-agent-target="profile.timetable">
        <header class="modal-head">
          <h3>我的课表</h3>
          <div class="modal-head-actions">
            <button
              class="tt-export"
              :disabled="timetableExporting || !timetable || timetable.days.length === 0"
              @click="handleExportTimetable"
            >{{ timetableExporting ? '导出中…' : '导出 Excel' }}</button>
            <button class="modal-close" @click="timetableOpen = false">✕</button>
          </div>
        </header>

        <div v-if="timetableLoading" class="tt-state">加载中…</div>
        <div v-else-if="timetableError" class="tt-state">{{ timetableError }}</div>

        <template v-else-if="timetable">
          <div class="tt-meta">
            <span>{{ timetable.student.department }}</span>
            <span>已选学分 {{ timetable.total_credits }} / {{ timetable.credit_cap }}</span>
          </div>

          <div v-if="timetable.days.length === 0" class="tt-state">
            还没有选课，可以在 AI 助手里说“我想选某某课”
          </div>

          <div v-else class="tt-scroll">
            <table class="tt-table">
              <thead>
                <tr>
                  <th class="tt-period">节次</th>
                  <th v-for="day in timetableColumns" :key="day.weekday">{{ day.label }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in timetableRows" :key="row.start">
                  <td class="tt-period">{{ row.start }}-{{ row.end }}</td>
                  <td v-for="day in timetableColumns" :key="day.weekday">
                    <div v-if="cellOf(day.weekday, row)" class="tt-cell">
                      <span class="tt-course">{{ cellOf(day.weekday, row).course_name }}</span>
                      <span class="tt-room">{{ cellOf(day.weekday, row).room }}</span>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- 窄屏改用按天列出，避免表格横向滚动 -->
          <ul v-if="timetable.days.length" class="tt-list">
            <li v-for="day in timetable.days" :key="day.weekday">
              <span class="tt-list-day">{{ day.weekday_name }}</span>
              <div class="tt-list-items">
                <div v-for="item in day.items" :key="item.entry_id" class="tt-list-item">
                  第{{ item.start_period }}-{{ item.end_period }}节 · {{ item.course_name }} · {{ item.room }}
                </div>
              </div>
            </li>
          </ul>

          <p v-if="timetable.days.length" class="tt-foot">
            课程由 AI 助手协助选课，冲突与满员会在选课时提示
          </p>
        </template>
      </div>
    </div>

    <!-- 我的课程弹窗（教师）：按周视图展示，与「我的课表」一致 -->
    <div v-if="coursesOpen" class="modal-mask" @click.self="coursesOpen = false">
      <div class="modal timetable-modal" data-agent-target="profile.teaching">
        <header class="modal-head">
          <h3>我的课程</h3>
          <div class="modal-head-actions">
            <button
              class="tt-export"
              :disabled="coursesExporting || !teaching || teachingEntries.length === 0"
              @click="handleExportCourses"
            >{{ coursesExporting ? '导出中…' : '导出 Excel' }}</button>
            <button class="modal-close" @click="coursesOpen = false">✕</button>
          </div>
        </header>

        <div v-if="teachingLoading" class="tt-state">加载中…</div>
        <div v-else-if="teachingError" class="tt-state">{{ teachingError }}</div>

        <template v-else-if="teaching">
          <div class="tt-meta">
            <span>
              {{ teaching.teacher.name }}
              <template v-if="teaching.teacher.title"> · {{ teaching.teacher.title }}</template>
              <template v-if="teaching.teacher.department"> · {{ teaching.teacher.department }}</template>
            </span>
            <span>共 {{ teaching.total }} 门课</span>
          </div>

          <div v-if="teachingEntries.length === 0" class="tt-state">
            还没有排课，周视图里暂无上课时段
          </div>

          <div v-else class="tt-scroll">
            <table class="tt-table">
              <thead>
                <tr>
                  <th class="tt-period">节次</th>
                  <th v-for="day in timetableColumns" :key="day.weekday">{{ day.label }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in teachingRows" :key="row.start">
                  <td class="tt-period">{{ row.start }}-{{ row.end }}</td>
                  <td v-for="day in timetableColumns" :key="day.weekday">
                    <div
                      v-for="entry in teachingCells(day.weekday, row)"
                      :key="`${entry.course_id}-${entry.weekday}-${entry.start_period}`"
                      class="tt-cell"
                      :class="{ 'tt-clash': teachingCells(day.weekday, row).length > 1 }"
                    >
                      <span class="tt-course">{{ entry.course_name }}</span>
                      <span class="tt-room">{{ entry.room }}</span>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- 窄屏改用按天列出，避免表格横向滚动 -->
          <ul v-if="teachingDays.length" class="tt-list">
            <li v-for="day in teachingDays" :key="day.weekday">
              <span class="tt-list-day">{{ day.weekday_name }}</span>
              <div class="tt-list-items">
                <div
                  v-for="entry in day.items"
                  :key="`${entry.course_id}-${entry.start_period}`"
                  class="tt-list-item"
                >
                  第{{ entry.start_period }}-{{ entry.end_period }}节 · {{ entry.course_name }} ·
                  {{ entry.room }}
                </div>
              </div>
            </li>
          </ul>

          <p v-if="teachingUnscheduled.length" class="tt-foot">
            未排课：{{ teachingUnscheduled.map((course) => course.name).join('、') }}
          </p>
          <p v-if="teachingHasClash" class="tt-foot">
            同一格出现多门课，说明存在排课冲突
          </p>
        </template>
      </div>
    </div>

    <!-- 我的文件弹窗 -->
    <div v-if="filesOpen" class="modal-mask" @click.self="filesOpen = false">
      <div class="modal files-modal" data-agent-target="profile.files">
        <header class="modal-head">
          <h3>我的文件</h3>
          <button class="modal-close" @click="filesOpen = false">✕</button>
        </header>

        <div v-if="filesLoading" class="tt-state">加载中…</div>
        <div v-else-if="filesError && files.length === 0" class="tt-state">{{ filesError }}</div>

        <template v-else>
          <div class="tt-meta">
            <span>共 {{ files.length }} 个</span>
            <span>只保留最近 20 个，更早的会自动清理</span>
          </div>

          <div v-if="files.length === 0" class="tt-state">
            还没有文档，可以去 AI 助手上传或在对话里生成
          </div>

          <ul v-else class="file-list">
            <li v-for="file in files" :key="file.file_id" class="file-row">
              <div class="file-main">
                <span class="file-name">{{ file.original_name }}</span>
                <span class="file-sub">
                  {{ (file.ext || '').toUpperCase() }} · {{ sizeText(file.size) }}
                  <template v-if="file.session_title"> · 来自「{{ file.session_title }}」</template>
                </span>
              </div>
              <div class="file-buttons">
                <button title="下载" @click="handleDownload(file)">↓</button>
                <button
                  class="danger"
                  title="删除"
                  :disabled="deletingFileId === file.file_id"
                  @click="handleDeleteFile(file)"
                >✕</button>
              </div>
            </li>
          </ul>

          <p v-if="filesError && files.length" class="msg">{{ filesError }}</p>
        </template>
      </div>
    </div>

    <!-- 修改个人信息弹窗 -->
    <div v-if="editorOpen" class="modal-mask" @click.self="closeEditor">
      <div class="modal">
        <header class="modal-head">
          <h3>修改个人信息</h3>
          <button class="modal-close" @click="closeEditor">✕</button>
        </header>

        <section class="block" data-agent-target="profile.avatar">
          <h4>头像</h4>
          <div class="avatar-row">
            <img
              v-if="showAvatarImage"
              class="modal-avatar"
              :src="avatarSrc"
              alt=""
              @error="avatarFailed = true"
            />
            <span v-else class="modal-avatar fallback">{{ avatarText }}</span>

            <div class="avatar-side">
              <button class="ghost" :disabled="avatarBusy" @click="pickAvatar">
                {{ avatarBusy ? '上传中…' : '更换头像' }}
              </button>
              <span class="hint">支持 jpg / png / webp，不超过 2 MB</span>
              <span v-if="avatarMsg" class="msg ok">{{ avatarMsg }}</span>
            </div>
          </div>
          <input
            ref="avatarInput"
            class="hidden-file"
            type="file"
            accept=".jpg,.jpeg,.png,.webp"
            @change="handleAvatarChange"
          />
        </section>

        <section class="block" data-agent-target="profile.password">
          <h4>密码</h4>
          <div class="pwd-grid">
            <input v-model="oldPassword" type="password" placeholder="原密码" autocomplete="current-password" />
            <input v-model="newPassword" type="password" placeholder="新密码（至少 6 位）" autocomplete="new-password" />
            <input v-model="confirmPassword" type="password" placeholder="确认新密码" autocomplete="new-password" />
          </div>
          <p v-if="pwdMsg" class="msg" :class="{ ok: pwdOk }">{{ pwdMsg }}</p>
          <div class="block-actions">
            <button class="primary" :disabled="pwdBusy" @click="submitPassword">
              {{ pwdBusy ? '保存中…' : '保存密码' }}
            </button>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.profile-page {
  height: 100%;
  overflow-y: auto;
  padding: 40px 56px 48px;
  background:
    radial-gradient(circle at 12% 0%, rgba(37, 99, 235, 0.16), transparent 46%),
    radial-gradient(circle at 88% 8%, rgba(6, 182, 212, 0.12), transparent 42%),
    #0a0e1a;
}
.profile-inner {
  max-width: 1240px;
  margin: 0 auto;
}

/* 页面标题 */
.page-head {
  margin-bottom: 28px;
  padding-bottom: 16px;
  border-bottom: 1px solid rgba(56, 130, 246, 0.22);
}
.page-head h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 600;
  color: #e2e8f0;
  letter-spacing: 2px;
}
.page-head p {
  margin: 6px 0 0;
  font-size: 12px;
  color: #475569;
  letter-spacing: 4px;
}

.state-card {
  padding: 60px 0;
  text-align: center;
  font-size: 13px;
  color: #64748b;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid rgba(56, 130, 246, 0.22);
  border-radius: 14px;
}

/* 英雄区 */
.hero {
  display: flex;
  align-items: center;
  gap: 24px;
  padding: 32px 36px;
  background: linear-gradient(135deg, rgba(30, 41, 59, 0.85), rgba(15, 23, 42, 0.85));
  border: 1px solid rgba(56, 130, 246, 0.25);
  border-radius: 14px;
  box-shadow: 0 20px 48px rgba(2, 6, 23, 0.55);
}
.hero-avatar {
  width: 96px;
  height: 96px;
  border-radius: 50%;
  object-fit: cover;
  flex-shrink: 0;
  border: 3px solid rgba(56, 130, 246, 0.5);
  box-shadow: 0 0 28px rgba(37, 99, 235, 0.45);
  background: #1e293b;
}
.hero-avatar.fallback {
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 38px;
  font-weight: 600;
  color: #fff;
  background: linear-gradient(135deg, #2563eb, #06b6d4);
}
.hero-main {
  flex: 1;
  min-width: 0;
}
.hero-main h2 {
  margin: 0;
  font-size: 30px;
  font-weight: 600;
  color: #f1f5f9;
  letter-spacing: 1px;
}
.hero-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 12px;
  font-size: 13px;
  color: #94a3b8;
}
.role-tag {
  padding: 3px 12px;
  font-size: 12px;
  color: #93c5fd;
  background: rgba(37, 99, 235, 0.2);
  border: 1px solid rgba(56, 130, 246, 0.4);
  border-radius: 999px;
}
.meta-sep {
  color: #334155;
}
.hero-actions {
  display: flex;
  gap: 10px;
  flex-shrink: 0;
}

.ghost {
  padding: 9px 20px;
  font-size: 13px;
  color: #cbd5e1;
  background: rgba(30, 41, 59, 0.75);
  border: 1px solid rgba(100, 116, 139, 0.45);
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.2s;
  white-space: nowrap;
}
.ghost:hover:not(:disabled) {
  color: #fff;
  border-color: #38bdf8;
  background: rgba(37, 99, 235, 0.22);
}
.ghost:disabled { opacity: 0.6; cursor: not-allowed; }

/* 功能入口 */
.tile-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 20px;
  margin-top: 24px;
}
.tile {
  padding: 24px;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid rgba(56, 130, 246, 0.18);
  border-radius: 14px;
  transition: border-color 0.2s;
}
.tile:hover {
  border-color: rgba(56, 130, 246, 0.4);
}
.tile h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: #e2e8f0;
}
.tile p {
  margin: 10px 0 18px;
  font-size: 13px;
  color: #64748b;
  line-height: 1.6;
}
.soon {
  display: inline-block;
  padding: 3px 10px;
  font-size: 11px;
  color: #64748b;
  background: rgba(30, 41, 59, 0.6);
  border: 1px dashed rgba(100, 116, 139, 0.4);
  border-radius: 999px;
}
.tile-action {
  padding: 0;
  font-size: 13px;
  color: #60a5fa;
  background: none;
  border: none;
  cursor: pointer;
}
.tile-action:hover { color: #93c5fd; }

/* 我的课表弹窗 */
.modal.timetable-modal { width: min(760px, 100%); }
.tt-meta {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 2px 12px;
  font-size: 12px;
  color: #94a3b8;
}
.tt-state {
  padding: 40px 0;
  text-align: center;
  font-size: 13px;
  color: #64748b;
}
/* 窄屏时课表横向滚动，避免课程名被挤成竖排 */
.tt-scroll {
  overflow-x: auto;
  scrollbar-width: thin;
}
.tt-table {
  width: 100%;
  min-width: 520px;
  border-collapse: collapse;
  table-layout: fixed;
}
.tt-table th,
.tt-table td {
  padding: 8px 6px;
  font-size: 12px;
  color: #cbd5e1;
  text-align: center;
  border: 1px solid rgba(100, 116, 139, 0.25);
}
.tt-table th {
  font-weight: 600;
  color: #94a3b8;
  background: rgba(30, 41, 59, 0.6);
}
.tt-period { width: 76px; color: #64748b; }
.tt-cell {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.tt-course { color: #e2e8f0; }
.tt-room { font-size: 11px; color: #64748b; }
.tt-foot {
  margin: 12px 0 0;
  font-size: 11px;
  color: #475569;
  text-align: center;
}

/* 窄屏的按天列表，默认隐藏 */
.tt-list {
  display: none;
  margin: 0;
  padding: 0;
  list-style: none;
}
.tt-list li {
  display: flex;
  gap: 12px;
  padding: 10px 2px;
  border-bottom: 1px dashed rgba(100, 116, 139, 0.2);
}
.tt-list-day {
  flex-shrink: 0;
  width: 40px;
  font-size: 12px;
  color: #94a3b8;
}
.tt-list-items {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.tt-list-item {
  font-size: 12px;
  color: #e2e8f0;
}

@media (max-width: 640px) {
  .tt-scroll { display: none; }
  .tt-list { display: block; }
}

/* 教师「我的课程」周视图：同一格多门课时用虚线标出冲突 */
.tt-table td .tt-cell + .tt-cell { margin-top: 6px; }
.tt-cell.tt-clash {
  padding: 4px;
  border: 1px dashed rgba(251, 191, 36, 0.55);
  border-radius: 6px;
}

/* 我的文件弹窗 */
.modal.files-modal { width: min(620px, 100%); }
.file-list {
  margin: 0;
  padding: 0;
  list-style: none;
}
.file-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 2px;
  border-bottom: 1px dashed rgba(100, 116, 139, 0.2);
}
.file-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  flex: 1;
}
.file-name {
  font-size: 13px;
  color: #e2e8f0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.file-sub {
  font-size: 11px;
  color: #64748b;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.file-buttons {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}
.file-buttons button {
  width: 28px;
  height: 28px;
  font-size: 13px;
  color: #cbd5e1;
  background: rgba(30, 41, 59, 0.75);
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.2s;
}
.file-buttons button:hover:not(:disabled) {
  color: #fff;
  border-color: #38bdf8;
}
.file-buttons button.danger:hover:not(:disabled) {
  color: #fca5a5;
  border-color: #f87171;
}
.file-buttons button:disabled { opacity: 0.5; cursor: not-allowed; }

/* 修改个人信息弹窗 */
.modal-mask {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(2, 6, 23, 0.72);
  backdrop-filter: blur(2px);
}
.modal {
  width: min(560px, 100%);
  max-height: 86vh;
  overflow-y: auto;
  padding: 24px 28px 28px;
  background: rgba(15, 23, 42, 0.98);
  border: 1px solid rgba(56, 130, 246, 0.35);
  border-radius: 14px;
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.6);
}
.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 14px;
  border-bottom: 1px solid rgba(100, 116, 139, 0.25);
}
.modal-head h3 {
  margin: 0;
  font-size: 17px;
  color: #e2e8f0;
}
.modal-close {
  font-size: 15px;
  color: #94a3b8;
  background: none;
  border: none;
  cursor: pointer;
}
.modal-close:hover { color: #fff; }
.modal-head-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}
.tt-export {
  padding: 5px 12px;
  font-size: 12px;
  color: #cbd5e1;
  background: rgba(56, 130, 246, 0.16);
  border: 1px solid rgba(56, 130, 246, 0.45);
  border-radius: 999px;
  cursor: pointer;
}
.tt-export:hover:not(:disabled) {
  color: #fff;
  background: rgba(56, 130, 246, 0.32);
}
.tt-export:disabled {
  opacity: 0.45;
  cursor: default;
}

.block {
  padding-top: 20px;
}
.block h4 {
  margin: 0 0 14px;
  font-size: 13px;
  font-weight: 600;
  color: #94a3b8;
}
.avatar-row {
  display: flex;
  align-items: center;
  gap: 18px;
}
.modal-avatar {
  width: 64px;
  height: 64px;
  border-radius: 50%;
  object-fit: cover;
  flex-shrink: 0;
  border: 2px solid rgba(56, 130, 246, 0.45);
  background: #1e293b;
}
.modal-avatar.fallback {
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 24px;
  font-weight: 600;
  color: #fff;
  background: linear-gradient(135deg, #2563eb, #06b6d4);
}
.avatar-side {
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: flex-start;
}
.hint {
  font-size: 11px;
  color: #475569;
}
.hidden-file { display: none; }

.pwd-grid {
  display: grid;
  gap: 10px;
}
.pwd-grid input {
  box-sizing: border-box;
  padding: 10px 14px;
  font-size: 13px;
  color: #e2e8f0;
  background: rgba(30, 41, 59, 0.75);
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 8px;
  outline: none;
  transition: border-color 0.2s;
}
.pwd-grid input::placeholder { color: #475569; }
.pwd-grid input:focus {
  border-color: #2563eb;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.2);
}
.block-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}
.primary {
  padding: 9px 22px;
  font-size: 13px;
  font-weight: 600;
  color: #fff;
  background: linear-gradient(135deg, #2563eb, #06b6d4);
  border: none;
  border-radius: 8px;
  cursor: pointer;
  transition: opacity 0.2s;
}
.primary:hover:not(:disabled) { opacity: 0.9; }
.primary:disabled { opacity: 0.5; cursor: not-allowed; }

.msg {
  margin: 10px 0 0;
  font-size: 12px;
  color: #f87171;
}
.msg.ok { color: #4ade80; }

/* 窄屏 */
@media (max-width: 900px) {
  .profile-page { padding: 24px 20px 32px; }
  .hero { flex-direction: column; align-items: flex-start; padding: 24px; }
  .hero-actions { width: 100%; }
  .hero-actions .ghost { flex: 1; }
  .tile-grid { grid-template-columns: 1fr; }
  .avatar-row { flex-wrap: wrap; }
}
</style>
