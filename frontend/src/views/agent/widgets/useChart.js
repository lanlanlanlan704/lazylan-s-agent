// 图表布局计算：把后端 `chart.data` 摊成 SVG 可用的坐标。
//
// 后端结构（backend/app/agent/ui/models.py _validate_chart）：
//   chart_type: "bar" | "line" | "pie"
//   labels: string[]（≤24，非空）
//   series: [{ name, values: number[] }]（≤4；values 数量与 labels 一致；pie 只能 1 组）
//   unit?: string   footer?: string
//
// 这里只做纯函数：数字格式化、刻度、柱/折线/饼的几何路径。
// 颜色取自已校验的深色分类色板（在聊天气泡底色 #1e293b 上对比度均 ≥3:1）。
// 渲染、hover 状态在 ChartWidget.vue。

// 深色模式分类色板（固定顺序，不循环取色）
export const SERIES_COLORS = [
  '#338ced', // blue
  '#e76624', // orange
  '#00a888', // aqua
  '#d28e05', // yellow
  '#e24d8b', // magenta
  '#0aac23', // green
  '#9887ef', // violet
  '#eb6263' // red
]

// 饼图最多直接画 6 块，其余合并为「其他」：分类色不能循环复用
export const MAX_PIE_SLICES = 6

// 画布与内边距（viewBox 单位，模板里等比缩放）
const CARTESIAN = { width: 360, height: 200, padT: 16, padR: 10, padB: 26, padL: 38 }
const PIE = { size: 200, radius: 78, gap: 2 }

export function toNumber(value) {
  const number = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(number) ? number : 0
}

/** 数字 → 短文本：最多两位小数，千分位；用于刻度与数值标签。 */
export function formatNumber(value) {
  const number = toNumber(value)
  const rounded = Math.round(number * 100) / 100
  const text = Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(2).replace(/0+$/, '').replace(/\.$/, '')
  const [head, tail] = text.split('.')
  const sign = head.startsWith('-') ? '-' : ''
  const digits = sign ? head.slice(1) : head
  const grouped = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return tail ? `${sign}${grouped}.${tail}` : `${sign}${grouped}`
}

/** 数值 + 单位（后端 unit 已限长 8 字）。 */
export function formatValue(value, unit = '') {
  const text = formatNumber(value)
  return unit ? `${text}${unit}` : text
}

/**
 * 计算"好看"的刻度区间：1/2/5×10^n 步长，强制覆盖给定 min/max。
 * @param {number} min 数据最小值
 * @param {number} max 数据最大值
 * @param {number} count 期望刻度段数
 */
export function niceScale(min, max, count = 4) {
  let low = Number.isFinite(min) ? min : 0
  let high = Number.isFinite(max) ? max : 1
  if (low === high) {
    if (low === 0) {
      high = 1
    } else {
      const pad = Math.abs(low) * 0.2 || 1
      low -= pad
      high += pad
    }
  }
  const rawStep = (high - low) / Math.max(1, count)
  const magnitude = Math.pow(10, Math.floor(Math.log10(rawStep || 1)))
  const normalized = (rawStep || 1) / magnitude
  let step
  if (normalized <= 1) step = magnitude
  else if (normalized <= 2) step = 2 * magnitude
  else if (normalized <= 5) step = 5 * magnitude
  else step = 10 * magnitude

  const start = Math.floor(low / step) * step
  const end = Math.ceil(high / step) * step
  const ticks = []
  // 浮点累加会漂：按步数算再乘，避免 0.30000000000000004
  const steps = Math.round((end - start) / step)
  for (let i = 0; i <= steps; i += 1) {
    ticks.push(Math.round((start + i * step) * 1e6) / 1e6)
  }
  return { min: start, max: end, ticks }
}

function xLabelStep(labels, innerWidth) {
  // 每 34px 放得下一个标签，超出就隔几个显示
  const maxTicks = Math.max(2, Math.floor(innerWidth / 34))
  return Math.max(1, Math.ceil(labels.length / maxTicks))
}

