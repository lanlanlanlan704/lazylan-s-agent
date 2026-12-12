// 课表网格的布局计算：把后端 `schedule_grid.data.days` 摊成"星期列 × 节次行"的格子。
//
// 后端结构（backend/app/agent/ui/models.py _validate_schedule_grid）：
//   days: [{ weekday: 1~7, label: "周一", items: [{ title, subtitle, room,
//            start_period, end_period, tag }] }]
// weekday 已去重；items 按给定顺序；节次 1~20，end_period >= start_period。
//
// 这里只算位置，不碰 DOM：每门课算出 grid-column / grid-row 与占用行数，
// 模板里直接绑 CSS Grid。同一天时间重叠的课（数据源允许出现）分配到不同的
// 子列（lane），不会互相盖住。

const MIN_PERIOD = 1
const MAX_PERIOD = 20

function toPeriod(value, fallback) {
  const number = Number(value)
  if (!Number.isFinite(number)) return fallback
  const rounded = Math.round(number)
  if (rounded < MIN_PERIOD) return MIN_PERIOD
  if (rounded > MAX_PERIOD) return MAX_PERIOD
  return rounded
}

/**
 * 为一天的课分配 lane：按起始节次排序，放进第一个"已空出来"的子列。
 * @param {Array} items 已规范化的课程条目（含 start / end）
 */
function assignLanes(items) {
  const sorted = [...items].sort((a, b) => a.start - b.start || a.end - b.end)
  const laneEnds = []
  for (const item of sorted) {
    let lane = laneEnds.findIndex((end) => end < item.start)
    if (lane < 0) {
      lane = laneEnds.length
      laneEnds.push(item.end)
    } else {
      laneEnds[lane] = item.end
    }
    item.lane = lane
  }
  return { items: sorted, laneCount: Math.max(1, laneEnds.length) }
}

/**
 * 计算课表网格布局。
 * @param {object|null} data 后端 schedule_grid.data
 * @returns {{days: Array, rows: Array<number>, minPeriod: number, columnCount: number,
 *   hasItems: boolean, total: number, footer: string}}
 *   days 每项：{ weekday, label, laneCount, columnStart, items: [{ ...原始字段, rowStart, rowSpan, lane }] }
 *   rowStart 从 2 开始（第 1 行是表头），行号 = 节次 - minPeriod + 2；
 *   columnStart 是 1 基的 CSS Grid 列号（第 1 列留给节次）。
 */
export function layoutScheduleGrid(data) {
  const rawDays = Array.isArray(data?.days) ? data.days : []
  const days = []
  let minPeriod = Infinity
  let maxPeriod = -Infinity
  let total = 0

  for (const day of rawDays) {
    if (!day || typeof day !== 'object') continue
    const weekday = toPeriod(day.weekday, 1)
    const items = []
    for (const raw of Array.isArray(day.items) ? day.items : []) {
      if (!raw || typeof raw !== 'object') continue
      const title = typeof raw.title === 'string' ? raw.title : ''
      if (!title) continue
      const start = toPeriod(raw.start_period, 1)
      const end = Math.max(start, toPeriod(raw.end_period, start))
      minPeriod = Math.min(minPeriod, start)
      maxPeriod = Math.max(maxPeriod, end)
      items.push({
        title,
        subtitle: typeof raw.subtitle === 'string' ? raw.subtitle : '',
        room: typeof raw.room === 'string' ? raw.room : '',
        tag: typeof raw.tag === 'string' ? raw.tag : '',
        start,
        end
      })
      total += 1
    }
    days.push({
      weekday,
      label: typeof day.label === 'string' && day.label ? day.label : `周${weekday}`,
      items
    })
  }

  days.sort((a, b) => a.weekday - b.weekday)

  if (!Number.isFinite(minPeriod)) minPeriod = 1
  if (!Number.isFinite(maxPeriod)) maxPeriod = Math.max(minPeriod + 5, 8)

  let column = 2
  for (const day of days) {
    const { items, laneCount } = assignLanes(day.items)
    day.items = items
    day.laneCount = laneCount
    day.columnStart = column
    column += laneCount
    for (const item of items) {
      item.rowStart = item.start - minPeriod + 2
      item.rowSpan = item.end - item.start + 1
    }
  }

  const rows = []
  for (let period = minPeriod; period <= maxPeriod; period += 1) rows.push(period)

  return {
    days,
    rows,
    minPeriod,
    // 1 列节次 + 每天各自的 lane 数
    columnCount: column - 1,
    hasItems: total > 0,
    total,
    footer: typeof data?.footer === 'string' ? data.footer : ''
  }
}
