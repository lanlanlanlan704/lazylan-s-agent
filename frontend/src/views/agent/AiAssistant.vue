<script setup>
// AI 助手外壳：悬浮按钮 + 浮动窗口，组合对话、历史会话和窗口交互三个模块。
// 对话逻辑在 chat/，会话管理在 sessions/，拖动缩放在 window/。

import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ensureSession, fetchMe } from '../../api/index'
import ChatPanel from './chat/ChatPanel.vue'
import { useChat } from './chat/useChat'
import { useImageAttach } from './chat/useImageAttach'
import HistoryPanel from './sessions/HistoryPanel.vue'
import { useSessions } from './sessions/useSessions'
import ConfirmDialog from './components/ConfirmDialog.vue'
import FileCard from './files/FileCard.vue'
import { FILE_LIST_LIMIT, useFiles } from './files/useFiles'
import { configure as configureUiActions } from './ui/executor'
import { registerPage } from './ui/registry'
import { setCurrentRoute } from './ui/useUiBridge'
import { useDraggableFab } from './window/useDraggableFab'
import { useFloatingWindow } from './window/useFloatingWindow'

const open = ref(false)
const router = useRouter()
const route = useRoute()

// 界面动作：执行器需要路由（跳页面），避让需要"目标被浮窗挡住时挪开浮窗"。
// 助手把自己也登记成一个"页面"（page = assistant），这样 agent 能打开"我的文件"。
let unregisterAssistant = null
function setupUiActions() {
  configureUiActions({ router, onAvoid: avoidOverlap })
  unregisterAssistant = registerPage('assistant', {
    openers: {
      'assistant.files': async () => {
        if (!open.value) await toggle()
        filesOpen.value = true
        refreshFiles()
      }
    }
  })
  // useChat 不在 setup 里读 route，这里把当前路由同步给界面状态组装
  setCurrentRoute(route.name)
}

// 跟随路由：Agent 跳页后，下一次发送要上报"现在在哪一页"
watch(
  () => route.name,
  (name) => setCurrentRoute(name)
)

// 浮窗避让：目标元素被浮窗挡住超过一半时，把浮窗挪到屏幕另一侧。
// 用户手动拖过的位置在 30 秒内优先保留，只挪一次。
let lastManualMove = 0
function avoidOverlap(target) {
  if (!open.value || !drawerRef.value || !target) return
  if (Date.now() - lastManualMove < 30000) return

  nextTick(() => {
    const rect = target.getBoundingClientRect()
    const win = { left: position.value.x, top: position.value.y }
    const winRight = win.left + size.value.width
    const winBottom = win.top + size.value.height
    const overlapX = Math.min(rect.right, winRight) - Math.max(rect.left, win.left)
    const overlapY = Math.min(rect.bottom, winBottom) - Math.max(rect.top, win.top)
    if (overlapX <= 0 || overlapY <= 0) return
    const overlapArea = overlapX * overlapY
    const targetArea = Math.max(1, rect.width * rect.height)
    if (overlapArea / targetArea < 0.3) return

    // 目标在左半屏 → 浮窗去右边；反之去左边
    const goRight = rect.left + rect.width / 2 < window.innerWidth / 2
    position.value = {
      x: goRight
        ? Math.max(8, window.innerWidth - size.value.width - 24)
        : 24,
      y: position.value.y
    }
    clampIntoView()
  })
}
// 游客（校外人员）不能用文档功能：我的文件、上传、生成入口都隐藏；
// 反过来，录取分数只对游客开放，校内账号看不到
const canUseFiles = ref(true)
const isVisitor = ref(false)

const { drawerRef, position, size, onDragStart, onResizeStart, clampIntoView } =
  useFloatingWindow()
// 手动拖动/缩放过的位置，30 秒内不做自动避让（见 avoidOverlap）
function noteManualMove() {
  lastManualMove = Date.now()
}
function onDrawerDragStart(event) {
  noteManualMove()
  onDragStart(event)
}
function onDrawerResizeStart(event, direction) {
  noteManualMove()
  onResizeStart(event, direction)
}
// 悬浮按钮可拖动；没拖动过就保持默认的右下角
const fab = useDraggableFab()
const fabDragging = fab.dragging
const fabStyle = computed(() => {
  const p = fab.position.value
  if (p.x === null) return {}
  // 显式四边：清掉 right/bottom，否则 left+right 同时生效会让文字/图标定位错乱
  return { left: p.x + 'px', top: p.y + 'px', right: 'auto', bottom: 'auto' }
})

// 指针抬起：交给拖动逻辑；如果这次是拖动，标记吞掉紧随其后的 click
function onFabPointerUp(event) {
  const wasDrag = fab.consumedAsDrag()
  fab.onPointerUp(event)
  if (wasDrag) suppressClick = true
}

// 点击打开助手；刚刚拖动过则忽略这次 click
let suppressClick = false
function onFabClick() {
  if (suppressClick) {
    suppressClick = false
    return
  }
  toggle()
}

