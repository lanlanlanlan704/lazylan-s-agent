// 对话模块的状态与逻辑：发送问题、接收流式回答、加载历史消息。
// 不操作 DOM，滚动由 ChatPanel 负责。
//
// 消息队列：一轮进行中还能继续发，入队后由 pump 逐条执行；
// 「立即发送」会中断当前轮并丢弃目标项之前的排队项，让目标项马上执行。

import { ref } from 'vue'
import { chatStream, fetchContextUsage, fetchPendingActions, fetchSessionMessages, stopChat } from '../js/api'
import { normalizeCard } from '../hitl/useHitlCard'
import { runAction } from '../ui/executor'
import { isScheduleWriteTool, notifyScheduleChanged } from '../ui/dataSync'
import { buildUiContext, rememberFeedback, takeFeedback } from '../ui/useUiBridge'
import { mergeWidgets } from '../widgets/useWidget'

const PAGE_SIZE = 20

let queueSeed = 0

// 历史消息里的审批卡片统一补全字段，并按 action_id 去重：
// 后端 pending_actions 与 SSE confirm_required 是同一份 card_of() 结构，合并规则一致。
function mergePendingActions(current, extra) {
  const cards = Array.isArray(current) ? [...current] : []
  const seen = new Set(cards.filter((card) => card.action_id).map((card) => card.action_id))
  for (const raw of Array.isArray(extra) ? extra : []) {
    const card = normalizeCard(raw)
    if (!card.action_id || seen.has(card.action_id)) continue
    seen.add(card.action_id)
    cards.push(card)
  }
  return cards
}

function withPendingActions(item) {
  return {
    ...item,
    pending_actions: mergePendingActions([], item.pending_actions),
    // 历史消息的 Generative UI 卡片：统一规范化并按 widget_id / 内容签名去重，
    // 旧记录没有该字段时为空数组
    widgets: mergeWidgets([], item.widgets)
  }
}

