// Generative UI 卡片的规范化与合并。
//
// 三处数据同形（见 backend/app/agent/ui/models.py build_widget）：
//   SSE `ui_widget` 事件 / `done.widgets` 兜底数组 / 历史消息 `widgets` 字段，
//   元素都是 { widget_id, type, title, caption?, data }。
// 这里只做结构投影、类型对齐与去重，不做渲染，也不信任任何字段：
// 异常输入返回 null，由 WidgetRenderer 安全忽略。
//
// data 里允许的字段由后端白名单校验（不含 html / script / style / href 等），
// 前端一律按纯文本插值，不用 v-html。

// 后端 WIDGET_TYPES 的四个真实类型
export const WIDGET_TYPES = ['schedule_grid', 'course_picker', 'chart', 'kv_card']

// 别名表：后端 models.py 目前只产出四个规范名；这里兼容模型/旧数据写出的近似名，
// 认不出来的一律保留原名，交给 WidgetRenderer 走"暂不支持"降级分支。
const TYPE_ALIASES = {
  schedule_grid: 'schedule_grid',
  schedule: 'schedule_grid',
  timetable: 'schedule_grid',
  timetable_grid: 'schedule_grid',
  course_picker: 'course_picker',
  courses: 'course_picker',
  course_list: 'course_picker',
  chart: 'chart',
  chart_card: 'chart',
  kv_card: 'kv_card',
  kv: 'kv_card',
  key_value: 'kv_card',
  kvcard: 'kv_card'
}

/** 后端 type → 规范类型；未知类型原样返回（小写）。 */
export function resolveWidgetType(type) {
  const raw = typeof type === 'string' ? type.trim().toLowerCase() : ''
  if (!raw) return ''
  return TYPE_ALIASES[raw] || raw
}

function safeString(value) {
  return typeof value === 'string' ? value : ''
}

/** 去重用签名：type + title + data 稳定序列化（忽略 widget_id）。 */
export function widgetSignature(widget) {
  try {
    return JSON.stringify([widget?.type || '', widget?.title || '', widget?.data ?? null])
  } catch (e) {
    return `${widget?.type || ''}|${widget?.title || ''}`
  }
}

/**
 * 把任意来源的一张卡片投影成前端统一结构；结构不对时返回 null（安全忽略）。
 * @param {unknown} raw 后端 SSE / done / 历史消息里的一张卡片
 * @returns {{key: string, widget_id: string, type: string, title: string, caption: string, data: object|null, tool_call_id: string}|null}
 */
export function normalizeWidget(raw) {
  if (!raw || typeof raw !== 'object') return null

  const type = resolveWidgetType(raw.type)
  const data = raw.data && typeof raw.data === 'object' && !Array.isArray(raw.data) ? raw.data : null
  const title = safeString(raw.title).trim()
  const caption = safeString(raw.caption).trim()
  // 标题与数据都没有：没有任何可展示内容，直接忽略
  if (!title && !data) return null

  const widgetId = safeString(raw.widget_id).trim()
  const widget = {
    key: widgetId || `sig-${widgetSignature({ type, title, data })}`,
    widget_id: widgetId,
    type,
    title: title || '信息卡片',
    caption,
    data,
    tool_call_id: safeString(raw.tool_call_id)
  }
  return widget
}

/**
 * 合并两批卡片并按 key 去重（先出现的顺序优先）。
 * 流式期间逐条收到的卡片与 done.widgets 可能重叠，历史翻页也可能补回同一张。
 * @param {Array} current 已有的卡片
 * @param {Array} extra 新到的卡片（原始或已规范化均可）
 */
export function mergeWidgets(current, extra) {
  const merged = []
  const seen = new Set()
  for (const raw of [...(Array.isArray(current) ? current : []), ...(Array.isArray(extra) ? extra : [])]) {
    const widget = normalizeWidget(raw)
    if (!widget || seen.has(widget.key)) continue
    seen.add(widget.key)
    merged.push(widget)
  }
  return merged
}

/** 纯文本短截断：卡片字段已经由后端限长，这里只防极端数据撑破布局。 */
export function clipText(value, limit = 40) {
  const text = typeof value === 'string' ? value : value == null ? '' : String(value)
  return text.length > limit ? `${text.slice(0, limit)}…` : text
}
