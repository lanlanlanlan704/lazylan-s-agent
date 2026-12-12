// api.js 是 Agent 模块前端的"接口层"：把"调用后端"这件事封装成几个普通函数，让页面组件不用关心 HTTP 细节。

// 办公 Agent 的前端接口封装：对话、流式输出、会话与历史消息。
// 登录态与请求工具复用公共的 src/api/index.js。

import { ensureSession, getToken, refreshSession, request } from '../../../api/index'

// 当前用户的会话列表
export async function fetchSessions(limit = 20) {
  return request(`/agent/sessions?limit=${limit}`)
}

// 某个会话的历史消息；beforeId 用于上滑加载更早的记录
export async function fetchSessionMessages(sessionId, limit = 20, beforeId = null) {
  const params = new URLSearchParams({ limit: String(limit) })
  if (beforeId) params.set('before_id', String(beforeId))
  return request(`/agent/sessions/${sessionId}/messages?${params.toString()}`)
}

// 某个会话的上下文用量：已用 / 阈值 / 分类明细（只读，估算值）
export async function fetchContextUsage(sessionId) {
  return request(`/agent/sessions/${sessionId}/context-usage`)
}

// 对话链路汇总（契约 5.32）：首字/耗时/轮数/工具/token 聚合指标，不含聊天正文。
// scope=mine 只统计自己；scope=all 仅管理员可用（非管理员返回 1003）。
export async function fetchTraceSummary({ sessionId = '', limit = 100, scope = 'mine' } = {}) {
  const params = new URLSearchParams({ limit: String(limit), scope })
  if (sessionId) params.set('session_id', sessionId)
  return request(`/agent/trace/summary?${params.toString()}`)
}

// 待处理审批列表（契约 HITL，GET /agent/hitl/pending）：默认只返回自己的；
// includeAll 仅管理员有效，可看全部人的待办。返回 data.items = 审批卡片数组。
export async function fetchPendingActions({ sessionId = '', includeAll = false } = {}) {
  const params = new URLSearchParams()
  if (sessionId) params.set('session_id', sessionId)
  if (includeAll) params.set('include_all', 'true')
  const query = params.toString()
  return request(`/agent/hitl/pending${query ? `?${query}` : ''}`)
}

// 处理一条审批（POST /agent/hitl/{action_id}/resolve）：
// decision 只能是 approve（执行）或 reject（只拒绝），note 可选。
// 返回 data = 最终卡片（status / result / result_json / note / resolved_at）。
export async function resolveHitlAction(actionId, decision, note = '') {
  return request(`/agent/hitl/${encodeURIComponent(actionId)}/resolve`, {
    method: 'POST',
    body: JSON.stringify({ decision, note: note || '' })
  })
}

