// 卡片交互：把"点选课卡片"变成一条安全的输入框预填指令。
//
// 为什么只预填、不自动发送：选课/退课都是写操作（后端还有人工审批），
// 用户点错一门课就替他发出去，等于替他做了决定。这里只把指令填进输入框，
// 由用户自己确认后再按发送。
//
// 卡片会告诉我们是哪种清单：intent=drop（已选课程）生成退课指令，
// 缺省 / enroll 生成选课指令。文案只用卡片里已有的纯文本字段
// （course_id / name / teacher），不改写、不拼接来源不明的标记。

/** 课程名截断，避免超长名称把输入框顶满。 */
function shortName(name) {
  const text = typeof name === 'string' ? name.trim() : ''
  return text.length > 24 ? `${text.slice(0, 24)}…` : text
}

/**
 * 由一次 `pick` 事件生成输入框指令。
 * @param {{kind?: string, intent?: string, courseId?: string, name?: string, teacher?: string}|null} pick
 * @returns {string} 要填进输入框的文本；信息不足时返回空串
 */
export function buildPickInstruction(pick) {
  if (!pick || typeof pick !== 'object') return ''
  if (pick.kind !== 'course') return ''
  const courseId = typeof pick.courseId === 'string' ? pick.courseId.trim() : ''
  const name = shortName(pick.name)
  if (!courseId || !name) return ''
  const verb = pick.intent === 'drop' ? '退掉' : '选'
  return `帮我${verb}「${name}」（课程号 ${courseId}）`
}
