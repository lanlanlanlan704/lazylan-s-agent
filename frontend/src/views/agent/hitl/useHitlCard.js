// HITL 审批卡片的状态与业务逻辑：状态文案、参数摘要、提交确认/拒绝。
// 只做数据与请求，不碰 DOM；模板见同目录 HitlApprovalCard.vue。

import { computed, ref, watch } from 'vue'
import { resolveHitlAction } from '../js/api'
import { isScheduleWriteTool, notifyScheduleChanged } from '../ui/dataSync'

// 后端状态（backend/app/agent/hitl/models.py）：pending / approved / rejected / expired / failed
const STATUS_META = {
  pending: { label: '待确认', cls: 'pending' },
  approved: { label: '已执行', cls: 'approved' },
  rejected: { label: '已拒绝', cls: 'rejected' },
  expired: { label: '已过期', cls: 'expired' },
  failed: { label: '执行失败', cls: 'failed' }
}

const RISK_LABELS = { low: '低风险', medium: '中风险', high: '高风险' }

// 参数名 → 中文标签；未收录的按原样显示
const ARG_LABELS = {
  course_id: '课程',
  course_ids: '课程列表',
  weekday: '星期',
  start_period: '开始节次',
  end_period: '结束节次',
  room: '教室',
  scope: '范围',
  student_id: '学号',
  teacher_id: '工号'
}

// 后端 card_of() 的字段：action_id / tool_name / args / summary / risk_level /
// status / note / result / result_json / created_at / resolved_at。
// 只挑卡片渲染需要的键，避免把 SSE 事件里的 tool_call_id 等内部字段带进消息记录。
const CARD_KEYS = [
  'action_id',
  'tool_name',
  'args',
  'summary',
  'risk_level',
  'status',
  'note',
  'result',
  'result_json',
  'created_at',
  'resolved_at'
]

/**
 * 把后端 SSE / 历史消息里的卡片投影成前端统一结构；缺字段按空值补齐。
 * 同一个 action_id 会被上层按 ID 去重，这里不做去重。
 * @param {object} raw 后端返回的审批卡片
 */
export function normalizeCard(raw) {
  const source = raw && typeof raw === 'object' ? raw : {}
  const card = {}
  for (const key of CARD_KEYS) card[key] = source[key]
  if (!card.args || typeof card.args !== 'object') card.args = {}
  if (!card.status) card.status = 'pending'
  if (!card.risk_level) card.risk_level = 'medium'
  if (!card.result && card.result_json) card.result = card.result_json
  return card
}

/**
 * 合并卡片：保留本地已知状态（如刚点击提交后的 status），只用后端最新值覆盖。
 * 页面刷新后 pending 卡片可能已被别处处理，用后端的最终状态校正。
 * @param {object} card 本地卡片（已 normalize）
 * @param {object} raw 后端重新返回的同一条卡片
 */
export function mergeCard(card, raw) {
  const latest = normalizeCard(raw)
  if (!latest.action_id) return card
  for (const key of CARD_KEYS) {
    if (latest[key] !== undefined) card[key] = latest[key]
  }
  return card
}

/**
 * 状态展示信息：未知状态按"未知"处理，避免卡片空白。
 * @param {string} status 后端返回的 status 字段
 */
export function statusMeta(status) {
  return STATUS_META[status] || { label: status || '未知状态', cls: 'unknown' }
}

/**
 * 把参数值格式化成一行可读文本：数组用顿号、布尔转中文、对象转 JSON。
 * @param {unknown} value 工具参数的原始值
 */
export function formatArgValue(value) {
  if (value === null || value === undefined) return ''
  if (Array.isArray(value)) return value.length ? value.map(formatArgValue).join('、') : ''
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value)
    } catch (e) {
      return ''
    }
  }
  const text = String(value)
  return text.length > 80 ? `${text.slice(0, 80)}…` : text
}

/**
 * 执行结果摘要：优先后端给的 message / summary / error，其次按 ok 给结论。
 * @param {unknown} result result 或 result_json（后端两种键都返回，内容相同）
 */
export function summarizeResult(result) {
  if (!result) return ''
  if (typeof result === 'string') return result
  if (typeof result !== 'object') return String(result)
  const text = result.message || result.summary || result.error || result.detail || ''
  if (text) return String(text)
  if (result.ok === true) return '操作已执行'
  if (result.ok === false) return '执行失败'
  try {
    return JSON.stringify(result)
  } catch (e) {
    return ''
  }
}