// 更新会话：标题和/或置顶状态
export async function updateSession(sessionId, payload) {
  return request(`/agent/sessions/${sessionId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload)
  })
}

// 删除会话及其全部消息
export async function deleteSession(sessionId) {
  return request(`/agent/sessions/${sessionId}`, { method: 'DELETE' })
}

// 当前用户的跨会话长期记忆；只在个人空间展示，不放进聊天面板。
export async function fetchUserMemories(limit = 20) {
  return request(`/agent/memories?limit=${limit}`)
}

// 删除一条属于当前用户的跨会话长期记忆。
export async function deleteUserMemory(memoryId) {
  return request(`/agent/memories/${memoryId}`, { method: 'DELETE' })
}

// 文档列表
export async function fetchFiles(limit = 20) {
  return request(`/agent/files?limit=${limit}`)
}

// 上传文档：multipart，不能走 request()（那是 JSON 封装）
export async function uploadFile(file, sessionId) {
  const send = async () => {
    await ensureSession()
    const headers = {}
    const token = getToken()
    if (token) headers.Authorization = `Bearer ${token}`
    const form = new FormData()
    form.append('file', file)
    if (sessionId) form.append('session_id', sessionId)
    return fetch('/api/v1/agent/files', { method: 'POST', headers, body: form })
  }

  let res = await send()
  if ((res.headers.get('content-type') || '').includes('application/json')) {
    let body = await res.json()
    if (body.code === 1002 && (await refreshSession())) {
      res = await send()
      body = await res.json()
    }
    return body
  }
  return { code: 5000, message: '上传失败' }
}

// 删除文档
export async function deleteFile(fileId) {
  return request(`/agent/files/${fileId}`, { method: 'DELETE' })
}

// 下载：带 token 取回二进制再触发保存，避免裸链接丢鉴权
export async function downloadFile(fileId, filename) {
  await ensureSession()
  const token = getToken()
  const headers = token ? { Authorization: `Bearer ${token}` } : {}
  const res = await fetch(`/api/v1/agent/files/${fileId}/download`, { headers })
  if (!res.ok) return false

  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename || 'download'
  link.click()
  URL.revokeObjectURL(url)
  return true
}

// 内部：按 SSE 帧逐块读取响应，把解析出的 {event, data} 交给 onEvent。
// 修改、生成、对话三类流式接口帧格式一致，共用这套切帧逻辑。
async function streamEvents(res, onEvent) {
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break

    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')
    const blocks = buffer.split('\n\n')
    buffer = blocks.pop()

    for (const block of blocks) {
      let event = ''
      let data = null
      for (const line of block.split('\n')) {
        if (line.startsWith('event: ')) event = line.slice(7)
        else if (line.startsWith('data: ')) {
          try {
            data = JSON.parse(line.slice(6))
          } catch (e) {
            // 分片不完整，忽略，下一轮会补齐
          }
        }
      }

      onEvent(event, data)
    }
  }
}

// 按指令修改文档：SSE 推送工具调用过程与最终结果
export async function editStream(fileId, question, sessionId, handlers = {}) {
  const { onToken, onToolCall, onToolResult, onDone, onError } = handlers

  const send = async () => {
    await ensureSession()
    const headers = { 'Content-Type': 'application/json' }
    const token = getToken()
    if (token) headers.Authorization = `Bearer ${token}`
    return fetch(`/api/v1/agent/files/${fileId}/edit`, {
      method: 'POST',
      headers,
      body: JSON.stringify({ question, session_id: sessionId || null })
    })
  }

  let res = await send()

  if ((res.headers.get('content-type') || '').includes('application/json')) {
    let body = await res.json()
    if (body.code === 1002 && (await refreshSession())) {
      res = await send()
      if ((res.headers.get('content-type') || '').includes('application/json')) {
        body = await res.json()
      }
    }
    if ((res.headers.get('content-type') || '').includes('application/json')) {
      onError?.(body.message || '请求失败')
      return
    }
  }

  await streamEvents(res, (event, data) => {
    if (event === 'token') onToken?.(data?.text || '')
    else if (event === 'tool_call') onToolCall?.(data || {})
    else if (event === 'tool_result') onToolResult?.(data || {})
    else if (event === 'done') onDone?.(data || {})
    else if (event === 'error') onError?.(data?.message || '修改失败')
  })
}

// 新建文档：一句话生成一份新文件，SSE 事件与 editStream 完全一致
export async function generateStream(question, sessionId, outputType = "", useTemplate = true, handlers = {}) {
  const { onToken, onToolCall, onToolResult, onDone, onError } = handlers

  const send = async () => {
    await ensureSession()
    const headers = { 'Content-Type': 'application/json' }
    const token = getToken()
    if (token) headers.Authorization = `Bearer ${token}`
    return fetch('/api/v1/agent/files/generate', {
      method: 'POST',
      headers,
      body: JSON.stringify({
        question,
        session_id: sessionId || null,
        output_type: outputType || '',
        use_template: !!useTemplate
      })
    })
  }

  let res = await send()

  if ((res.headers.get('content-type') || '').includes('application/json')) {
    let body = await res.json()
    if (body.code === 1002 && (await refreshSession())) {
      res = await send()
      if ((res.headers.get('content-type') || '').includes('application/json')) {
        body = await res.json()
      }
    }
    if ((res.headers.get('content-type') || '').includes('application/json')) {
      onError?.(body.message || '请求失败')
      return
    }
  }

  await streamEvents(res, (event, data) => {
    if (event === 'token') onToken?.(data?.text || '')
    else if (event === 'tool_call') onToolCall?.(data || {})
    else if (event === 'tool_result') onToolResult?.(data || {})
    else if (event === 'done') onDone?.(data || {})
    else if (event === 'error') onError?.(data?.message || '生成失败')
  })
}

// 流式对话：后端以 SSE 推送 thinking / token / tool_call / tool_result / ui_action /
// ui_widget / confirm_required / done / error
export async function chatStream(
  question,
  sessionId,
  {
    onToken,
    onThinking,
    onDone,
    onError,
    onStart,
    onToolCall,
    onToolResult,
    onUiAction,
    onUiWidget,
    onConfirmRequired,
    signal,
    imageFileIds,
    uiContext,
    uiFeedback,
    replaceRecordId
  } = {}
) {
  // 参数分别是：用户的问题、当前会话 ID、和自己定义的回调
  // uiContext / uiFeedback：界面动作（见 ui/ 目录），后端据此挂界面工具、纠正失败说法
  // replaceRecordId：原地替换某一轮（重新发送 / 重新编辑后发送），后端删除该轮及之后
  // onUiWidget：Generative UI 卡片（契约 5.1 ui_widget 事件），done.widgets 兜底由调用方合并
  const send = async () => {
    await ensureSession()
    const headers = { 'Content-Type': 'application/json' }
    const token = getToken()
    if (token) headers.Authorization = `Bearer ${token}`
    return fetch('/api/v1/agent/chat/stream', {
      method: 'POST',
      headers,
      body: JSON.stringify({
        session_id: sessionId || undefined,
        question,
        image_file_ids: imageFileIds && imageFileIds.length ? imageFileIds : undefined,
        replace_record_id: replaceRecordId || undefined,
        ui_context: uiContext || undefined,
        ui_feedback: uiFeedback && uiFeedback.length ? uiFeedback : undefined
      }),
      signal
    })
  }

  let res = await send()

  // access token 过期时后端返回 JSON（code=1002），刷新一次后重试
  if ((res.headers.get('content-type') || '').includes('application/json')) {
    let body = await res.json()
    if (body.code === 1002 && (await refreshSession())) {
      res = await send()
    }
    if ((res.headers.get('content-type') || '').includes('application/json')) {
      body = await res.json()
      if (body.code === 1002) {
        if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
          window.location.href = '/login'
        }
      }
      onError?.(body.message || '请求失败')
      return
    }
  }

  try {
    await streamEvents(res, (event, data) => {
      if (event === 'start') onStart?.(data || {})
      else if (event === 'thinking') onThinking?.(data?.text || '')
      else if (event === 'token') onToken?.(data?.text || '')
      else if (event === 'tool_call') onToolCall?.(data || {})
      else if (event === 'tool_result') onToolResult?.(data || {})
      else if (event === 'ui_action') onUiAction?.(data || {})
      else if (event === 'ui_widget') onUiWidget?.(data || {})
      else if (event === 'confirm_required') onConfirmRequired?.(data || {})
      else if (event === 'done') onDone?.(data || {})
      else if (event === 'error') onError?.(data?.message || 'AI 服务暂时不可用')
    })
  } catch (e) {
    if (e.name !== 'AbortError') onError?.('网络异常，请稍后重试')
  }
}

// 停止本轮回答（契约 5.23）：turn_id 来自流式接口的 start 事件。
export async function stopChat(turnId) {
  return request('/agent/chat/stop', {
    method: 'POST',
    body: JSON.stringify({ turn_id: turnId })
  })
}

// 语音转文字（契约 5.17）：multipart 上传录音，返回识别文本。
// blob 是 MediaRecorder 录出来的音频，filename 带扩展名（voice.webm / voice.mp4）。
export async function transcribeVoice(blob, filename = 'voice.webm') {
  const send = async () => {
    await ensureSession()
    const headers = {}
    const token = getToken()
    if (token) headers.Authorization = `Bearer ${token}`
    const form = new FormData()
    form.append('file', blob, filename)
    return fetch('/api/v1/agent/voice/transcribe', { method: 'POST', headers, body: form })
  }

  let res = await send()
  if ((res.headers.get('content-type') || '').includes('application/json')) {
    let body = await res.json()
    if (body.code === 1002 && (await refreshSession())) {
      res = await send()
      body = await res.json()
    }
    return body
  }
  return { code: 5000, message: '转写失败，请稍后重试' }
}


// 上传图片（契约 5.18）：multipart，游客也可用。
export async function uploadImage(file) {
  const send = async () => {
    await ensureSession()
    const headers = {}
    const token = getToken()
    if (token) headers.Authorization = `Bearer ${token}`
    const form = new FormData()
    form.append('file', file)
    return fetch('/api/v1/agent/images', { method: 'POST', headers, body: form })
  }

  let res = await send()
  if ((res.headers.get('content-type') || '').includes('application/json')) {
    let body = await res.json()
    if (body.code === 1002 && (await refreshSession())) {
      res = await send()
      body = await res.json()
    }
    return body
  }
  return { code: 5000, message: '上传失败，请稍后重试' }
}

// 读取图片（契约 5.19）：带 token 取二进制，转成 blob URL 供缩略图与预览。
export async function fetchImageUrl(fileId) {
  await ensureSession()
  const token = getToken()
  const headers = token ? { Authorization: `Bearer ${token}` } : {}
  try {
    const res = await fetch(`/api/v1/agent/images/${fileId}`, { headers, cache: 'no-store' })
    const type = res.headers.get('content-type') || ''
    if (!res.ok || !type.startsWith('image/')) return ''
    return URL.createObjectURL(await res.blob())
  } catch (e) {
    return ''
  }
}
