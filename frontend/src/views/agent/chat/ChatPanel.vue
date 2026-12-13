<script setup>
// 对话面板：消息列表、流式气泡、错误提示、输入框。
// 负责滚动行为；数据来自 useChat，通过 props / emits 交互。

import { computed, nextTick, onMounted, ref, watch } from 'vue'
import ContextUsage from './ContextUsage.vue'
import ThinkingBlock from './ThinkingBlock.vue'
import FileCard from '../files/FileCard.vue'
import ImageThumb from '../files/ImageThumb.vue'
import ToolCallCard from '../files/ToolCallCard.vue'
import NavCard from '../ui/NavCard.vue'
import HitlApprovalCard from '../hitl/HitlApprovalCard.vue'
import WidgetRenderer from '../widgets/WidgetRenderer.vue'
import TurnRail from './TurnRail.vue'
import { buildPickInstruction } from '../widgets/useWidgetPick'
import { useMessageActions } from './useMessageActions'
import { useVoiceInput } from './useVoiceInput'
import { renderMarkdown } from '../js/markdown'

const props = defineProps({
  records: { type: Array, default: () => [] },
  streaming: { type: Object, default: null },
  streamError: { type: String, default: '' },
  sending: { type: Boolean, default: false },
  loadingOlder: { type: Boolean, default: false },
  // 是否还有更早的记录：目录顶部据此显示「加载更早」按钮
  hasMore: { type: Boolean, default: false },
  modelValue: { type: String, default: '' },
  sessionKey: { type: String, default: '' },
  loadOlder: { type: Function, default: null },
  // 文档修改相关
  currentFile: { type: Object, default: null },
  editing: { type: Object, default: null },
  // 生成文档模式：输入框改成"要做什么文档"
  draftMode: { type: Boolean, default: false },
  // 生成格式：docx / xlsx / pptx，空表示让模型自己判断
  draftType: { type: String, default: '' },
  // 是否套用学校模板（Word 扉页、PPT 每页校徽）
  useTemplate: { type: Boolean, default: true },
  uploading: { type: Boolean, default: false },
  // 游客不开放文档功能，上传按钮要隐藏
  allowFiles: { type: Boolean, default: true },
  // 本轮待发送的图片：{ key, name, size, url, uploading, error }
  images: { type: Array, default: () => [] },
  imageUploading: { type: Boolean, default: false },
  // 上下文用量：{ used_tokens, threshold_tokens, breakdown, ... }，为空时不显示
  contextUsage: { type: Object, default: null },
  // 排队等待执行的消息：{ id, displayText, previews }
  queue: { type: Array, default: () => [] },
  // 是否正在回答：回答中发送会入队而不是立即执行
  running: { type: Boolean, default: false }
})

const emit = defineEmits([
  'update:modelValue',
  'update:useTemplate',
  'send',
  'stop',
  'upload',
  'clear-file',
  'clear-draft',
  'add-images',
  'remove-image',
  'edit-message',
  'send-now',
  'remove-queued',
  'resend',
  'pick-widget'
])

// 语音输入：录音转文字后追加到输入框，不自动发送
const {
  supported: voiceSupported,
  recording: voiceRecording,
  transcribing: voiceTranscribing,
  seconds: voiceSeconds,
  error: voiceError,
  start: startVoice,
  stop: stopVoice
} = useVoiceInput((text) => {
  const current = props.modelValue || ''
  emit('update:modelValue', current ? `${current} ${text}` : text)
})

// 生成格式的中文名，显示在"当前：生成 Word"这类提示里
const TYPE_LABELS = { docx: 'Word', xlsx: 'Excel', pptx: 'PPT' }
const typeLabel = computed(() => TYPE_LABELS[props.draftType] || '文档')

const fileInput = ref(null)
const imageInput = ref(null)
const previewUrl = ref('')

// 上传：一个「＋」按钮点开菜单，再选上传文档还是图片
const uploadMenuOpen = ref(false)
const canPickFile = computed(() => props.allowFiles && !props.uploading && !props.sending && !props.editing)
const canPickImage = computed(
  () => !props.draftMode && !props.currentFile && !props.editing && !props.sending && !props.imageUploading
)
const uploadMenuDisabled = computed(() => !canPickFile.value && !canPickImage.value)
// 有没有任何可上传的类型：游客只开放图片；选中文档或生成模式下只开放文档
const showUpload = computed(
  () => props.allowFiles || (!props.draftMode && !props.currentFile)
)

function toggleUploadMenu() {
  if (uploadMenuDisabled.value) return
  uploadMenuOpen.value = !uploadMenuOpen.value
}

function pickFile() {
  uploadMenuOpen.value = false
  if (!canPickFile.value) return
  fileInput.value?.click()
}

function handleFileChange(event) {
  const file = event.target.files?.[0]
  if (file) emit('upload', file)
  event.target.value = ''
}

// 图片：菜单选择、Ctrl+V 粘贴、拖拽进对话区
function pickImage() {
  uploadMenuOpen.value = false
  if (!canPickImage.value) return
  imageInput.value?.click()
}

function handleImageChange(event) {
  const files = event.target.files
  if (files && files.length) emit('add-images', files)
  event.target.value = ''
}

function handlePaste(event) {
  const files = Array.from(event.clipboardData?.files || [])
  if (!files.length) return
  event.preventDefault()
  emit('add-images', files)
}

function handleDrop(event) {
  const files = Array.from(event.dataTransfer?.files || [])
  if (!files.length) return
  emit('add-images', files)
}

const bodyRef = ref(null)
// 用户是否停留在底部：在底部时才自动跟随新内容
const stickToBottom = ref(true)
let restoringScroll = false