export function useChat() {
  // 空字符串表示新对话，第一条消息时由后端创建会话
  const currentSessionId = ref('')
  const records = ref([])
  const streaming = ref(null)
  const input = ref('')
  const sending = ref(false)
  const streamError = ref('')
  const hasMore = ref(false)
  const loadingOlder = ref(false)
  // 上下文用量：{ used_tokens, threshold_tokens, window_tokens, breakdown, compressed_at }
  const contextUsage = ref(null)
  // 排队等待执行的消息：{ id, text, displayText, imageIds, previews }
  const queue = ref([])

  // 当前轮的取消控制：controller 断开 SSE，turnId 用于调停止接口
  let controller = null
  let sendingPromise = null
  let finishSending = null
  let stopped = false
  let turnId = null
  // 泵是否在跑；暂停时当前轮结束后不取下一条（立即发送重排队列期间用）
  let pumping = false
  let paused = false
  // 当前泵的完成 Promise：立即发送要等旧泵退出后再起新泵
  let pumpDone = Promise.resolve()

  function releasePreviews(previews) {
    for (const preview of previews || []) {
      if (preview.url) URL.revokeObjectURL(preview.url)
    }
  }

  function clearQueue() {
    for (const entry of queue.value) releasePreviews(entry.previews)
    queue.value = []
  }

  function startNew() {
    if (busy()) return
    clearQueue()
    records.value = []
    currentSessionId.value = ''
    hasMore.value = false
    streamError.value = ''
    refreshUsage()
  }

  // 拉取当前会话的上下文用量；新会话（还没有 session_id）也显示一个起始基线，
  // 让用户点开就知道模型窗口有多大、现在用掉多少。失败时静默，不打断对话。
  async function refreshUsage() {
    if (!currentSessionId.value) {
      // 空对话：不需要后端，按“还没发送任何消息”的占位显示
      contextUsage.value = {
        used_tokens: 0,
        threshold_tokens: 0,
        window_tokens: 0,
        breakdown: { summary: 0, history: 0, system_and_tools: 0 },
        compressed_at: null,
        estimated: true,
        empty: true
      }
      return
    }
    try {
      const res = await fetchContextUsage(currentSessionId.value)
      if (res.code === 0) contextUsage.value = res.data
    } catch (e) {
      // 用量指示只是辅助信息，失败不提示
    }
  }

  async function loadSession(session) {
    if (busy()) return false

    const res = await fetchSessionMessages(session.session_id, PAGE_SIZE)
    if (res.code !== 0) {
      streamError.value = res.message || '加载会话失败'
      return false
    }

    // 切到别的会话：排队中的消息属于旧上下文，直接清掉
    clearQueue()
    records.value = res.data.items.map(withPendingActions)
    currentSessionId.value = session.session_id
    hasMore.value = res.data.has_more
    streamError.value = ''
    // 历史里的卡片状态可能已被处理：用 pending 列表校正，避免显示可点的死按钮
    await syncPendingActions()
    await refreshUsage()
    return true
  }

  // 用待处理列表校正历史卡片：pending 但已不在待办列表里的，说明已被处理或过期，
  // 拆掉按钮防止对着死卡片点确认；待办列表里有、历史消息里没有的（如历史分页未覆盖）补挂上去。
  async function syncPendingActions() {
    if (!currentSessionId.value) return
    let res
    try {
      res = await fetchPendingActions({ sessionId: currentSessionId.value })
    } catch (e) {
      return // 只做校正，失败不打断对话
    }
    if (!res || res.code !== 0) return
    const items = Array.isArray(res.data?.items) ? res.data.items : []
    const pendingIds = new Set(items.map((item) => item.action_id).filter(Boolean))

    const known = new Set()
    for (const record of records.value) {
      for (const card of record.pending_actions || []) {
        if (card.action_id) known.add(card.action_id)
        card.stale = card.status === 'pending' && !pendingIds.has(card.action_id)
      }
    }

    const missing = items.filter((item) => item.action_id && !known.has(item.action_id))
    if (!missing.length || !records.value.length) return
    // 补到最近一条消息上：历史分页没覆盖到的那张卡也不至于丢
    const last = records.value[records.value.length - 1]
    last.pending_actions = mergePendingActions(last.pending_actions, missing)
  }

  // 返回是否真的前插了更早的记录，供滚动位置恢复使用
  async function loadOlder() {
    if (
      !currentSessionId.value ||
      !hasMore.value ||
      loadingOlder.value ||
      records.value.length === 0
    ) {
      return false
    }

    loadingOlder.value = true
    try {
      const res = await fetchSessionMessages(
        currentSessionId.value,
        PAGE_SIZE,
        records.value[0].id
      )
      if (res.code !== 0) return false

      if (res.data.items.length) {
        records.value = [...res.data.items.map(withPendingActions), ...records.value]
        hasMore.value = res.data.has_more
        // 翻出来的旧卡片同样要和待办列表对一次：已处理的卡片不能再显示可点按钮
        await syncPendingActions()
        return true
      }

      hasMore.value = false
      return false
    } finally {
      loadingOlder.value = false
    }
  }

  // 停止当前轮：先断开 SSE，再通知后端兜底；等本地收尾后才算结束。
  // 队列不受影响：泵会接着执行下一条（除非正处于立即发送的暂停期）。
  // 没有进行中的轮但队列里还有消息时，停止 = 清空队列。
  async function stop() {
    if (!sending.value) {
      clearQueue()
      return
    }
    stopped = true
    if (streaming.value) streaming.value.stopped = true
    const pending = sendingPromise
    controller?.abort()
    if (turnId) {
      try {
        await stopChat(turnId)
      } catch (e) {
        // 本地已经断开，通知失败不影响用户
      }
    }
    if (pending) {
      try {
        await pending
      } catch (e) {
        // 收尾在 runTurn 的 finally 里，这里只等它完成
      }
    }
  }

  // 执行一轮：requestText → SSE → 落记录
  // replaceRecordId 有值时原地替换：先移除本地该轮及之后，后端同步删除旧轮次
  async function runTurn({ text: requestText, displayText, imageIds, previews, replaceRecordId = null }) {
    streamError.value = ''
    sending.value = true
    stopped = false
    turnId = null
    // 替换语义：被替换的那轮（及其后）立即从界面消失，新回答顶替它的位置。
    // 先暂存：请求若在建立流之前就被拒（如替换目标失效），本地要能恢复
    let removedRecords = []
    if (replaceRecordId != null) {
      const index = records.value.findIndex((record) => record.id === replaceRecordId)
      if (index >= 0) {
        removedRecords = records.value.slice(index)
        records.value = records.value.slice(0, index)
      }
    }
    // 图片先用本地预览，发送瞬间就能和文字一起显示
    // 本轮的界面动作：卡片先以"正在打开"出现，执行完更新状态
    const uiActions = []
    // 本轮的审批卡片：后端 confirm_required 推来的挂起操作，按 action_id 去重
    const pendingActions = []
    const pendingIds = new Set()
    // 本轮的 Generative UI 卡片：ui_widget 逐张推送，done.widgets 兜底补齐；
    // 按 widget_id（缺省时按内容签名）去重，中断/出错落记录时同样带上
    let widgets = []
    // 本轮开始时间（unix 秒）：后端 done 事件带回落库时间；中途失败/停止时用它兜底，
    // 目录里的 HH:mm 才不会缺一截
    const startedAt = Date.now() / 1000
    streaming.value = {
      question: displayText,
      text: '',
      thinking: '',
      tools: [],
      images: previews || [],
      // 审批卡片：流式期间就可能挂起，先挂到当前这一轮
      pendingActions,
      // 对话气泡里的可视化卡片：后端推一张就追加一张
      widgets,
      // 链路 trace 在 done 时才有，流式期间为 null（思考面板不显示耗时摘要）
      trace: null,
      stopped: false,
      // 本轮目录时间戳：流式期间就显示，done 后改为后端落库时间
      created_at: startedAt
    }
    controller = new AbortController()
    sendingPromise = new Promise((resolve) => {
      finishSending = resolve
    })

    let answer = ''
    let thinkingText = ''
    const tools = []
    const fallbackAttachments = imageIds.map((fileId, index) => ({
      file_id: fileId,
      name: previews?.[index]?.name || '',
      size: previews?.[index]?.size || 0
    }))

    try {
      await chatStream(requestText, currentSessionId.value, {
        imageFileIds: imageIds,
        replaceRecordId,
        signal: controller.signal,
        // 界面状态：当前页、选中了什么、上一轮失败的界面动作
        uiContext: buildUiContext(),
        uiFeedback: takeFeedback(),
        onStart: (data) => {
          turnId = data.id
        },
        onThinking: (piece) => {
          thinkingText += piece
          if (streaming.value) streaming.value.thinking = thinkingText
        },
        onToken: (piece) => {
          answer += piece
          if (streaming.value) streaming.value.text = answer
        },
        onToolCall: (data) => {
          tools.push({ id: data.id, name: data.name, ok: null, summary: '正在执行…' })
          if (streaming.value) streaming.value.tools = [...tools]
        },
        onToolResult: (data) => {
          const item = tools.find((entry) => entry.id && entry.id === data.id)
          if (item) {
            item.ok = data.ok
            item.summary = data.summary || (data.ok ? '完成' : '失败')
          } else {
            tools.push({
              id: data.id || '',
              name: data.name,
              ok: data.ok,
              summary: data.summary || ''
            })
          }
          if (streaming.value) streaming.value.tools = [...tools]
          // 写工具直接在对话里执行成功（HITL 关闭或该工具不需审批）：数据已落库，
          // 通知课表等视图重拉；pending 表示只是挂起了审批卡片、还没执行，不能通知。
          if (!data.pending && data.ok && isScheduleWriteTool(data.name)) {
            notifyScheduleChanged({ source: 'tool', tool: data.name })
          }
        },
        onUiAction: (data) => {
          // 后端一推就执行：回答还在流式输出，界面已经在动了
          const item = {
            id: data.id || '',
            type: data.type || '',
            target: data.target || '',
            action: data.action || '',
            args: data.args || {},
            title: data.title || '',
            location: data.location || '',
            ok: null,
            message: '',
            running: true
          }
          uiActions.push(item)
          if (streaming.value) streaming.value.uiActions = [...uiActions]
          runAction(data).then((result) => {
            item.running = false
            item.ok = result.ok
            item.message = result.message || ''
            if (!result.ok) rememberFeedback(item.target || item.action, result.message)
            if (streaming.value) streaming.value.uiActions = [...uiActions]
          })
        },
        onConfirmRequired: (data) => {
          // 后端写工具被挂起：把卡片挂到当前这一轮，用户点确认后才真正执行。
          // 同一 action_id 可能从多条路径推来（事件 + 循环结束兜底），按 ID 去重。
          const card = normalizeCard(data)
          if (!card.action_id || pendingIds.has(card.action_id)) return
          pendingIds.add(card.action_id)
          pendingActions.push(card)
          if (streaming.value) streaming.value.pendingActions = [...pendingActions]
        },
        onUiWidget: (data) => {
          // Generative UI：卡片只属于本轮回答，按 widget_id 去重后追加。
          // 卡片是"锦上添花"，结构坏掉的直接丢弃，不影响正文与其它卡片。
          widgets = mergeWidgets(widgets, [data])
          if (streaming.value) streaming.value.widgets = widgets
        },
        onDone: (data) => {
          currentSessionId.value = data.session_id
          // done.widgets 与本轮逐条推送的 ui_widget 内容一致：断线/兜底时一次补齐
          const finalWidgets = mergeWidgets(widgets, data.widgets)
          widgets = finalWidgets
          records.value.push({
            id: data.id,
            user_message: displayText,
            output: answer,
            thinking: data.thinking ?? thinkingText,
            tools: data.tools ?? [...tools],
            sources: data.sources || [],
            grounding: data.grounding || null,
            // 本轮链路 trace：首字/总耗时、轮数、工具步与真实 token 用量。
            // 刷新后由历史消息接口原样返回，两处都是同一个结构。
            trace: data.trace || null,
            attachments: data.attachments || fallbackAttachments,
            uiActions,
            // 本轮可视化卡片：刷新后由历史消息 widgets 原样恢复
            widgets: finalWidgets,
            // 本轮挂起的审批卡片：done 之后的确认不会丢失，刷新后由历史消息原样恢复
            pending_actions: pendingActions,
            // 目录时间戳取后端落库时间，取不到时用本轮开始时间兜底
            created_at: data.created_at ?? startedAt
          })
          streaming.value = null
          // 回答结束、后端已落库：刷新上下文用量
          refreshUsage()
        },
        onError: (message) => {
          streamError.value = message
          if (removedRecords.length && turnId == null) {
            // 流还没建立就被拒（如替换目标失效）：后端什么都没删，本地恢复
            records.value = [...records.value, ...removedRecords]
            removedRecords = []
          } else {
            // 后端已经保存了用户问题（output 为空），这里保留问题气泡；
            // 已推送的审批卡片与可视化卡片一并保留
            records.value.push({
              id: null,
              user_message: displayText,
              output: answer || null,
              thinking: thinkingText,
              tools: [...tools],
              attachments: fallbackAttachments,
              uiActions,
              widgets: [...widgets],
              pending_actions: [...pendingActions],
              created_at: startedAt
            })
          }
          streaming.value = null
        }
      })
    } catch (e) {
      if (e.name !== 'AbortError') {
        streamError.value = '网络异常，请稍后重试'
        if (removedRecords.length && turnId == null) {
          records.value = [...records.value, ...removedRecords]
          removedRecords = []
        } else {
          records.value.push({
            id: null,
            user_message: displayText,
            output: answer || null,
            thinking: thinkingText,
            tools: [...tools],
            attachments: fallbackAttachments,
            uiActions,
            widgets: [...widgets],
            pending_actions: [...pendingActions],
            created_at: startedAt
          })
        }
        streaming.value = null
      }
    } finally {
      // 流意外中断或用户停止时，把已经收到的内容落到界面；不写入数据库
      if (streaming.value) {
        records.value.push({
          id: null,
          user_message: displayText,
          output: answer || null,
          thinking: thinkingText,
          tools: [...tools],
          attachments: fallbackAttachments,
          stopped,
          uiActions,
          // 卡片已落库：即使本轮被中断，挂起的审批仍可在界面上继续处理
          widgets: [...widgets],
          pending_actions: [...pendingActions],
          created_at: startedAt
        })
        streaming.value = null
      }
      sending.value = false
      controller = null
      turnId = null
      sendingPromise = null
      finishSending?.()
      finishSending = null
    }
  }

  // 入队：立即返回，由泵按顺序执行。队列项接管图片预览的所有权。
  // replaceRecordId 非空表示这一项要原地替换某一轮（重新发送 / 重新编辑后发送）
  function enqueue({ text: requestText, displayText, imageIds = [], previews = [], replaceRecordId = null }) {
    const item = {
      id: `q-${++queueSeed}`,
      text: requestText,
      displayText,
      imageIds,
      previews,
      replaceRecordId
    }
    queue.value = [...queue.value, item]
    return item
  }

  function removeQueued(id) {
    const item = queue.value.find((entry) => entry.id === id)
    if (item) releasePreviews(item.previews)
    queue.value = queue.value.filter((entry) => entry.id !== id)
  }

  // 泵：循环执行队列，直到队列空或遇到暂停。调用方不 await 它。
  function pump() {
    if (pumping) return pumpDone
    pumping = true
    pumpDone = (async () => {
      try {
        while (queue.value.length && !paused) {
          const [next, ...rest] = queue.value
          queue.value = rest
          try {
            await runTurn(next)
          } finally {
            releasePreviews(next.previews)
          }
        }
      } finally {
        pumping = false
      }
    })()
    return pumpDone
  }

  // 立即发送：丢弃目标项之前的排队项；有回答在进行就先中断，然后重新起泵
  async function sendNow(id) {
    const index = queue.value.findIndex((entry) => entry.id === id)
    if (index < 0) return
    // 丢弃它前面的（释放图片预览），目标项成为第一条
    const dropped = queue.value.slice(0, index)
    for (const entry of dropped) releasePreviews(entry.previews)
    queue.value = queue.value.slice(index)

    if (sending.value) {
      // 让当前轮收尾后不再自动取下一条；等它结束后由本函数重新起泵。
      // 泵是 async 的：先记下旧泵，暂停后等它退出，再把 paused 清掉由新泵接管。
      paused = true
      const oldPump = pumpDone
      await stop()
      await oldPump
      paused = false
    }
    pump()
  }

  // 普通发送：空闲时泵立刻执行，进行中则排队（一条一条来）。
  // replaceRecordId 有值时原地替换该轮（重新编辑后发送）
  async function send(imageFileIds = [], imagePreviews = [], replaceRecordId = null) {
    // displayText 是界面上显示的内容；只发图片时为空，不代表请求内容
    const displayText = input.value.trim()
    const requestText = displayText || (imageFileIds.length ? '请看这张图片' : '')
    if (!requestText) return

    input.value = ''
    enqueue({ text: requestText, displayText, imageIds: imageFileIds, previews: imagePreviews, replaceRecordId })
    pump()
  }

  // 重新发送一条历史问题：原话直接再发一次，不经输入框；
  // 替换那一轮及之后的全部轮次（后端删除 + 追加），空闲时立即执行，进行中按队列语义排到最后
  function resend(recordId, text) {
    const requestText = String(text || '').trim()
    if (!requestText) return
    enqueue({ text: requestText, displayText: requestText, replaceRecordId: recordId })
    pump()
  }

  // 任意一轮进行中都不能切会话/新建（否则回答会写进另一个会话的界面）
  function busy() {
    return sending.value || pumping
  }

  return {
    currentSessionId,
    records,
    streaming,
    input,
    sending,
    busy,
    streamError,
    hasMore,
    loadingOlder,
    contextUsage,
    queue,
    refreshUsage,
    startNew,
    loadSession,
    loadOlder,
    send,
    resend,
    sendNow,
    removeQueued,
    stop
  }
}