/**
 * 审批卡片的状态机：提交中禁用按钮防连击，结果原地写回卡片对象。
 * @param {object|Function} source 审批卡片，或返回卡片的 getter（会被原地更新 status / result 等字段）
 */
export function useHitlCard(source) {
  // '' 表示空闲；'approve' / 'reject' 表示正在提交哪一种决定
  const submitting = ref('')
  const error = ref('')

  // source 既可以是卡片对象，也可以是返回卡片的 getter：
  // 父组件整批替换记录（重新加载会话 / 上滑分页）时，组件实例可能被复用，
  // 用 getter 才能始终读写当前这一张卡片，而不是 setup 时抓到的那一张。
  const card = computed(() => (typeof source === 'function' ? source() : source) || {})

  const status = computed(() => card.value.status || 'pending')
  // stale：历史卡片是 pending，但已不在待办列表里（已在别处处理 / 已过期），
  // 此时不能再展示可点的按钮，否则用户会对着死卡片点确认。
  const meta = computed(() => {
    if (status.value === 'pending' && card.value.stale) {
      return { label: '已失效', cls: 'expired' }
    }
    return statusMeta(status.value)
  })
  const riskLabel = computed(() => RISK_LABELS[card.value.risk_level] || '')
  const canResolve = computed(
    () => status.value === 'pending' && !submitting.value && !card.value.stale
  )
  const staleNotice = computed(() =>
    status.value === 'pending' && card.value.stale
      ? '该审批已在别处处理或已过期，如需继续请重新发起操作'
      : ''
  )
  // 标题随状态变化：处理完的卡片不该还写着"需要确认"
  const title = computed(() => {
    const titles = {
      pending: '需要确认',
      approved: '操作已完成',
      rejected: '已拒绝',
      expired: '已过期',
      failed: '执行失败'
    }
    return titles[status.value] || '审批记录'
  })

  // 卡片被替换成另一条审批时，清掉上一条的提交态与错误提示
  watch(
    () => card.value.action_id,
    () => {
      submitting.value = ''
      error.value = ''
    }
  )

  // 关键参数：保持后端 args 的键顺序，去掉空值
  const paramEntries = computed(() => {
    const args = card.value.args && typeof card.value.args === 'object' ? card.value.args : {}
    return Object.keys(args)
      .map((key) => ({
        key,
        label: ARG_LABELS[key] || key,
        value: formatArgValue(args[key])
      }))
      .filter((entry) => entry.value !== '')
  })

  // 执行结果摘要：审批通过后工具的真实返回值
  const resultText = computed(() => {
    const result = card.value.result ?? card.value.result_json
    return status.value === 'pending' ? '' : summarizeResult(result)
  })

  const noteText = computed(() => card.value.note || '')

  async function submit(decision) {
    const target = card.value
    if (!canResolve.value) return
    if (!target.action_id) {
      error.value = '审批记录缺少 action_id，无法提交'
      return
    }
    submitting.value = decision
    error.value = ''
    try {
      const res = await resolveHitlAction(target.action_id, decision)
      if (res && res.code === 0 && res.data) {
        // 后端返回最终记录（状态 / 结果 / 备注），原地更新卡片：
        // 用 mergeCard 只覆盖后端给出的键，args / summary 等展示字段不会被清空
        mergeCard(target, res.data)
        target.stale = false
        // 审批真正执行且成功：课表 / 选课数据已变，通知各视图重拉（不必刷新整页）。
        // 拒绝、过期、执行失败都不广播，避免触发无意义的重拉。
        if (
          decision === 'approve' &&
          target.status === 'approved' &&
          isScheduleWriteTool(target.tool_name)
        ) {
          notifyScheduleChanged({ source: 'hitl', tool: target.tool_name })
        }
        return
      }
      error.value = res?.message || '处理失败，请稍后重试'
      // 记录不存在 / 已处理 / 已过期：卡片不会再被执行，同步成不可点状态
      if (res?.code === 1004) target.stale = true
      if (res?.code === 1001) {
        if (/过期/.test(res.message || '')) {
          target.status = 'expired'
          target.stale = false
        } else {
          // "该审批已处理过"：多半是另一个窗口已经点过，别再留着可点的按钮
          target.stale = true
        }
      }
    } catch (e) {
      error.value = '网络异常，请稍后重试'
    } finally {
      submitting.value = ''
    }
  }

  return {
    submitting,
    error,
    status,
    meta,
    title,
    riskLabel,
    canResolve,
    staleNotice,
    paramEntries,
    resultText,
    noteText,
    approve: () => submit('approve'),
    reject: () => submit('reject')
  }
}