// 复制：「已复制」的短暂提示，key 区分是哪条消息在提示
const { copiedKey, copy: copyMessage } = useMessageActions()

// 右侧刻度轨的数据：一轮 = 一个用户问题 + 回答；流式中的那一轮也算一项。
// 标题优先取记录上的 summary/title，没有就从用户原话清洗后截断（不改后端也能用）。
// createdAt 用于目录的日期分组与 HH:mm 显示：历史记录用后端落库时间，
// 流式中的那一轮用本地开始时间。
const railItems = computed(() => {
  const list = props.records.map((record, index) => ({
    index,
    key: record.id != null ? `r-${record.id}` : `p-${index}`,
    title: railTitle(record),
    createdAt: record.created_at || null
  }))
  if (props.streaming) {
    list.push({
      index: props.records.length,
      key: 'live',
      title: railTitle({ user_message: props.streaming.question }),
      createdAt: props.streaming.created_at || null
    })
  }
  return list
})

// 去掉 Markdown 标记、代码块、链接与多余空白，截取前 14 个字
const MD_NOISE = /```[\s\S]*?```|`[^`]*`|!\[[^\]]*\]\([^)]*\)|\[([^\]]*)\]\([^)]*\)|[*_~#>|]/g

function railTitle(record) {
  const raw = record?.summary || record?.title || record?.user_message || ''
  const text = String(raw)
    .replace(MD_NOISE, '$1')
    .replace(/\s+/g, ' ')
    .trim()
  if (!text) return '（无内容）'
  return text.length > 14 ? `${text.slice(0, 14)}…` : text
}

// 把用户原话取回输入框；由外壳决定是否聚焦与清掉旧草稿。
// 带上记录 ID：下次发送时原地替换这一轮（改完再发 = 从这一轮重新开始）
function editMessage(record) {
  if (!record?.user_message) return
  emit('update:modelValue', record.user_message)
  emit('edit-message', record.user_message, record.id)
  focusInput()
}

// 对话气泡里的可视化卡片（Generative UI）：卡片本身也可能承载信息，
// 因此只要收到一张，这一轮就算"有内容"——不能因为正文为空就整轮隐藏。
function hasWidgets(list) {
  return Array.isArray(list) && list.length > 0
}

// 卡片上的交互（目前是选课候选的「选这门」）：
// 不在这里直接发请求，只生成指令文本回填输入框，由用户自己按发送。
// 同时把原始选择透传给外壳：外壳据此退出"重新编辑/生成文档"等模式，
// 避免这条指令被当成替换某一轮或文档需求发出去。
function handleWidgetPick(pick) {
  const text = buildPickInstruction(pick)
  if (!text) return
  emit('update:modelValue', text)
  emit('pick-widget', text, pick)
  focusInput()
}

function isNearBottom() {
  const el = bodyRef.value
  return !el || el.scrollHeight - el.scrollTop - el.clientHeight < 80
}

async function scrollToBottom() {
  await nextTick()
  if (bodyRef.value) {
    bodyRef.value.scrollTop = bodyRef.value.scrollHeight
  }
}

// 打开会话默认停在最后一条消息。挂载时记录已经在内存里（助手收起只是隐藏），
// 但 DOM 刚渲染出来、scrollHeight 可能还没稳定，等两轮渲染 + 一帧布局后再滚。
// 后台标签页的 requestAnimationFrame 会被浏览器挂起，用定时器兜底，切回前台时已在底部
async function settleToBottom() {
  await nextTick()
  await nextTick()
  await new Promise((resolve) => {
    requestAnimationFrame(resolve)
    setTimeout(resolve, 120)
  })
  if (bodyRef.value) bodyRef.value.scrollTop = bodyRef.value.scrollHeight
}

onMounted(() => {
  stickToBottom.value = true
  settleToBottom()
  // 挂载时可能已带着草稿（重新编辑、模板预填），先按内容撑开
  autosizeInput(inputRef.value)
})

async function loadOlderWithScrollRestore() {
  if (!bodyRef.value || !props.loadOlder || props.loadingOlder) return

  const el = bodyRef.value
  const prevHeight = el.scrollHeight
  const prevTop = el.scrollTop

  const prepended = await props.loadOlder()
  if (!prepended) return

  restoringScroll = true
  await nextTick()
  el.scrollTop = el.scrollHeight - prevHeight + prevTop
  restoringScroll = false
}

function handleScroll() {
  stickToBottom.value = isNearBottom()
  if (bodyRef.value && bodyRef.value.scrollTop < 40) {
    loadOlderWithScrollRestore()
  }
}

// 输入框引用：重新编辑后聚焦，方便直接改
const inputRef = ref(null)

function focusInput() {
  nextTick(() => inputRef.value?.focus())
}

// 新会话加载完成：直接定位到底部（记录是异步换上的，等布局稳定再滚）
watch(
  () => props.sessionKey,
  async () => {
    stickToBottom.value = true
    await settleToBottom()
  }
)

// 切换会话时记录整批替换：长度可能没变（11 轮 → 3 轮也可能相等），
// 单看长度不够，这里同时看首条记录的 identity——换了会话首条必然不同
watch(
  () => props.records[0]?.id,
  async (id) => {
    if (id === undefined) return
    stickToBottom.value = true
    await settleToBottom()
  }
)

// 发送新问题：用户原本在底部时跟随到底部
watch(
  () => props.streaming?.question,
  () => {
    if (stickToBottom.value) scrollToBottom()
  }
)

// 流式思考/工具/文字更新：在底部时保持跟随。
// 审批卡片与可视化卡片也纳入跟随：卡片高度会变（参数展开、图表渲染完、hover），不跟会漏看
watch(
  () => [
    props.streaming?.text,
    props.streaming?.thinking,
    props.streaming?.tools?.length,
    props.streaming?.pendingActions?.length,
    props.streaming?.widgets?.length
  ],
  () => {
    if (stickToBottom.value) scrollToBottom()
  }
)

// 一轮结束加入历史记录：在底部时继续跟随
watch(
  () => props.records.length,
  () => {
    if (restoringScroll) return
    if (stickToBottom.value) scrollToBottom()
  }
)

function handleInput(event) {
  emit('update:modelValue', event.target.value)
  autosizeInput(event.target)
}

// 输入框随内容增高（多行），超出上限后在框内滚动。
// 先归零再读 scrollHeight，否则删除内容时高度不会回落。
const INPUT_MAX_HEIGHT = 140

function autosizeInput(el) {
  if (!el || el.tagName !== 'TEXTAREA') return
  el.style.height = 'auto'
  const next = Math.min(el.scrollHeight, INPUT_MAX_HEIGHT)
  el.style.height = next + 'px'
  el.style.overflowY = el.scrollHeight > INPUT_MAX_HEIGHT ? 'auto' : 'hidden'
}

function resetInputHeight() {
  const el = inputRef.value
  if (el && el.tagName === 'TEXTAREA') {
    el.style.height = 'auto'
    el.style.overflowY = 'hidden'
  }
}

// 程序写入的内容（编辑历史消息、点卡片预填指令）不经过 @input，需要手动同步高度
watch(
  () => props.modelValue,
  (value) => {
    if (!value) { resetInputHeight(); return }
    nextTick(() => autosizeInput(inputRef.value))
  }
)

// 中文输入法组合期间按回车不发送；生成中按回车 = 先停当前轮再发新问题
// 中文输入法组合期间按回车不发送。
// 回答进行中按回车 = 把问题排进队列（一条一条执行），不再"先停再发"。
// Enter 发送；Shift+Enter 交给 textarea 自己换行。
function handleEnter(e) {
  if (e.isComposing) return
  if (e.shiftKey) return
  e.preventDefault()
  if (!(props.modelValue || '').trim() && !props.images.length) return
  emit('send')
}
</script>

<template>
  <div class="chat-panel">
    <!-- 正文与刻度轨共用一个定位容器：刻度轨只覆盖对话区，不会压到输入框 -->
    <div class="body-wrap">
    <div class="drawer-body" ref="bodyRef" @scroll="handleScroll" @dragover.prevent @drop.prevent="handleDrop">
    <div v-if="loadingOlder" class="loading-older">加载更早的记录…</div>

    <!-- 空状态提示 -->
    <div v-if="records.length === 0 && !streaming" class="drawer-empty">
      <div class="empty-avatar">✦</div>
      <p>你好，我是校园办公助手</p>
      <p class="sub">可以问我设备位置、制度规范等问题</p>
    </div>

    <!-- 历史记录：每轮一个用户气泡 + 一个回答气泡 -->
    <div
      v-for="(m, i) in records"
      :key="m.id || ('r' + i)"
      class="turn"
      :data-turn-index="i"
    >
      <div v-if="m.user_message" class="msg user">
        <div class="msg-inner">
          <div class="msg-bubble">{{ m.user_message }}</div>
          <div class="msg-actions">
            <button class="msg-action" title="重新发送（替换这一轮及其之后）" @click="emit('resend', m.id, m.user_message)">
              <svg class="act-icon" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M3 12a9 9 0 1 1 3 6.7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
                <path d="M3 22v-6h6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </button>
            <button class="msg-action" title="重新编辑（改完再发会替换这一轮及其之后）" @click="editMessage(m)">
              <svg class="act-icon" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </button>
            <button
              class="msg-action"
              :class="{ copied: copiedKey === 'u' + i }"
              :title="copiedKey === 'u' + i ? '已复制' : '复制'"
              @click="copyMessage('u' + i, m.user_message)"
            >
              <svg v-if="copiedKey === 'u' + i" class="act-icon" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M20 6 9 17l-5-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
              <svg v-else class="act-icon" viewBox="0 0 24 24" aria-hidden="true">
                <rect x="9" y="9" width="12" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="2" />
                <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" fill="none" stroke="currentColor" stroke-width="2" />
              </svg>
            </button>
          </div>
        </div>
      </div>
      <div v-if="m.attachments && m.attachments.length" class="msg user">
        <div class="msg-attachments">
          <ImageThumb
            v-for="attachment in m.attachments"
            :key="attachment.file_id"
            :file-id="attachment.file_id"
            :name="attachment.name"
            :size="attachment.size"
            @preview="previewUrl = $event"
          />
        </div>
      </div>
      <div v-if="m.output || m.thinking || (m.tools && m.tools.length) || (m.grounding && m.grounding.status && m.grounding.status !== 'skipped') || (m.pending_actions && m.pending_actions.length) || hasWidgets(m.widgets) || m.stopped" class="msg assistant">
        <div class="msg-inner">
          <ThinkingBlock
            :thinking="m.thinking || ''"
            :tools="m.tools || []"
            :sources="m.sources || []"
            :grounding="m.grounding || null"
            :trace="m.trace || null"
            :has-answer="Boolean(m.output)"
          />
          <div v-if="m.output" class="msg-bubble md-body" v-html="renderMarkdown(m.output)" />
          <div v-if="m.output" class="msg-actions">
            <button
              class="msg-action"
              :class="{ copied: copiedKey === 'a' + i }"
              :title="copiedKey === 'a' + i ? '已复制' : '复制'"
              @click="copyMessage('a' + i, m.output)"
            >
              <svg v-if="copiedKey === 'a' + i" class="act-icon" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M20 6 9 17l-5-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
              <svg v-else class="act-icon" viewBox="0 0 24 24" aria-hidden="true">
                <rect x="9" y="9" width="12" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="2" />
                <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" fill="none" stroke="currentColor" stroke-width="2" />
              </svg>
            </button>
          </div>
          <div v-if="m.stopped" class="msg-stopped">已停止</div>

          <!-- 界面动作：Agent 把界面带到了哪里（位置文字来自后端清单） -->
          <div v-if="m.uiActions && m.uiActions.length" class="nav-list">
            <NavCard v-for="action in m.uiActions" :key="action.id" :item="action" />
          </div>

          <!-- 审批卡片：写操作挂起后在这里确认；状态由卡片自己原地更新 -->
          <div v-if="m.pending_actions && m.pending_actions.length" class="hitl-list">
            <HitlApprovalCard
              v-for="card in m.pending_actions"
              :key="card.action_id || card.tool_name"
              :card="card"
            />
          </div>

          <!-- 可视化卡片：历史记录里由 widgets 原样恢复，纯 Vue 组件重新渲染 -->
          <div v-if="hasWidgets(m.widgets)" class="widget-list">
            <WidgetRenderer
              v-for="card in m.widgets"
              :key="card.key || card.widget_id"
              :widget="card"
              @pick="handleWidgetPick"
            />
          </div>

        </div>
      </div>
    </div>

    <!-- 正在进行的文档修改 / 新建生成 -->
    <div v-if="editing" class="turn">
      <div class="msg user">
        <div class="msg-bubble">{{ editing.question }}</div>
      </div>
      <div class="msg assistant">
        <div class="msg-inner">
          <div v-if="editing.text" class="msg-bubble md-body">
            <div v-html="renderMarkdown(editing.text)" />
            <span class="cursor">▍</span>
          </div>
          <div v-else class="msg-bubble typing">正在处理文档…</div>
          <div v-if="editing.tools.length" class="tool-list">
            <ToolCallCard v-for="tool in editing.tools" :key="tool.id" :tool="tool" />
          </div>
        </div>
      </div>
    </div>

    <!-- 正在流式输出的一轮 -->
    <div v-if="streaming" class="turn" :data-turn-index="records.length">
      <div v-if="streaming.question" class="msg user">
        <div class="msg-bubble">{{ streaming.question }}</div>
      </div>
      <div v-if="streaming.images && streaming.images.length" class="msg user">
        <div class="msg-attachments">
          <img
            v-for="image in streaming.images"
            :key="image.url"
            class="msg-image"
            :src="image.url"
            :alt="image.name"
            @click="previewUrl = image.url"
          />
        </div>
      </div>
      <div class="msg assistant">
        <div class="msg-inner">
          <ThinkingBlock
            :thinking="streaming.thinking || ''"
            :tools="streaming.tools || []"
            :trace="streaming.trace || null"
            :streaming="true"
            :has-answer="Boolean(streaming.text)"
          />
          <div
            v-if="streaming.text"
            class="msg-bubble md-body"
          >
            <div v-html="renderMarkdown(streaming.text)" />
            <span class="cursor">▍</span>
          </div>
          <div
            v-else-if="!streaming.thinking && !(streaming.tools && streaming.tools.length) && !(streaming.pendingActions && streaming.pendingActions.length) && !hasWidgets(streaming.widgets)"
            class="msg-bubble typing"
          >
            正在思考…
          </div>
          <!-- 正在打开的目标位置：回答还在流式输出，卡片已经可以点 -->
          <div v-if="streaming.uiActions && streaming.uiActions.length" class="nav-list">
            <NavCard v-for="action in streaming.uiActions" :key="action.id" :item="action" />
          </div>
          <!-- 本轮挂起的审批：流式期间就能确认，不必等回答输出完 -->
          <div v-if="streaming.pendingActions && streaming.pendingActions.length" class="hitl-list">
            <HitlApprovalCard
              v-for="card in streaming.pendingActions"
              :key="card.action_id || card.tool_name"
              :card="card"
            />
          </div>
          <!-- 可视化卡片：ui_widget 推一张渲染一张，正文继续流式输出 -->
          <div v-if="hasWidgets(streaming.widgets)" class="widget-list">
            <WidgetRenderer
              v-for="card in streaming.widgets"
              :key="card.key || card.widget_id"
              :widget="card"
              @pick="handleWidgetPick"
            />
          </div>
        </div>
      </div>
    </div>

    <!-- 错误提示 -->
    <div v-if="streamError" class="msg assistant">
      <div class="msg-bubble error">{{ streamError }}</div>
    </div>
  </div>

    <!-- 右侧刻度轨：默认只剩细刻度，悬停展开目录卡片，点击平滑跳到该轮 -->
    <TurnRail
      v-if="railItems.length >= 2"
      :items="railItems"
      :scroll-root="bodyRef"
      :session-key="sessionKey"
      :has-more="hasMore"
      :loading-older="loadingOlder"
      :load-older="loadOlderWithScrollRestore"
    />
    </div>

  <div class="drawer-input">
    <!-- 排队中、尚未执行的消息：可立即发送（中断当前轮、丢弃它前面的）或移除 -->
    <div v-if="queue.length" class="queue-panel">
      <span class="queue-title">排队中 {{ queue.length }} 条</span>
      <div v-for="item in queue" :key="item.id" class="queue-row">
        <span class="queue-text" :title="item.displayText">
          <img v-if="item.previews?.length" :src="item.previews[0].url" class="queue-thumb" alt="" />
          {{ item.displayText || '（图片）' }}
        </span>
        <button class="queue-btn" @click="emit('send-now', item.id)">立即发送</button>
        <button class="queue-btn remove" title="移出队列" @click="emit('remove-queued', item.id)">✕</button>
      </div>
    </div>

    <!-- 选中的文档：之后的输入会被当作修改指令 -->
    <div v-if="currentFile" class="file-chip">
      <span class="chip-name" :title="currentFile.original_name">{{ currentFile.original_name }}</span>
      <button class="close-btn" title="取消选择" @click="emit('clear-file')">✕</button>
    </div>

    <!-- 生成文档模式：之后的输入会被当作生成需求 -->
    <div v-if="draftMode" class="file-chip">
      <span class="chip-name">当前：生成{{ typeLabel }}</span>
      <label class="template-toggle">
        <input
          type="checkbox"
          :checked="useTemplate"
          @change="emit('update:useTemplate', $event.target.checked)"
        />
        套用浙科大模板
      </label>
      <button class="close-btn" title="退出生成模式" @click="emit('clear-draft')">✕</button>
    </div>

    <p v-if="voiceError" class="voice-error">{{ voiceError }}</p>

    <!-- 待发送的图片：缩略图 chip，可单张删除 -->
    <div v-if="images.length" class="image-chips">
      <div v-for="image in images" :key="image.key" class="image-chip" :class="{ failed: image.error }">
        <img v-if="image.url" :src="image.url" :alt="image.name" />
        <span v-if="image.uploading" class="chip-loading">上传中…</span>
        <span v-else-if="image.error" class="chip-error">{{ image.error }}</span>
        <button class="chip-remove" title="移除图片" @click="emit('remove-image', image)">✕</button>
      </div>
    </div>

    <div class="input-row">
      <input
        ref="fileInput"
        type="file"
        accept=".docx,.xlsx,.pptx,.pdf,.jpg,.jpeg,.png,.webp"
        class="file-hidden"
        @change="handleFileChange"
      />
      <input
        ref="imageInput"
        type="file"
        accept="image/jpeg,image/png,image/webp"
        multiple
        class="file-hidden"
        @change="handleImageChange"
      />
      <!-- 一个「＋」管理所有上传：点开菜单选类型（文档 / 图片） -->
      <div v-if="showUpload" class="upload-wrap">
        <button
          class="upload"
          :disabled="uploadMenuDisabled"
          :title="uploadMenuDisabled ? '' : '上传文件'"
          @click="toggleUploadMenu"
        >
          {{ uploading ? '…' : '＋' }}
        </button>
        <div v-if="uploadMenuOpen" class="upload-backdrop" @click="uploadMenuOpen = false"></div>
        <div v-if="uploadMenuOpen" class="upload-menu">
          <button v-if="canPickFile" class="upload-item" @click="pickFile">
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
              <path d="M14 2v6h6" />
              <path d="M12 11v6" />
              <path d="M9 14h6" />
            </svg>
            上传文档
          </button>
          <button v-if="canPickImage" class="upload-item" @click="pickImage">
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="3" y="5" width="18" height="14" rx="2" />
              <circle cx="8.5" cy="10" r="1.5" />
              <path d="m21 15-5-5L5 21" />
            </svg>
            发送图片
          </button>
        </div>
      </div>

      <div class="input-wrap" :class="{ recording: voiceRecording }">
        <textarea
          ref="inputRef"
          :value="modelValue"
          rows="1"
          placeholder="输入你的问题…"
          @input="handleInput"
          @keydown.enter="handleEnter"
          @paste="handlePaste"
        ></textarea>
        <span v-if="voiceRecording" class="recording-badge">{{ voiceSeconds }}s</span>
        <button
          v-if="voiceSupported"
          class="mic"
          :class="{ recording: voiceRecording, busy: voiceTranscribing }"
          :disabled="sending || !!editing || uploading || voiceTranscribing"
          :title="voiceRecording ? '结束录音' : voiceTranscribing ? '正在转写' : '语音输入'"
          @click="voiceRecording ? stopVoice() : startVoice()"
        >
          <svg
            v-if="!voiceRecording && !voiceTranscribing"
            viewBox="0 0 24 24"
            width="16"
            height="16"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <rect x="9" y="3" width="6" height="11" rx="3" />
            <path d="M5 11a7 7 0 0 0 14 0" />
            <line x1="12" y1="18" x2="12" y2="21" />
          </svg>
          <span v-else-if="voiceRecording" class="stop-square"></span>
          <span v-else class="spinner"></span>
        </button>
      </div>
      <button
        v-if="sending"
        class="stop"
        title="停止回答"
        @click="emit('stop')"
      >
        <span class="stop-square"></span>
      </button>
      <!-- 上下文用量小圆圈：放在发送按钮左侧，点开显示明细 -->
      <ContextUsage :usage="contextUsage" />
      <button class="send queue-mode" :disabled="!!editing || imageUploading || (!modelValue.trim() && !images.length)" @click="emit('send')">{{ running ? '排队' : '发送' }}</button>    </div>
    </div>
  </div>

  <!-- 大图预览 -->
  <div v-if="previewUrl" class="image-preview" @click="previewUrl = ''">
    <img :src="previewUrl" alt="图片预览" @click.stop />
  </div>
</template>

<style scoped>
.chat-panel {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
}
.drawer-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  scrollbar-width: thin;
  scrollbar-color: rgba(100, 116, 139, 0.45) transparent;
}
.drawer-body::-webkit-scrollbar { width: 6px; }
.drawer-body::-webkit-scrollbar-track { background: transparent; }
.drawer-body::-webkit-scrollbar-thumb {
  background: rgba(100, 116, 139, 0.45);
  border-radius: 3px;
}
.drawer-body::-webkit-scrollbar-thumb:hover { background: rgba(148, 163, 184, 0.65); }
.loading-older {
  padding: 4px 0;
  text-align: center;
  font-size: 12px;
  color: #64748b;
}

.drawer-empty {
  flex: 1;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  text-align: center; gap: 8px;
}
.empty-avatar {
  width: 56px; height: 56px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  font-size: 24px; color: #fff;
  background: linear-gradient(135deg, #2563eb, #06b6d4);
  margin-bottom: 8px;
}
.drawer-empty p { margin: 0; font-size: 14px; color: #cbd5e1; }
.drawer-empty .sub { font-size: 12px; color: #64748b; }

/* 一轮对话 */
.turn { display: flex; flex-direction: column; gap: 8px; }

.msg { display: flex; }
.msg.user { justify-content: flex-end; }
.msg.assistant { justify-content: flex-start; }
.msg-inner { display: flex; flex-direction: column; gap: 4px; max-width: 90%; }
.msg.user .msg-inner { align-items: flex-end; max-width: 85%; }
.msg-bubble {
  max-width: 100%;
  padding: 10px 14px;
  font-size: 14px;
  line-height: 1.6;
  border-radius: 10px;
  word-break: break-word;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.msg.user .msg-bubble { background: #2563eb; color: #fff; border-bottom-right-radius: 2px; }
.msg.assistant .msg-bubble { background: #1e293b; color: #e2e8f0; border-bottom-left-radius: 2px; }
.msg-bubble.md-body {
  white-space: normal;
  padding: 12px 15px;
  line-height: 1.68;
  color: #dbe4f0;
}
.msg-bubble.md-body :deep(.md-p) {
  margin: 0 0 8px;
}
.msg-bubble.md-body :deep(.md-p:last-child),
.msg-bubble.md-body :deep(.md-list:last-child),
.msg-bubble.md-body :deep(.md-code:last-child),
.msg-bubble.md-body :deep(.md-table-wrap:last-child),
.msg-bubble.md-body :deep(.md-quote:last-child) {
  margin-bottom: 0;
}
.msg-bubble.md-body :deep(.md-h2),
.msg-bubble.md-body :deep(.md-h3),
.msg-bubble.md-body :deep(.md-h4) {
  margin: 12px 0 6px;
  font-weight: 600;
  line-height: 1.4;
  color: #f8fafc;
}
.msg-bubble.md-body :deep(.md-h2:first-child),
.msg-bubble.md-body :deep(.md-h3:first-child),
.msg-bubble.md-body :deep(.md-h4:first-child) {
  margin-top: 0;
}
.msg-bubble.md-body :deep(.md-h2) {
  font-size: 15px;
  padding-bottom: 4px;
  border-bottom: 1px solid rgba(100, 116, 139, 0.28);
}
.msg-bubble.md-body :deep(.md-h3) {
  font-size: 14.5px;
  padding-left: 8px;
  border-left: 3px solid #22d3ee;
}
.msg-bubble.md-body :deep(.md-h4) {
  font-size: 14px;
  color: #cbd5e1;
}
.msg-bubble.md-body :deep(strong) {
  color: #f8fafc;
  font-weight: 600;
}
.msg-bubble.md-body :deep(em) {
  color: #cbd5e1;
}
.msg-bubble.md-body :deep(a) {
  color: #38bdf8;
  text-decoration: none;
}
.msg-bubble.md-body :deep(a:hover) {
  text-decoration: underline;
}
.msg-bubble.md-body :deep(.md-list) {
  margin: 4px 0 8px;
  padding-left: 20px;
}
.msg-bubble.md-body :deep(.md-list li) {
  margin: 3px 0;
}
.msg-bubble.md-body :deep(.md-list li::marker) {
  color: #38bdf8;
}
.msg-bubble.md-body :deep(.md-list .md-list) {
  margin: 3px 0;
}
.msg-bubble.md-body :deep(.md-quote) {
  margin: 8px 0;
  padding: 6px 10px;
  border-left: 3px solid #22d3ee;
  border-radius: 0 6px 6px 0;
  background: rgba(15, 23, 42, 0.45);
  color: #cbd5e1;
  font-size: 13.5px;
}
.msg-bubble.md-body :deep(.md-hr) {
  margin: 10px 0;
  border: none;
  border-top: 1px solid rgba(100, 116, 139, 0.3);
}
.msg-bubble.md-body :deep(.md-inline) {
  padding: 1px 5px;
  margin: 0 1px;
  border-radius: 4px;
  background: rgba(15, 23, 42, 0.78);
  border: 1px solid rgba(100, 116, 139, 0.25);
  color: #7dd3fc;
  font-size: 12.5px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.msg-bubble.md-body :deep(.md-code) {
  margin: 8px 0;
  border-radius: 8px;
  background: #0f172a;
  border: 1px solid rgba(100, 116, 139, 0.3);
  overflow: hidden;
}
.msg-bubble.md-body :deep(.md-code-head) {
  padding: 4px 10px;
  font-size: 11px;
  color: #94a3b8;
  background: rgba(30, 41, 59, 0.75);
  border-bottom: 1px solid rgba(100, 116, 139, 0.25);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.msg-bubble.md-body :deep(.md-code pre) {
  margin: 0;
  padding: 10px 12px;
  overflow-x: auto;
  font-size: 12.5px;
  line-height: 1.55;
  color: #e2e8f0;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  white-space: pre;
}
.msg-bubble.md-body :deep(.md-table-wrap) {
  margin: 8px 0;
  overflow-x: auto;
  border-radius: 8px;
  border: 1px solid rgba(100, 116, 139, 0.3);
}
.msg-bubble.md-body :deep(.md-table) {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.msg-bubble.md-body :deep(.md-table th),
.msg-bubble.md-body :deep(.md-table td) {
  padding: 6px 10px;
  border-bottom: 1px solid rgba(100, 116, 139, 0.22);
  vertical-align: top;
}
.msg-bubble.md-body :deep(.md-table th) {
  background: rgba(15, 23, 42, 0.85);
  color: #f1f5f9;
  font-weight: 600;
  white-space: nowrap;
}
.msg-bubble.md-body :deep(.md-table td) {
  min-width: 72px;
  white-space: normal;
}
.msg-bubble.md-body :deep(.md-table tbody tr:nth-child(even)) {
  background: rgba(15, 23, 42, 0.35);
}
.msg-bubble.md-body :deep(.md-table tbody tr:last-child td) {
  border-bottom: none;
}
.msg-bubble.error { background: rgba(127, 29, 29, 0.5); color: #fecaca; }
.msg-bubble.typing { color: #94a3b8; }

/* 气泡操作行：悬停才出现；触屏没有 hover，常显 */
.msg-actions {
  display: flex;
  gap: 2px;
  opacity: 0;
  transition: opacity 0.15s ease;
}
.msg:hover .msg-actions { opacity: 1; }
.msg-action {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  padding: 0;
  color: #94a3b8;
  background: transparent;
  border: none;
  border-radius: 6px;
  cursor: pointer;
  transition: color 0.15s, background 0.15s;
}
.msg-action:hover { color: #e2e8f0; background: rgba(148, 163, 184, 0.14); }
.msg-action.copied { color: #4ade80; }
.act-icon { width: 15px; height: 15px; display: block; }
.msg.user .msg-action { color: #94a3b8; }
@media (hover: none) {
  .msg-actions { opacity: 1; }
}

/* 对话区定位上下文：右侧刻度轨按它绝对定位 */
.chat-panel { position: relative; }
/* 正文与刻度轨的公共容器：刻度轨只覆盖这一段，不压输入框 */
.body-wrap {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

/* 排队面板：输入框上方，列出尚未执行的消息 */
.queue-panel {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 6px 10px;
  border-bottom: 1px solid rgba(100, 116, 139, 0.25);
  font-size: 12px;
  color: #94a3b8;
}
.queue-title { color: #64748b; }
.queue-row {
  display: flex;
  align-items: center;
  gap: 6px;
}
.queue-text {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.queue-thumb {
  width: 22px;
  height: 22px;
  object-fit: cover;
  border-radius: 4px;
  flex-shrink: 0;
}
.queue-btn {
  flex-shrink: 0;
  padding: 2px 8px;
  font-size: 11px;
  color: #7dd3fc;
  background: rgba(37, 99, 235, 0.15);
  border: 1px solid rgba(37, 99, 235, 0.4);
  border-radius: 999px;
  cursor: pointer;
}
.queue-btn:hover { color: #fff; border-color: #2563eb; }
.queue-btn.remove {
  color: #94a3b8;
  background: transparent;
  border-color: rgba(100, 116, 139, 0.35);
}
.queue-btn.remove:hover { color: #fca5a5; border-color: #ef4444; }
.msg-sources {
  font-size: 11px;
  line-height: 1.5;
  color: #64748b;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.sources-label { color: #475569; }
.source-item { display: block; color: #7dd3fc; overflow-wrap: anywhere; }
.source-item a { color: #7dd3fc; text-decoration: none; }
.source-item a:hover { text-decoration: underline; }
.source-low {
  margin-left: 6px;
  padding: 0 4px;
  border-radius: 4px;
  font-size: 11px;
  color: #94a3b8;
  border: 1px solid #475569;
}

/* 流式输出光标 */
.cursor {
  display: inline-block;
  margin-left: 2px;
  color: #22d3ee;
  animation: blink 1s step-end infinite;
}
@keyframes blink { 50% { opacity: 0; } }

.drawer-input {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border-top: 1px solid rgba(100, 116, 139, 0.3);
}
.input-row { display: flex; gap: 8px; align-items: flex-end; }
/* 上下文用量圆圈比输入框矮，底对齐会显得偏低，往上提几像素 */
.input-row :deep(.usage-dot) { margin-bottom: 5px; }
.file-hidden { display: none; }

/* 上传：一个「＋」按钮 + 弹出菜单（文档 / 图片） */
.upload-wrap { position: relative; display: flex; }
.upload {
  width: 38px;
  height: 40px;
  font-size: 16px;
  color: #cbd5e1;
  background: rgba(30, 41, 59, 0.8);
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 8px;
  cursor: pointer;
}
.upload:hover { color: #fff; border-color: #2563eb; }
.upload:disabled { opacity: 0.4; cursor: not-allowed; }
.upload-backdrop {
  position: fixed;
  inset: 0;
  z-index: 40;
}
.upload-menu {
  position: absolute;
  bottom: calc(100% + 6px);
  left: 0;
  z-index: 41;
  display: flex;
  flex-direction: column;
  min-width: 132px;
  padding: 4px;
  background: #1e293b;
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 8px;
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);
}
.upload-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  font-size: 13px;
  color: #cbd5e1;
  text-align: left;
  background: transparent;
  border: none;
  border-radius: 6px;
  cursor: pointer;
}
.upload-item:hover { color: #fff; background: rgba(37, 99, 235, 0.25); }
.upload-item svg { flex-shrink: 0; }

/* 语音输入：麦克风收进输入框右侧，不额外占一格。
   这里刻意不用 flex：flex 的 stretch 会把空输入框拉高，自动撑高就失效了 */
.input-wrap {
  position: relative;
  flex: 1;
  min-width: 0;
}
.drawer-input .input-wrap textarea {
  display: block;
  width: 100%;
  padding-right: 42px;
}
.drawer-input .input-wrap.recording textarea {
  padding-right: 76px;
}
.mic {
  position: absolute;
  bottom: 6px;
  right: 6px;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  padding: 0;
  color: #94a3b8;
  background: transparent;
  border: none;
  border-radius: 6px;
  cursor: pointer;
  transition: color 0.15s, background 0.15s;
}
.mic:hover {
  color: #e2e8f0;
  background: rgba(148, 163, 184, 0.14);
}
.mic:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.mic.recording {
  color: #fff;
  background: rgba(220, 38, 38, 0.9);
  animation: mic-pulse 1.4s ease-in-out infinite;
}
.mic.recording:hover {
  background: rgba(220, 38, 38, 1);
}
.stop-square {
  width: 9px;
  height: 9px;
  border-radius: 2px;
  background: #fff;
}
.spinner {
  width: 14px;
  height: 14px;
  border: 2px solid rgba(226, 232, 240, 0.3);
  border-top-color: #e2e8f0;
  border-radius: 50%;
  animation: mic-spin 0.8s linear infinite;
}
@keyframes mic-spin {
  to { transform: rotate(360deg); }
}
@keyframes mic-pulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(248, 113, 113, 0.45); }
  50% { box-shadow: 0 0 0 4px rgba(248, 113, 113, 0); }
}
.recording-badge {
  position: absolute;
  bottom: 16px;
  right: 38px;
  font-size: 11px;
  color: #fca5a5;
  font-variant-numeric: tabular-nums;
  pointer-events: none;
}
.voice-error {
  margin: 0 0 8px;
  padding: 6px 10px;
  font-size: 12px;
  color: #fca5a5;
  background: rgba(127, 29, 29, 0.35);
  border: 1px solid rgba(248, 113, 113, 0.25);
  border-radius: 6px;
}

.file-chip {
  display: flex;
  align-items: center;
  gap: 8px;
  align-self: flex-start;
  max-width: 100%;
  padding: 4px 8px;
  font-size: 12px;
  color: #cbd5e1;
  background: rgba(37, 99, 235, 0.18);
  border: 1px solid rgba(37, 99, 235, 0.5);
  border-radius: 6px;
}
.chip-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.template-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: auto;
  margin-right: 6px;
  font-size: 11px;
  color: #cbd5e1;
  cursor: pointer;
  white-space: nowrap;
}
.template-toggle input { accent-color: #38bdf8; cursor: pointer; }
.file-chip button {
  color: #94a3b8;
  background: none;
  border: none;
  cursor: pointer;
  font-size: 12px;
}
.file-chip button:hover { color: #fff; }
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


.tool-list { display: flex; flex-direction: column; gap: 4px; }
/* 界面动作卡片：可能一轮出现多条（先选楼栋再拖时间轴），同样纵向排列 */
.nav-list { display: flex; flex-direction: column; gap: 4px; }
/* 审批卡片：一轮可能有多个写操作被挂起，逐张纵向排列 */
.hitl-list { display: flex; flex-direction: column; gap: 6px; }
/* 可视化卡片：课表/图表较高，卡片之间留大一点的间距 */
.widget-list { display: flex; flex-direction: column; gap: 8px; }
.drawer-input textarea {
  flex: 1;
  min-height: 40px;
  max-height: 140px;
  padding: 9px 12px;
  font-family: inherit;
  font-size: 14px;
  line-height: 20px;
  color: #e2e8f0;
  background: rgba(30, 41, 59, 0.7);
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 8px;
  outline: none;
  resize: none;
  overflow-y: hidden;
}
.drawer-input textarea:focus { border-color: #2563eb; }
.drawer-input textarea::placeholder { color: #475569; }
.send {
  padding: 10px 16px;
  font-size: 14px; color: #fff;
  background: #2563eb; border: none; border-radius: 8px; cursor: pointer;
}
.send:hover { opacity: 0.9; }
.send:disabled { opacity: 0.5; cursor: not-allowed; }
.stop {
  display: flex; align-items: center; justify-content: center;
  width: 38px; height: 38px; padding: 0;
  background: rgba(239, 68, 68, 0.16);
  border: 1px solid rgba(248, 113, 113, 0.5);
  border-radius: 8px; cursor: pointer;
}
.stop:hover { background: rgba(239, 68, 68, 0.3); }
.msg-stopped {
  margin-top: 6px;
  font-size: 12px;
  color: #94a3b8;
}

/* 图片附件 */
.msg-attachments { display: flex; flex-wrap: wrap; gap: 6px; max-width: 80%; }
.msg-image {
  width: 84px;
  height: 84px;
  object-fit: cover;
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 8px;
  cursor: zoom-in;
}
.image-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}
.image-chip {
  position: relative;
  width: 64px;
  height: 64px;
  overflow: hidden;
  background: #0f172a;
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 8px;
}
.image-chip img { width: 100%; height: 100%; object-fit: cover; display: block; }
.image-chip.failed { border-color: rgba(248, 113, 113, 0.6); }
.chip-loading,
.chip-error {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 4px;
  font-size: 10px;
  line-height: 1.3;
  text-align: center;
  color: #cbd5e1;
  background: rgba(2, 6, 23, 0.6);
}
.chip-error { color: #fca5a5; }
.chip-remove {
  position: absolute;
  top: 2px;
  right: 2px;
  width: 18px;
  height: 18px;
  padding: 0;
  font-size: 10px;
  line-height: 18px;
  color: #fff;
  background: rgba(2, 6, 23, 0.75);
  border: none;
  border-radius: 50%;
  cursor: pointer;
}

.image-preview {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 32px;
  background: rgba(2, 6, 23, 0.88);
  cursor: zoom-out;
}
.image-preview img {
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
  border-radius: 8px;
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.6);
}
</style>
