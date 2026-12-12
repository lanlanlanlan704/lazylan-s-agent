// 业务数据的跨组件变更通知：写操作真正落库后广播一次，由各视图自行重新拉取。
//
// 为什么需要：选课 / 退课 / 排课既可能来自对话里直接执行的工具，也可能来自
// 审批卡片上的「确认执行」，两者都不在「我的课表」组件内，组件自己无从得知。
// 这里用一次轻量的 window CustomEvent 通知，避免整页刷新。
//
// 只广播"哪类操作完成了"这一句话，不携带业务数据：
// 各视图本来就各自有只读接口，收到通知后自己按需重拉，数据来源保持唯一。
// 监听方必须在卸载时调用返回的解绑函数，避免组件销毁后仍被调用。

const EVENT_NAME = 'schedule-changed'

// 会改变课表 / 选课 / 学生名单的写工具；只读工具（schedule_query 等）不在此列。
// 名单与后端 backend/app/agent/hitl/service.py 的 RISK_LEVELS 保持一致。
export const SCHEDULE_WRITE_TOOLS = [
  'schedule_enroll',
  'schedule_enroll_many',
  'schedule_drop',
  'schedule_auto_plan',
  'schedule_add_entry',
  'schedule_import_students',
  'schedule_import_choices'
]

const WRITE_TOOL_SET = new Set(SCHEDULE_WRITE_TOOLS)

/**
 * 该工具是否会影响课表数据。
 * @param {string} toolName 工具名（后端 tool_name / SSE name 字段）
 */
export function isScheduleWriteTool(toolName) {
  return WRITE_TOOL_SET.has(String(toolName || ''))
}

/**
 * 广播一次课表数据变更。
 * 什么时候该用我：写工具确认执行成功之后（HITL 审批通过、或对话里直接执行成功）。
 * 失败 / 被拒绝 / 仅挂起待确认都不应调用，否则会触发无意义的重拉。
 * @param {{source?: string, tool?: string}} detail 来源，仅用于排查，不参与渲染
 */
export function notifyScheduleChanged(detail = {}) {
  window.dispatchEvent(new CustomEvent(EVENT_NAME, { detail }))
}

/**
 * 订阅课表数据变更。
 * @param {(detail: object) => void} handler 收到通知时执行的回调
 * @returns {() => void} 解绑函数，组件 onBeforeUnmount / onUnmounted 时调用
 */
export function onScheduleChanged(handler) {
  if (typeof handler !== 'function') return () => {}
  const listener = (event) => handler(event.detail || {})
  window.addEventListener(EVENT_NAME, listener)
  return () => window.removeEventListener(EVENT_NAME, listener)
}