function linePath(points) {
  return points.map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x.toFixed(2)} ${point.y.toFixed(2)}`).join(' ')
}

/**
 * 柱状图几何：多系列时按组并列，组内留 2px 表面间隙。
 * @returns {{type:string, width:number, height:number, padT:number, padB:number, padL:number, padR:number,
 *   innerW:number, innerH:number, series:Array, legend:Array, bars:Array, groups:Array,
 *   yTicks:number[], zeroY:number, labelEvery:number, valueLabels:boolean, unit:string}}
 */
export function buildBarLayout(data) {
  const { width, height, padT, padR, padB, padL } = CARTESIAN
  const labels = data.labels
  const series = data.series.map((entry, index) => ({
    name: entry.name,
    values: entry.values.map(toNumber),
    color: SERIES_COLORS[index % SERIES_COLORS.length]
  }))
  const allValues = series.flatMap((entry) => entry.values)
  const scale = niceScale(Math.min(0, ...allValues), Math.max(0, ...allValues))

  const innerW = width - padL - padR
  const innerH = height - padT - padB
  const groupW = innerW / Math.max(1, labels.length)
  const gap = 2
  const barW = Math.max(4, Math.min(18, (groupW * 0.72 - gap * (series.length - 1)) / series.length))

  const y = (value) => padT + ((scale.max - value) / (scale.max - scale.min)) * innerH
  const zeroY = y(Math.max(scale.min, Math.min(scale.max, 0)))

  const bars = []
  const groups = []
  labels.forEach((label, labelIndex) => {
    const groupStart = padL + groupW * labelIndex
    const totalW = barW * series.length + gap * (series.length - 1)
    const offset = (groupW - totalW) / 2
    series.forEach((entry, seriesIndex) => {
      const value = entry.values[labelIndex]
      const x = groupStart + offset + seriesIndex * (barW + gap)
      const top = y(Math.max(value, 0))
      const bottom = y(Math.min(value, 0))
      bars.push({
        key: `${seriesIndex}-${labelIndex}`,
        seriesIndex,
        labelIndex,
        x,
        y: top,
        w: barW,
        h: Math.max(1, bottom - top),
        color: entry.color,
        value
      })
    })
    groups.push({
      label,
      index: labelIndex,
      x: groupStart,
      w: groupW,
      center: groupStart + groupW / 2
    })
  })

  return {
    type: 'bar',
    width,
    height,
    padT,
    padR,
    padB,
    padL,
    innerW,
    innerH,
    series,
    bars,
    groups,
    yTicks: scale.ticks,
    yFor: y,
    zeroY,
    labelEvery: xLabelStep(labels, innerW),
    // 单系列且分组不多时直接标数值；多系列靠图例 + hover，避免标满
    valueLabels: series.length === 1 && labels.length <= 8,
    unit: data.unit || ''
  }
}

/** 折线图几何：每系列一条折线 + 数据点；点太多时只画线。 */
export function buildLineLayout(data) {
  const { width, height, padT, padR, padB, padL } = CARTESIAN
  const labels = data.labels
  const series = data.series.map((entry, index) => ({
    name: entry.name,
    values: entry.values.map(toNumber),
    color: SERIES_COLORS[index % SERIES_COLORS.length]
  }))
  const allValues = series.flatMap((entry) => entry.values)
  const scale = niceScale(Math.min(...allValues), Math.max(...allValues))
  const innerW = width - padL - padR
  const innerH = height - padT - padB
  const step = labels.length > 1 ? innerW / (labels.length - 1) : 0
  const xFor = (index) => padL + (labels.length > 1 ? step * index : innerW / 2)
  const yFor = (value) => padT + ((scale.max - value) / (scale.max - scale.min)) * innerH

  const lines = series.map((entry) => {
    const points = entry.values.map((value, index) => ({
      x: xFor(index),
      y: yFor(value),
      value,
      index
    }))
    return {
      ...entry,
      points,
      path: linePath(points),
      last: points[points.length - 1] || null
    }
  })

  const bands = labels.map((label, index) => ({
    label,
    index,
    x: padL + (step ? Math.max(0, step * (index - 0.5)) : 0),
    w: step || innerW,
    center: xFor(index)
  }))

  return {
    type: 'line',
    width,
    height,
    padT,
    padR,
    padB,
    padL,
    innerW,
    innerH,
    series: lines,
    bands,
    yTicks: scale.ticks,
    yFor,
    xFor,
    markerRadius: labels.length <= 12 ? 3.2 : 0,
    labelEvery: xLabelStep(labels, innerW),
    unit: data.unit || ''
  }
}

function polarPoint(cx, cy, radius, angle) {
  return { x: cx + radius * Math.cos(angle), y: cy + radius * Math.sin(angle) }
}

function donutSlicePath(cx, cy, radius, start, end, gapAngle) {
  const from = start + gapAngle / 2
  const to = end - gapAngle / 2
  const startPoint = polarPoint(cx, cy, radius, from)
  const endPoint = polarPoint(cx, cy, radius, to)
  const largeArc = to - from > Math.PI ? 1 : 0
  return [
    `M${cx} ${cy}`,
    `L${startPoint.x.toFixed(2)} ${startPoint.y.toFixed(2)}`,
    `A${radius} ${radius} 0 ${largeArc} 1 ${endPoint.x.toFixed(2)} ${endPoint.y.toFixed(2)}`,
    'Z'
  ].join(' ')
}

/**
 * 饼图几何：单系列；超过 6 项时把尾部合并为「其他」。
 * 负值或全零时返回 { fallback: true }，由调用方退回柱状图。
 * @returns {{fallback?: boolean, type?:string, size:number, radius:number, center:number,
 *   slices:Array, labels:Array, seriesName:string, unit:string}}
 */
export function buildPieLayout(data) {
  const rawSeries = data.series[0] || { name: '', values: [] }
  const values = (rawSeries.values || []).map(toNumber)
  if (values.some((value) => value < 0) || values.reduce((sum, value) => sum + value, 0) <= 0) {
    return { fallback: true }
  }

  let labels = data.labels.slice()
  let slicesValues = values.slice()
  if (slicesValues.length > MAX_PIE_SLICES) {
    const restLabels = labels.slice(MAX_PIE_SLICES - 1)
    const restValue = slicesValues.slice(MAX_PIE_SLICES - 1).reduce((sum, value) => sum + value, 0)
    labels = [...labels.slice(0, MAX_PIE_SLICES - 1), `其他 ${restLabels.length} 项`]
    slicesValues = [...slicesValues.slice(0, MAX_PIE_SLICES - 1), restValue]
  }

  const total = slicesValues.reduce((sum, value) => sum + value, 0) || 1
  let angle = -Math.PI / 2
  const gapAngle = (PIE.gap / PIE.radius) * 1.2
  const slices = slicesValues.map((value, index) => {
    const sweep = (value / total) * Math.PI * 2
    const start = angle
    const end = angle + sweep
    angle = end
    const percent = (value / total) * 100
    // 只有一个扇区时圆弧首尾重合，A 命令画不出整圆：单独标记，模板用 <circle> 画
    const full = slicesValues.length === 1
    return {
      index,
      label: labels[index],
      value,
      percent,
      full,
      color: SERIES_COLORS[index % SERIES_COLORS.length],
      path: full
        ? ''
        : donutSlicePath(PIE.size / 2, PIE.size / 2, PIE.radius, start, end, gapAngle)
    }
  })

  return {
    type: 'pie',
    size: PIE.size,
    radius: PIE.radius,
    center: PIE.size / 2,
    slices,
    labels,
    seriesName: rawSeries.name || '',
    unit: data.unit || ''
  }
}