const chat = useChat()
const {
  currentSessionId,
  records,
  streaming,
  input,
  sending,
  streamError,
  loadingOlder,
  hasMore,
  contextUsage,
  queue,
  busy: chatBusy,
  startNew,
  loadSession,
  loadOlder,
  send,
  resend,
  sendNow,
  removeQueued
} = chat
// 图片附件：游客也能用，只挂在普通问答上
const imageAttach = useImageAttach((message) => {
  chat.streamError.value = message
})
const {
  items: images,
  uploading: imageUploading,
  hasFailed: imagesFailed,
  addFiles: addImages,
  remove: removeImage,
  clear: clearImages,
  take: takeImages
} = imageAttach
const sessionState = useSessions({
  isBusy: () => chatBusy.value,
  getCurrentSessionId: () => currentSessionId.value,
  onCurrentDeleted: () => {
    startNew()
    clearSelection()
    clearImages()
    exitDraftMode()
  }
})

const filesState = useFiles({
  onRecord: (record) => chat.records.value.push(record),
  getSessionId: () => currentSessionId.value,
  // 后端可能在建文件时补建会话，这里同步成当前会话并刷新列表
  onSession: (id) => {
    currentSessionId.value = id
    loadSessions()
  }
})

const {
  files,
  currentFile,
  uploading,
  editing,
  generating,
  error: filesError,
  refresh: refreshFiles,
  upload,
  select: selectFile,
  clearSelection,
  remove: removeFile,
  download: downloadFile
} = filesState

const filesOpen = ref(false)
// 左侧历史栏是否收起；收起后只留一条竖条，点箭头展开
const sidebarCollapsed = ref(false)
// 使用指南弹窗
const guideOpen = ref(false)
// 新建文档模式：输入一句话让后端产出一份新文件，而不是问答或修改
const draftMode = ref(false)
// 生成时选择的格式：docx / xlsx / pptx；空表示让模型自己判断
const draftType = ref('')
// 「生成文档」下拉菜单是否展开
const draftMenuOpen = ref(false)
// 生成时是否套用学校模板（Word 扉页、PPT 每页校徽），默认套用
const useTemplate = ref(true)

// 退出生成模式时把格式选择一起复位
function exitDraftMode() {
  draftMode.value = false
  draftType.value = ''
  draftMenuOpen.value = false
  useTemplate.value = true
}

// 三种请求互斥：问答、改文档、生成文档；图片上传中也算忙
// 三种请求互斥：问答、改文档、生成文档；图片上传中也算忙。
// 问答的"忙"包含排队中的后续消息（chatBusy），避免切会话时队列写进新会话。
function busy() {
  return chatBusy.value || uploading.value || !!editing.value || !!generating.value || imageUploading.value
}

function toggleFiles() {
  if (busy()) return
  filesOpen.value = !filesOpen.value
  if (filesOpen.value) refreshFiles()
}

// 进入新建文档模式：收起历史与文件面板，避免和"选一份文件来改"混淆
function startDraft(type) {
  if (busy()) return
  clearImages()
  clearSelection()
  draftType.value = type
  draftMode.value = true
  draftMenuOpen.value = false
  filesOpen.value = false
}

// 停止当前回答：前端断开 + 通知后端，不保存半截回答
function handleStop() {
  chat.stop()
}

// 重新编辑取回一条普通问答：先退出生成/改文档模式，免得当作文档指令发出去。
// 记住记录 ID：下次发送时原地替换这一轮及其之后（改完再发 = 从这一轮重新开始）
const editTargetId = ref(null)
function handleEditMessage(_text, recordId) {
  exitDraftMode()
  clearSelection()
  editTargetId.value = recordId ?? null
}

// 卡片里点了「选这门」：指令已由 ChatPanel 填进输入框，这里只把互斥模式退掉。
// 否则这条选课指令会被当成"修改选中的文档"或"生成文档需求"发出去。
// 不自动发送：选课是写操作（后端还有审批），发不发由用户按发送键决定。
function handleWidgetPick() {
  exitDraftMode()
  clearSelection()
  editTargetId.value = null
}

// 新建文档模式走生成，选中了文档走修改，否则走普通问答
async function handleSend() {
  // 生成中、改文档中、图片上传中不接新消息；回答进行中则入队，一条一条来
  if (uploading.value || editing.value || generating.value || imageUploading.value) return
  const text = chat.input.value.trim()
  const hasImages = images.value.length > 0
  // 允许只发图片；文字和图片都没有才拦下
  if (!text && !hasImages) return

  if (imagesFailed.value) {
    chat.streamError.value = '有图片上传失败，请移除后重试'
    return
  }

  if (draftMode.value) {
    if (!text) return
    chat.input.value = ''
    filesState.generate(text, draftType.value, useTemplate.value)
    exitDraftMode()
    return
  }

  if (currentFile.value) {
    if (!text) return
    chat.input.value = ''
    filesState.edit(text)
  } else {
    // 队列接管图片的所有权：take() 取出但不释放预览 URL，执行完或移除时由队列释放
    const taken = takeImages()
    const imageIds = taken.filter((item) => item.file_id).map((item) => item.file_id)
    const previews = taken.map((item) => ({ name: item.name, size: item.size, url: item.url }))
    // 从某轮重新编辑来的：发送时替换那一轮；普通发送不带替换
    const replaceRecordId = editTargetId.value
    editTargetId.value = null
    // send 只负责入队并起泵，不阻塞；回答进行中会自动排到后面
    await chat.send(imageIds, previews, replaceRecordId)
    await loadSessions()
  }
}

function handleUpload(file) {
  if (busy()) return
  // “＋”也接受图片；统一送入图片问答，不能当成待修改的 Office 文档。
  if (file?.type?.startsWith('image/')) {
    handleAddImages([file])
    return
  }
  exitDraftMode()
  filesOpen.value = false
  clearImages()
  upload(file)
}

function handleAddImages(files) {
  if (busy()) return
  const before = images.value.length
  addImages(files)
  // 粘贴、拖拽和按钮选图采用同一模式，避免图片被文档修改请求忽略。
  if (images.value.length > before) {
    clearSelection()
    exitDraftMode()
    filesOpen.value = false
  }
}

function handleSelectFile(file) {
  draftMode.value = false
  clearImages()
  selectFile(file)
  filesOpen.value = false
}

const {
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
} = sessionState

// 键盘：ESC 逐层关闭（确认框 → 指南/文件弹窗 → 助手窗口）
function onKeydown(event) {
  if (event.key === 'Escape' && !event.isComposing) {
    if (pendingDelete.value) {
      cancelDelete()
      return
    }
    if (guideOpen.value) {
      guideOpen.value = false
      return
    }
    if (filesOpen.value) {
      filesOpen.value = false
      return
    }
    if (open.value) toggle()
  }
}

onMounted(async () => {
  window.addEventListener('keydown', onKeydown)
  // 退出登录时立即收起助手并清空对话，避免退出后还能看到刚才的聊天
  window.addEventListener('auth-changed', onAuthChanged)
  setupUiActions()

  // 取一次角色：游客用不了文档功能；录取分数反过来只给游客
  if (await ensureSession()) {
    const res = await fetchMe()
    if (res.code === 0 && res.data.role === 'visitor') {
      canUseFiles.value = false
      isVisitor.value = true
    }
  }
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('auth-changed', onAuthChanged)
  unregisterAssistant?.()
})

// 登录态变化：退出登录（role 为空）时关闭浮窗、清空本会话对话
function onAuthChanged(event) {
  if (event.detail?.role) return
  if (open.value) closeAndReset()
}

// 关闭浮窗并清空界面上的对话，不残留上一个账号的内容
function closeAndReset() {
  // 退出时若正在流式回答，先中断请求，避免回答继续写进已清空的界面
  if (sending.value) chat.stop()
  open.value = false
  startNew()
  clearSelection()
  clearImages()
  exitDraftMode()
}

async function toggle() {
  // 打开前先确认登录态：没登录就去登录页，浮窗不展开
  if (!open.value && !(await ensureSession())) {
    router.push('/login')
    return
  }

  open.value = !open.value
  if (open.value) {
    // 不清对话：助手挂在 App 层，收起只是隐藏；重新打开应接着看刚才的对话与导航卡片。
    // 需要重开时用户自己点「新对话」。
    clearSelection()
    clearImages()
    exitDraftMode()
    loadSessions()
    nextTick(clampIntoView)
  }
}

// 查录取分数：发一条预设问题；模型会先问用户在哪个地区，再给对应省份的分数
function askAdmission() {
  if (busy()) return
  input.value = '我想查浙江科技大学的录取分数线'
  send()
}

function handleNewConversation() {
  if (busy()) return
  startNew()
  clearSelection()
  clearImages()
  exitDraftMode()
  // 新会话里没有可替换的历史轮次
  editTargetId.value = null
}

async function selectSession(session) {
  const ok = await loadSession(session)
  if (ok) {
    clearSelection()
    exitDraftMode()
    clearImages()
    // 切换会话：之前记住的替换目标不属于新会话，不能带过去
    editTargetId.value = null
  }
}
</script>

<template>
  <!-- 悬浮圆形按钮：仅在窗口关闭时显示 -->
  <button
    v-if="!open"
    class="ai-fab"
    :class="{ dragging: fabDragging }"
    :style="fabStyle"
    title="AI 助手（可拖动）"
    aria-label="打开 AI 助手"
    @pointerdown="fab.onPointerDown"
    @pointermove="fab.onPointerMove"
    @pointerup="onFabPointerUp"
    @pointercancel="onFabPointerUp"
    @click="onFabClick"
  >
    <span class="fab-aura"></span>
    <svg class="fab-mark" viewBox="0 0 48 48" aria-hidden="true">
      <defs>
        <linearGradient id="fabCore" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stop-color="#e0f7ff" />
          <stop offset="1" stop-color="#7dd3fc" />
        </linearGradient>
        <linearGradient id="fabOrbit" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stop-color="#ffffff" stop-opacity="0.85" />
          <stop offset="1" stop-color="#ffffff" stop-opacity="0.15" />
        </linearGradient>
      </defs>
      <!-- 四角星芒：AI 主标记 -->
      <path
        class="fab-star"
        d="M24 6c1.6 8.4 5 11.8 13.4 13.4C29 21 25.6 24.4 24 32.8 22.4 24.4 19 21 10.6 19.4 19 17.8 22.4 14.4 24 6z"
        fill="url(#fabCore)"
      />
      <!-- 内侧小星 -->
      <path
        class="fab-star fab-star-sm"
        d="M24 26c.8 4.2 2.5 5.9 6.7 6.7-4.2.8-5.9 2.5-6.7 6.7-.8-4.2-2.5-5.9-6.7-6.7 4.2-.8 5.9-2.5 6.7-6.7z"
        fill="url(#fabCore)"
        opacity="0.85"
      />
      <!-- 环绕轨道 -->
      <ellipse class="fab-orbit" cx="24" cy="21" rx="19" ry="10" stroke="url(#fabOrbit)" />
    </svg>
  </button>

  <transition name="drawer">
    <div
      v-if="open"
      ref="drawerRef"
      class="ai-drawer"
      :style="{
        left: position.x + 'px',
        top: position.y + 'px',
        width: size.width + 'px',
        height: size.height + 'px'
      }"
    >
      <div class="drawer-header" @pointerdown="onDrawerDragStart">
        <div class="title-group">
          <span class="drawer-title">AI 办公助手</span>
          <button class="guide-link" @pointerdown.stop @click.stop="guideOpen = true">使用指南</button>
        </div>
        <div class="header-actions">
          <button v-if="isVisitor" class="header-btn" :disabled="busy()" @click="askAdmission">录取分数</button>
          <button v-if="canUseFiles" class="header-btn" :disabled="busy()" @click="toggleFiles">我的文件</button>
          <div v-if="canUseFiles" class="draft-wrap">
            <button
              class="header-btn"
              :class="{ active: draftMode }"
              title="选择要生成的文档类型"
              :disabled="busy()"
              @click="draftMenuOpen = !draftMenuOpen"
            >生成文档 ▾</button>
            <div v-if="draftMenuOpen" class="draft-menu">
              <button @click="startDraft('docx')">
                <span class="menu-label">Word 文档</span>
                <span class="menu-hint">自动带浙科大扉页</span>
              </button>
              <button @click="startDraft('xlsx')">
                <span class="menu-label">Excel 表格</span>
                <span class="menu-hint">纯表格，不加扉页</span>
              </button>
              <button @click="startDraft('pptx')">
                <span class="menu-label">PPT 演示文稿</span>
                <span class="menu-hint">每页左上角校徽</span>
              </button>
            </div>
          </div>
          <button class="header-btn close" title="关闭" @click="toggle">✕</button>
        </div>
      </div>

      <div class="drawer-main">
        <!-- 左侧栏：历史会话。收起后整栏隐藏，边缘浮出一个小按钮用来恢复 -->
        <aside v-if="!sidebarCollapsed" class="side-panel">
          <div class="side-top">
            <button
              class="side-toggle"
              title="收起历史栏"
              aria-label="收起历史栏"
              @click="sidebarCollapsed = true"
            >
              <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <rect x="3" y="4" width="18" height="16" rx="2.5" />
                <line x1="9" y1="4" x2="9" y2="20" />
                <path d="M15 10l-2 2 2 2" />
              </svg>
            </button>
            <button class="side-new" :disabled="busy()" @click="handleNewConversation">＋ 新对话</button>
          </div>
          <HistoryPanel
            :sessions="sessions"
            :loading="sessionsLoading"
            :busy="sending"
            :current-session-id="currentSessionId"
            :editing-session-id="editingSessionId"
            :editing-title="editingTitle"
            @update:editing-title="editingTitle = $event"
            @select="selectSession"
            @rename-start="startRename"
            @rename-save="saveRename"
            @rename-cancel="cancelRename"
            @pin="togglePin"
            @delete="removeSession"
          />
        </aside>

        <!-- 右侧：文件面板 + 对话 -->
        <div class="main-col">
          <!-- 收起态：贴在对话区左边缘的悬浮小按钮，展开历史栏 -->
          <button
            v-if="sidebarCollapsed"
            class="side-reveal"
            title="展开历史栏"
            aria-label="展开历史栏"
            @click="sidebarCollapsed = false"
          >
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="3" y="4" width="18" height="16" rx="2.5" />
              <line x1="9" y1="4" x2="9" y2="20" />
              <path d="M13 10l2 2-2 2" />
            </svg>
          </button>
          <div v-if="filesError" class="files-error">{{ filesError }}</div>

          <ChatPanel
            v-model="input"
            :records="records"
            :streaming="streaming"
            :stream-error="streamError"
            :sending="sending"
            :loading-older="loadingOlder"
            :has-more="hasMore"
            :session-key="currentSessionId"
            :load-older="loadOlder"
            :current-file="currentFile"
            :draft-mode="draftMode"
            :draft-type="draftType"
            :use-template="useTemplate"
            :editing="editing || generating"
            :uploading="uploading"
            :allow-files="canUseFiles"
            :images="images"
            :image-uploading="imageUploading"
            :context-usage="contextUsage"
            :queue="queue"
            :running="sending"
            @send="handleSend"
            @stop="handleStop"
            @send-now="sendNow"
            @remove-queued="removeQueued"
            @edit-message="handleEditMessage"
            @resend="resend"
            @pick-widget="handleWidgetPick"
            @upload="handleUpload"
            @add-images="handleAddImages"
            @remove-image="removeImage"
            @clear-file="clearSelection"
            @clear-draft="exitDraftMode"
            @update:use-template="useTemplate = $event"
          />
        </div>
      </div>

      <!-- 文件弹窗 -->
      <div v-if="filesOpen" class="files-mask" @click="toggleFiles"></div>
      <div v-if="filesOpen" class="files-modal">
        <div class="files-modal-head">
          <span>我的文件</span>
          <button class="close-btn" title="关闭" @click="toggleFiles">✕</button>
        </div>
        <div class="files-modal-body">
          <div class="files-more-hint">
            只保留最近 {{ FILE_LIST_LIMIT }} 个文件，更早的会自动清理
          </div>
          <div v-if="files.length === 0" class="files-empty">还没有文档，点输入框左边的 ＋ 上传</div>
          <FileCard
            v-for="file in files"
            :key="file.file_id"
            :file="file"
            :active="currentFile && currentFile.file_id === file.file_id"
            :busy="!!editing"
            @select="handleSelectFile"
            @download="downloadFile"
            @remove="removeFile"
          />
        </div>
      </div>

      <!-- 使用指南 -->
      <div v-if="guideOpen" class="guide-mask" @click="guideOpen = false"></div>
      <div v-if="guideOpen" class="guide-modal">
        <div class="guide-head">
          <span>AI 办公助手 · 使用指南</span>
          <button class="close-btn" title="关闭" @click="guideOpen = false">✕</button>
        </div>
        <div class="guide-body">
          <!-- 游客：问答 + 录取分数，不涉及文档 -->
          <template v-if="isVisitor">
            <h4>两种用法</h4>
            <p><b>直接问</b>：设备位置、楼宇代码、制度规范，直接在输入框里问。</p>
            <p><b>录取分数</b>：点顶部「录取分数」，助手会先问你是哪个地区，回复省份（比如“浙江”“浙江省”）后，给出浙江科技大学近年的录取分数。数据来自公开汇总，仅供参考，以学校招生网和省考试院公布为准。</p>
          </template>

          <!-- 校内账号：文档相关功能 -->
          <template v-else>
            <h4>四种用法</h4>
            <p><b>直接问</b>：设备位置、楼宇代码、制度规范，直接在输入框里问。</p>
            <p><b>改文档</b>：点输入框左侧 ＋ 上传文件，选中它，再说"把第二段改成…"。</p>
            <p><b>生成文档</b>：点顶部「生成文档」，说一句"做一份 5 页的 XX PPT"，产出的文件可在「我的文件」里下载。选「Word 文档」会自动加浙科大扉页（校徽 + 姓名/学号/年级/学院），选「PPT」每页左上角带校徽；不想套模板，就在输入框上方取消勾选「套用浙科大模板」，出素稿。进入生成模式后，输入框上方会显示「当前：生成 Word」，点它右侧的 ✕ 退出。</p>
            <p><b>转成 PDF</b>：上传 Word / Excel / 图片后选中它，说"转成 PDF"；多张图片可以合成一份。</p>

            <h4>支持的文件</h4>
            <p>Word（.docx）、Excel（.xlsx）、PPT（.pptx）、PDF，以及图片（.jpg / .jpeg / .png / .webp）。单个文件默认不超过 10 MB。</p>

            <h4>文件从哪来</h4>
            <p>每次上传、生成、修改都会归到某次对话，卡片上的「来自「…」」就是那次对话的标题；左侧列表里正在看的对话会高亮。</p>
            <p>在「我的文件」里点卡片就是选中它，之后的话按修改处理；卡片右侧 ↓ 下载、✕ 删除。</p>

            <h4>文件保留</h4>
            <p>「我的文件」只保留最近 {{ FILE_LIST_LIMIT }} 个，更早的会被自动清理（记录和服务器上的文件一起删掉，无法恢复）；要留的请及时下载。</p>
          </template>

          <h4>个人空间</h4>
          <p>点右上角头像打开「个人空间」，可以更换头像、修改密码。</p>

          <h4>管理历史对话</h4>
          <p>每条对话右侧的「⋯」里可以置顶、重命名、删除；重命名时回车保存、Esc 取消，点到别处也会保存。</p>
          <p><b>收起历史栏</b>：点「＋ 新对话」左边的折叠图标，左侧历史栏收起，对话区变宽；收起后左边缘会出现一个小按钮，点它随时展开。聊天时想多看点内容就收起来。</p>

          <h4>上下文用量</h4>
          <p>输入框右侧的小圆圈显示当前对话占用了多少上下文。圆圈按「已用 / 模型窗口」的比例填充，浅色刻度是自动压缩线；没到压缩线时是灰色的，接近或超过才变黄、变红。</p>
          <p>点开圆圈可以看到：已用 token 与窗口总量、占用百分比、压缩线位置，以及拆分——<b>热摘要</b>、<b>未压缩原文</b>、<b>系统与工具</b>。三段相加就是已用量。</p>
          <p>对话变长超过压缩线后，较早的内容会被自动压成摘要，摘要仍然计入上下文；原文不会再重复计。想找以前聊过的内容，直接问它就行，它会去翻历史。</p>

          <h4>窗口与快捷键</h4>
          <p>按住标题栏拖动可移动窗口，拖四周或四角可调整大小。</p>
          <p><b>悬浮按钮</b>可以拖动：按住它拖到页面任意位置，松手就停在那里。刷新或重新打开页面后，它会回到默认的右下角。</p>
          <p><b>Esc</b>：逐层关闭（弹窗 → 助手）</p>

          <h4>几点说明</h4>
          <p>· 答不上来时它会明说，不会编造房间号、电话、政策条款。问到学校相关事实但资料里没有时，它会建议你去官方渠道核实，而不是拿别处的信息充数。</p>
          <p>· 问「上次那个…」这类以前聊过的内容，它会在你自己的历史对话里检索；只查你名下的会话，不会串到别人的。</p>
          <p v-if="isVisitor">· 上传、生成、修改文档只对校内账号开放；需要用文档功能，请改用学号或工号登录。</p>
          <template v-else>
            <p>· PPT 由 ppt-master 生成，通常比 Word/Excel 慢，页面越多越久。</p>
            <p>· 改已有 PPT 不用重新做：上传后在对话里说要改哪几页，只重画改动的那几页，其余按原样还原。</p>
            <p>· 转 PDF 时 Word / Excel 会按统一字体、页边距重新排版，和原文件不会一模一样；PPT 暂不支持转 PDF。</p>
            <p>· 修改文档不会覆盖原文件，每次都产出新版本。</p>
          </template>
        </div>
      </div>

      <ConfirmDialog
        v-if="pendingDelete"
        title="删除会话"
        :message="`「${pendingDelete.title}」及其全部消息将被删除，且无法恢复。`"
        @cancel="cancelDelete"
        @confirm="confirmDelete"
      />

      <!-- 四边 + 四角调整大小 -->
      <div class="rh rh-n" @pointerdown="onDrawerResizeStart($event, 'n')"></div>
      <div class="rh rh-s" @pointerdown="onDrawerResizeStart($event, 's')"></div>
      <div class="rh rh-w" @pointerdown="onDrawerResizeStart($event, 'w')"></div>
      <div class="rh rh-e" @pointerdown="onDrawerResizeStart($event, 'e')"></div>
      <div class="rh rh-nw" @pointerdown="onDrawerResizeStart($event, 'nw')"></div>
      <div class="rh rh-ne" @pointerdown="onDrawerResizeStart($event, 'ne')"></div>
      <div class="rh rh-sw" @pointerdown="onDrawerResizeStart($event, 'sw')"></div>
      <div class="rh rh-se" @pointerdown="onDrawerResizeStart($event, 'se')"></div>
    </div>
  </transition>
</template>

<style scoped>
/* 悬浮按钮：深色玻璃底 + 星芒主标记 + 呼吸光晕 */
.ai-fab {
  position: absolute;
  right: 24px;
  bottom: 24px;
  width: 60px;
  height: 60px;
  border-radius: 50%;
  border: 1px solid rgba(125, 211, 252, 0.45);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  background:
    radial-gradient(circle at 30% 25%, rgba(56, 189, 248, 0.35), transparent 60%),
    linear-gradient(145deg, #0b1f3a, #071426 70%);
  box-shadow:
    0 0 0 1px rgba(2, 6, 23, 0.4),
    0 6px 22px rgba(14, 116, 184, 0.45),
    inset 0 0 18px rgba(56, 189, 248, 0.18);
  /* 拖动跟手：位置变化不加过渡，松手即停，不做惯性/吸附 */
  transition: transform 0.25s ease, box-shadow 0.25s ease;
  /* 高于各页面弹窗（个人空间弹窗是 60）：Agent 带到弹窗位置时浮窗不能被盖住 */
  z-index: 1001;
  overflow: visible;
  cursor: grab;
  touch-action: none;
  user-select: none;
}
/* 拖动中：彻底关掉过渡，图标必须严格跟着指针 */
.ai-fab.dragging {
  cursor: grabbing;
  transition: none;
  transform: scale(1.04);
}
.ai-fab:hover {
  transform: translateY(-2px) scale(1.05);
  box-shadow:
    0 0 0 1px rgba(125, 211, 252, 0.35),
    0 10px 30px rgba(56, 189, 248, 0.55),
    inset 0 0 22px rgba(56, 189, 248, 0.28);
}
.ai-fab:active { transform: scale(0.97); }

/* 呼吸光晕：按钮外圈缓慢明暗，吸引注意但不刺眼 */
.fab-aura {
  position: absolute;
  inset: -8px;
  border-radius: 50%;
  background: radial-gradient(circle, rgba(56, 189, 248, 0.35), transparent 68%);
  animation: aura 3.2s ease-in-out infinite;
  pointer-events: none;
}
@keyframes aura {
  0%, 100% { opacity: 0.45; transform: scale(0.96); }
  50% { opacity: 0.9; transform: scale(1.06); }
}

.fab-mark { width: 40px; height: 40px; position: relative; }
/* 主星芒轻微呼吸；小星反向错峰，形成"活着"的感觉 */
.fab-star { transform-origin: 24px 19.4px; animation: breathe 3.2s ease-in-out infinite; }
.fab-star-sm { transform-origin: 24px 32.7px; animation: breathe 3.2s ease-in-out infinite 1.6s; opacity: 0.85; }
@keyframes breathe {
  0%, 100% { opacity: 0.92; transform: scale(1); }
  50% { opacity: 1; transform: scale(1.06); }
}
.fab-orbit {
  fill: none;
  stroke-width: 1.2;
  animation: spin 14s linear infinite;
  transform-origin: 24px 21px;
}
@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

/* 尊重系统的"减少动态效果"设置 */
@media (prefers-reduced-motion: reduce) {
  .fab-aura, .fab-star, .fab-star-sm, .fab-orbit { animation: none; }
}

/* 浮动窗口 */
.ai-drawer {
  position: fixed;
  width: min(380px, calc(100vw - 16px));
  height: min(640px, calc(100vh - 96px));
  display: flex;
  flex-direction: column;
  background: rgba(15, 23, 42, 0.97);
  border: 1px solid rgba(56, 130, 246, 0.35);
  border-radius: 10px;
  box-shadow: 0 12px 40px rgba(0, 0, 0, 0.6);
  overflow: hidden;
  /* 高于各页面弹窗（个人空间弹窗是 60）：Agent 带到弹窗位置时浮窗不能被盖住 */
  z-index: 1000;
}
.drawer-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 14px;
  border-bottom: 1px solid rgba(100, 116, 139, 0.3);
  cursor: move;
  user-select: none;
  touch-action: none;
}
.drawer-title {
  font-size: 15px;
  font-weight: 600;
  color: #e2e8f0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}
.header-actions { display: flex; gap: 4px; flex-shrink: 0; }
.draft-wrap { position: relative; display: inline-flex; }
.draft-menu {
  position: absolute;
  top: 100%;
  right: 0;
  margin-top: 6px;
  z-index: 30;
  display: flex;
  flex-direction: column;
  min-width: 132px;
  padding: 4px;
  border-radius: 8px;
  background: #0f172a;
  border: 1px solid rgba(148, 163, 184, 0.3);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
}
.draft-menu button {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 7px 10px;
  font-size: 12px;
  text-align: left;
  color: #e2e8f0;
  background: none;
  border: none;
  border-radius: 6px;
  cursor: pointer;
}
.menu-label { font-size: 12px; }
.menu-hint { font-size: 10px; color: #94a3b8; }
.draft-menu button:hover { background: rgba(37, 99, 235, 0.3); color: #fff; }
.header-btn {
  padding: 5px 8px;
  font-size: 12px;
  color: #cbd5e1;
  background: rgba(30, 41, 59, 0.8);
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 6px;
  cursor: pointer;
  white-space: nowrap;
}
.header-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.header-btn.close {
  padding: 5px 8px;
  transition: color 0.15s, background 0.15s, border-color 0.15s, transform 0.2s;
}
.header-btn.close:hover {
  color: #fff;
  background: rgba(220, 38, 38, 0.85);
  border-color: #dc2626;
  transform: rotate(90deg);
}
.header-btn.close:active { transform: rotate(90deg) scale(0.92); }

.title-group { display: flex; align-items: center; gap: 6px; min-width: 0; }
.guide-link {
  padding: 0;
  font-size: 11px;
  white-space: nowrap;
  color: #7dd3fc;
  background: none;
  border: none;
  cursor: pointer;
  flex-shrink: 0;
}
.guide-link:hover { color: #bae6fd; text-decoration: underline; }

.guide-mask {
  position: absolute;
  inset: 0;
  z-index: 26;
  background: rgba(2, 6, 23, 0.6);
}
.guide-modal {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  z-index: 27;
  display: flex;
  flex-direction: column;
  width: min(460px, calc(100% - 28px));
  max-height: 80%;
  background: rgba(15, 23, 42, 0.99);
  border: 1px solid rgba(100, 116, 139, 0.45);
  border-radius: 10px;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.6);
  overflow: hidden;
}
.guide-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  font-size: 13px;
  color: #e2e8f0;
  border-bottom: 1px solid rgba(100, 116, 139, 0.3);
}
.guide-head .close-btn {
  color: #94a3b8;
  background: none;
  border: none;
  font-size: 13px;
  cursor: pointer;
}

.guide-body {
  padding: 10px 16px 16px;
  overflow-y: auto;
  font-size: 12px;
  line-height: 1.7;
  color: #cbd5e1;
  scrollbar-width: thin;
  scrollbar-color: rgba(100, 116, 139, 0.45) transparent;
}
.guide-body::-webkit-scrollbar { width: 6px; }
.guide-body::-webkit-scrollbar-track { background: transparent; }
.guide-body::-webkit-scrollbar-thumb {
  background: rgba(100, 116, 139, 0.45);
  border-radius: 3px;
}
.guide-body::-webkit-scrollbar-thumb:hover { background: rgba(148, 163, 184, 0.65); }
.guide-body h4 { margin: 12px 0 4px; font-size: 12px; color: #7dd3fc; }
.guide-body h4:first-child { margin-top: 2px; }
.guide-body p { margin: 2px 0; }
.guide-body b { color: #e2e8f0; }

.drawer-main { flex: 1; display: flex; min-height: 0; }

.close-btn {
  padding: 2px 4px;
  border-radius: 4px;
  transition: color 0.15s, background 0.15s, border-color 0.15s, transform 0.2s;
}
.close-btn:hover {
  color: #fff;
  transform: rotate(90deg);
}
.close-btn:active { transform: rotate(90deg) scale(0.92); }

/* 左侧历史栏 */
.side-panel {
  width: 192px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-right: 1px solid rgba(100, 116, 139, 0.3);
  background: rgba(15, 23, 42, 0.6);
}
/* 顶部一行：折叠图标 + 新对话 */
.side-top {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 8px 8px 0;
}
.side-toggle {
  flex-shrink: 0;
  width: 26px;
  height: 26px;
  padding: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #94a3b8;
  background: rgba(30, 41, 59, 0.7);
  border: 1px solid rgba(100, 116, 139, 0.35);
  border-radius: 6px;
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s;
}
.side-toggle:hover { color: #e2e8f0; border-color: #2563eb; }

/* 收起后：贴在对话区左边缘的悬浮按钮 */
.side-reveal {
  position: absolute;
  top: 10px;
  left: 0;
  z-index: 5;
  width: 24px;
  height: 34px;
  padding: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #94a3b8;
  background: rgba(15, 23, 42, 0.92);
  border: 1px solid rgba(100, 116, 139, 0.35);
  border-left: none;
  border-radius: 0 8px 8px 0;
  box-shadow: 3px 0 10px rgba(2, 6, 23, 0.35);
  cursor: pointer;
  transition: color 0.15s, background 0.15s, width 0.15s;
}
.side-reveal:hover {
  color: #e2e8f0;
  width: 28px;
  background: rgba(30, 58, 95, 0.95);
}
.side-expand:hover { color: #fff; border-color: #2563eb; }
.side-new {
  flex: 1;
  min-width: 0;
  padding: 6px 10px;
  font-size: 12px;
  color: #cbd5e1;
  white-space: nowrap;
  background: rgba(37, 99, 235, 0.18);
  border: 1px solid rgba(37, 99, 235, 0.5);
  border-radius: 6px;
  cursor: pointer;
}
.side-new:hover { color: #fff; border-color: #2563eb; }
.side-new:disabled { opacity: 0.4; cursor: not-allowed; }

.main-col {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  position: relative; /* 收起后的展开按钮以它为定位基准 */
}

/* 文件列表 */
.header-btn.active { color: #fff; border-color: #2563eb; background: rgba(37, 99, 235, 0.25); }

/* 文件弹窗 */
.files-mask {
  position: absolute;
  inset: 0;
  z-index: 26;
  background: rgba(2, 6, 23, 0.55);
}
.files-modal {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  z-index: 27;
  display: flex;
  flex-direction: column;
  width: min(420px, calc(100% - 28px));
  max-height: 70%;
  background: rgba(15, 23, 42, 0.99);
  border: 1px solid rgba(100, 116, 139, 0.45);
  border-radius: 10px;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.6);
  overflow: hidden;
}
.files-modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  font-size: 13px;
  color: #e2e8f0;
  border-bottom: 1px solid rgba(100, 116, 139, 0.3);
}
.files-modal-head button {
  color: #94a3b8;
  background: none;
  border: none;
  font-size: 13px;
  cursor: pointer;
}
.files-modal-body {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: rgba(100, 116, 139, 0.45) transparent;
}
.files-modal-body::-webkit-scrollbar { width: 6px; }
.files-modal-body::-webkit-scrollbar-track { background: transparent; }
.files-modal-body::-webkit-scrollbar-thumb { background: rgba(100, 116, 139, 0.45); border-radius: 3px; }
.files-empty { font-size: 12px; color: #64748b; text-align: center; padding: 4px 0; }
.files-more-hint {
  padding-bottom: 8px;
  font-size: 12px;
  color: #64748b;
  text-align: center;
  border-bottom: 1px dashed rgba(100, 116, 139, 0.3);
}
.files-error {
  padding: 6px 14px;
  font-size: 12px;
  color: #fecaca;
  background: rgba(127, 29, 29, 0.35);
}

/* 四边 + 四角调整大小 */
.rh {
  position: absolute;
  z-index: 6;
  touch-action: none;
}
.rh-n, .rh-s { left: 12px; right: 12px; height: 6px; cursor: ns-resize; }
.rh-n { top: 0; }
.rh-s { bottom: 0; }
.rh-w, .rh-e { top: 12px; bottom: 12px; width: 6px; cursor: ew-resize; }
.rh-w { left: 0; }
.rh-e { right: 0; }
.rh-nw, .rh-ne, .rh-sw, .rh-se { width: 12px; height: 12px; z-index: 7; }
.rh-nw { top: 0; left: 0; cursor: nwse-resize; }
.rh-ne { top: 0; right: 0; cursor: nesw-resize; }
.rh-sw { bottom: 0; left: 0; cursor: nesw-resize; }
.rh-se { bottom: 0; right: 0; cursor: nwse-resize; }

/* 抽屉淡入动画 */
.drawer-enter-active, .drawer-leave-active { transition: opacity 0.2s ease, transform 0.2s ease; }
.drawer-enter-from, .drawer-leave-to { opacity: 0; transform: scale(0.98); }
</style>
