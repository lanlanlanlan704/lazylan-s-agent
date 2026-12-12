<script setup>
// 图表卡片：后端 `chart` 的渲染，纯 Vue + 内联 SVG，不引入任何图表库。
//
// 数据（backend/app/agent/ui/models.py _validate_chart）：
//   chart_type: "bar" | "line" | "pie"
//   labels: string[]（≤24）  series: [{ name, values: number[] }]（≤4；pie 只能 1 组）
//   unit?: string   footer?: string
//
// 几何计算在同目录 useChart.js；这里只负责模板、hover 状态与 tooltip。
// viewBox + preserveAspectRatio 让图表随气泡宽度等比缩放，不写死像素。

import { computed, ref } from 'vue'
import {
  buildBarLayout,
  buildLineLayout,
  buildPieLayout,
  formatNumber,
  formatValue
} from './useChart'

const props = defineProps({
  // 已由 WidgetRenderer 规范化：{ title, caption, data }
  widget: { type: Object, required: true }
})

// 后端可能给出非法/缺字段数据；渲染前再兜一次，失败就退回柱状图或空态
const chartData = computed(() => {
  const data = props.widget?.data || {}
  const labels = Array.isArray(data.labels)
    ? data.labels.filter((label) => typeof label === 'string')
    : []
  const series = Array.isArray(data.series)
    ? data.series
        .filter((entry) => entry && typeof entry === 'object' && Array.isArray(entry.values))
        .map((entry, index) => ({
          name: typeof entry.name === 'string' && entry.name ? entry.name : `系列 ${index + 1}`,
          // 与 labels 对齐：短了补 0、长了截断，坏值按 0 处理
          values: labels.map((_, valueIndex) => {
            const value = Number(entry.values[valueIndex])
            return Number.isFinite(value) ? value : 0
          })
        }))
    : []
  if (!labels.length || !series.length) return null

  let chartType = typeof data.chart_type === 'string' ? data.chart_type : 'bar'
  if (!['bar', 'line', 'pie'].includes(chartType)) chartType = 'bar'
  // 饼图只接受单系列；多系列时退回柱状图而不是只画第一条
  if (chartType === 'pie' && series.length !== 1) chartType = 'bar'

  return {
    chartType,
    labels,
    series,
    unit: typeof data.unit === 'string' ? data.unit : '',
    footer: typeof data.footer === 'string' ? data.footer : ''
  }
})

const layout = computed(() => {
  const data = chartData.value
  if (!data) return null
  if (data.chartType === 'pie') {
    const pie = buildPieLayout(data)
    // 负值 / 全零的"饼图"画不出来：退回柱状图，避免出现一块空白圆
    if (pie.fallback) return buildBarLayout(data)
    return pie
  }
  if (data.chartType === 'line') return buildLineLayout(data)
  return buildBarLayout(data)
})

const isPie = computed(() => layout.value?.type === 'pie')
const showLegend = computed(() => {
  const data = chartData.value
  if (!data) return false
  return data.series.length >= 2
})

// hover：记录当前指标索引；柱/折线按"标签列"高亮，饼图按扇区
const hoverIndex = ref(-1)

function clearHover() {
  hoverIndex.value = -1
}

// tooltip 内容：[{ name, value, color }]
const tooltip = computed(() => {
  const data = chartData.value
  const current = layout.value
  const index = hoverIndex.value
  if (!data || !current || index < 0) return null

  if (current.type === 'pie') {
    const slice = current.slices[index]
    if (!slice) return null
    return {
      title: slice.label,
      rows: [
        {
          name: current.seriesName || '占比',
          value: `${formatValue(slice.value, data.unit)} · ${slice.percent.toFixed(1)}%`,
          color: slice.color
        }
      ],
      center: { x: current.center, y: current.center - current.radius },
      width: current.size
    }
  }

  const label = data.labels[index]
  const anchor = current.groups ? current.groups[index] : current.bands?.[index]
  if (!anchor) return null
  const rows = data.series.map((entry, seriesIndex) => ({
    name: entry.name,
    value: formatValue(entry.values[index], data.unit),
    color: current.series[seriesIndex]?.color || '#94a3b8'
  }))
  return {
    title: label,
    rows,
    center: { x: anchor.center, y: current.padT },
    width: current.width
  }
})

// tooltip 用 HTML 叠在 SVG 上：按 viewBox 坐标换算百分比，靠近右边缘时右对齐
const tooltipStyle = computed(() => {
  const info = tooltip.value
  if (!info) return {}
  const percent = (info.center.x / info.width) * 100
  const flip = percent > 62
  return {
    left: `${percent}%`,
    top: '4px',
    transform: flip ? 'translateX(-100%)' : 'translateX(-8px)'
  }
})

function labelStep(current) {
  return current.labelEvery || 1
}

function axisUnit() {
  return chartData.value?.unit || ''
}
</script>

<template>
  <div class="chart-widget">
    <div v-if="!layout" class="chart-empty">图表数据不完整，无法绘制</div>

    <template v-else>
      <!-- 图例：≥2 个系列时必须出现，身份不能只靠颜色 -->
      <div v-if="showLegend" class="chart-legend">
        <span v-for="(entry, index) in chartData.series" :key="entry.name + index" class="legend-item">
          <span class="legend-dot" :style="{ background: layout.series[index]?.color }" />
          {{ entry.name }}
        </span>
      </div>

      <div class="chart-canvas" @mouseleave="clearHover">
        <!-- 柱状图 / 折线图 -->
        <svg
          v-if="!isPie"
          class="chart-svg"
          :viewBox="`0 0 ${layout.width} ${layout.height}`"
          preserveAspectRatio="xMidYMid meet"
          role="img"
          :aria-label="widget.title"
        >
          <!-- 网格线与 Y 轴刻度：参考线保持低对比 -->
          <g class="chart-axis">
            <template v-for="tick in layout.yTicks" :key="`t-${tick}`">
              <line
                :x1="layout.padL"
                :x2="layout.width - layout.padR"
                :y1="layout.yFor(tick)"
                :y2="layout.yFor(tick)"
                class="grid-line"
              />
              <text :x="layout.padL - 5" :y="layout.yFor(tick) + 3" class="tick-text" text-anchor="end">
                {{ formatNumber(tick) }}
              </text>
            </template>
            <text v-if="axisUnit()" :x="layout.padL - 5" :y="layout.padT - 5" class="tick-text unit" text-anchor="end">
              {{ axisUnit() }}
            </text>
          </g>

          <!-- 柱状图 -->
          <g v-if="layout.type === 'bar'">
            <rect
              v-for="bar in layout.bars"
              :key="bar.key"
              :x="bar.x"
              :y="bar.y"
              :width="bar.w"
              :height="bar.h"
              :rx="Math.min(4, bar.w / 2)"
              :fill="bar.color"
              :opacity="hoverIndex < 0 || hoverIndex === bar.labelIndex ? 1 : 0.45"
            />
            <text
              v-for="bar in layout.valueLabels ? layout.bars : []"
              :key="`v-${bar.key}`"
              :x="bar.x + bar.w / 2"
              :y="bar.y - 4"
              class="value-text"
              text-anchor="middle"
            >
              {{ formatNumber(bar.value) }}
            </text>
            <!-- 零基线 -->
            <line
              :x1="layout.padL"
              :x2="layout.width - layout.padR"
              :y1="layout.zeroY"
              :y2="layout.zeroY"
              class="zero-line"
            />
          </g>

          <!-- 折线图 -->
          <g v-else>
            <template v-for="entry in layout.series" :key="entry.name">
              <path :d="entry.path" class="line-path" :stroke="entry.color" />
              <circle
                v-for="point in entry.points"
                :key="`${entry.name}-${point.index}`"
                :cx="point.x"
                :cy="point.y"
                :r="layout.markerRadius || 2"
                :fill="entry.color"
                class="line-point"
                :opacity="hoverIndex < 0 || hoverIndex === point.index ? 1 : 0.5"
              />
            </template>
            <!-- 十字准线：hover 时标出当前标签 -->
            <line
              v-if="hoverIndex >= 0 && layout.bands[hoverIndex]"
              :x1="layout.bands[hoverIndex].center"
              :x2="layout.bands[hoverIndex].center"
              :y1="layout.padT"
              :y2="layout.height - layout.padB"
              class="crosshair"
            />
          </g>

          <!-- X 轴标签：隔几个显示，避免重叠 -->
          <text
            v-for="(group, index) in layout.type === 'bar' ? layout.groups : layout.bands"
            :key="`x-${index}`"
            v-show="index % labelStep(layout) === 0 || index === chartData.labels.length - 1"
            :x="group.center"
            :y="layout.height - 8"
            class="tick-text"
            text-anchor="middle"
          >
            {{ group.label }}
          </text>

          <!-- hover 热区：比图形本身大，整列都能触发 -->
          <rect
            v-for="(group, index) in layout.type === 'bar' ? layout.groups : layout.bands"
            :key="`hit-${index}`"
            :x="group.x"
            :y="layout.padT"
            :width="group.w"
            :height="layout.innerH"
            fill="transparent"
            @mouseenter="hoverIndex = index"
            @click="hoverIndex = index"
          />
        </svg>

        <!-- 饼图 -->
        <svg
          v-else
          class="chart-svg pie"
          :viewBox="`0 0 ${layout.size} ${layout.size}`"
          preserveAspectRatio="xMidYMid meet"
          role="img"
          :aria-label="widget.title"
        >
          <path
            v-for="slice in layout.slices"
            v-show="!slice.full"
            :key="slice.label + slice.index"
            :d="slice.path"
            :fill="slice.color"
            :opacity="hoverIndex < 0 || hoverIndex === slice.index ? 1 : 0.55"
            class="pie-slice"
            @mouseenter="hoverIndex = slice.index"
            @click="hoverIndex = slice.index"
          />
          <!-- 只有一个扇区：整圆用 circle 画（首尾重合的圆弧画不出来） -->
          <circle
            v-if="layout.slices.length === 1"
            :cx="layout.center"
            :cy="layout.center"
            :r="layout.radius"
            :fill="layout.slices[0].color"
            class="pie-slice"
            @mouseenter="hoverIndex = 0"
            @click="hoverIndex = 0"
          />
          <!-- 圆心留白：数值直接写在中间，单值也能读 -->
          <circle
            v-if="hoverIndex >= 0 && layout.slices[hoverIndex]"
            :cx="layout.center"
            :cy="layout.center"
            :r="layout.radius * 0.52"
            class="pie-hole"
          />
          <text
            v-if="hoverIndex >= 0 && layout.slices[hoverIndex]"
            :x="layout.center"
            :y="layout.center - 2"
            class="pie-hole-value"
            text-anchor="middle"
          >
            {{ formatNumber(layout.slices[hoverIndex].value) }}
          </text>
          <text
            v-if="hoverIndex >= 0 && layout.slices[hoverIndex]"
            :x="layout.center"
            :y="layout.center + 12"
            class="pie-hole-label"
            text-anchor="middle"
          >
            {{ layout.slices[hoverIndex].percent.toFixed(1) }}%
          </text>
        </svg>

        <!-- tooltip：HTML 叠加层，文本一律插值，不拼 HTML -->
        <div v-if="tooltip" class="chart-tooltip" :style="tooltipStyle">
          <div class="tt-title">{{ tooltip.title }}</div>
          <div v-for="row in tooltip.rows" :key="row.name" class="tt-row">
            <span class="tt-dot" :style="{ background: row.color }" />
            <span class="tt-name">{{ row.name }}</span>
            <span class="tt-value">{{ row.value }}</span>
          </div>
        </div>
      </div>

      <!-- 饼图图例：饼本身没有轴，标签靠图例 + hover -->
      <div v-if="isPie" class="chart-legend pie-legend">
        <span
          v-for="slice in layout.slices"
          :key="'pl-' + slice.index"
          class="legend-item"
          :class="{ active: hoverIndex === slice.index }"
          @mouseenter="hoverIndex = slice.index"
          @mouseleave="clearHover"
        >
          <span class="legend-dot" :style="{ background: slice.color }" />
          {{ slice.label }}
          <span class="legend-value">{{ formatNumber(slice.value) }}</span>
        </span>
      </div>
    </template>

    <div v-if="chartData && chartData.footer" class="chart-foot">{{ chartData.footer }}</div>
  </div>
</template>

<style scoped>
.chart-widget {
  margin-top: 6px;
  padding: 10px;
  border: 1px solid rgba(100, 116, 139, 0.32);
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.55);
  font-size: 12px;
  color: #e2e8f0;
}
.chart-empty {
  padding: 6px 2px;
  color: #94a3b8;
}

.chart-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-bottom: 6px;
  font-size: 11px;
  color: #cbd5e1;
}
.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  line-height: 1.6;
}
.legend-dot {
  width: 8px;
  height: 8px;
  border-radius: 2px;
  flex-shrink: 0;
}
.legend-value {
  color: #94a3b8;
  font-variant-numeric: tabular-nums;
}
.pie-legend { margin: 6px 0 0; }
.pie-legend .legend-item {
  cursor: default;
  border-radius: 4px;
  padding: 0 4px;
}
.pie-legend .legend-item.active { background: rgba(148, 163, 184, 0.14); }

.chart-canvas {
  position: relative;
  width: 100%;
}
.chart-svg {
  display: block;
  width: 100%;
  height: auto;
  overflow: visible;
}
.chart-svg.pie { max-width: 220px; margin: 0 auto; }

.grid-line {
  stroke: rgba(100, 116, 139, 0.22);
  stroke-width: 1;
  stroke-dasharray: 2 4;
}
.zero-line {
  stroke: rgba(148, 163, 184, 0.5);
  stroke-width: 1;
}
.tick-text {
  fill: #7c8ba1;
  font-size: 9px;
  font-variant-numeric: tabular-nums;
}
.tick-text.unit { fill: #64748b; }
.value-text {
  fill: #e2e8f0;
  font-size: 9.5px;
  font-variant-numeric: tabular-nums;
}

.line-path {
  fill: none;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.line-point { transition: opacity 0.15s; }
.crosshair {
  stroke: rgba(148, 163, 184, 0.5);
  stroke-width: 1;
  stroke-dasharray: 3 3;
}

.pie-slice { transition: opacity 0.15s; }
.pie-hole {
  fill: #0f172a;
  pointer-events: none;
}
.pie-hole-value {
  fill: #f8fafc;
  font-size: 16px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  pointer-events: none;
}
.pie-hole-label {
  fill: #94a3b8;
  font-size: 10px;
  pointer-events: none;
}

.chart-tooltip {
  position: absolute;
  z-index: 3;
  min-width: 92px;
  max-width: 180px;
  padding: 6px 8px;
  border-radius: 7px;
  background: rgba(2, 6, 23, 0.94);
  border: 1px solid rgba(100, 116, 139, 0.45);
  box-shadow: 0 8px 20px rgba(0, 0, 0, 0.45);
  font-size: 11px;
  pointer-events: none;
}
.tt-title {
  margin-bottom: 3px;
  color: #f1f5f9;
  font-weight: 600;
}
.tt-row {
  display: flex;
  align-items: center;
  gap: 5px;
  line-height: 1.6;
}
.tt-dot {
  width: 7px;
  height: 7px;
  border-radius: 2px;
  flex-shrink: 0;
}
.tt-name {
  flex: 1;
  min-width: 0;
  color: #94a3b8;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tt-value {
  color: #e2e8f0;
  font-variant-numeric: tabular-nums;
}

.chart-foot {
  margin-top: 6px;
  font-size: 11px;
  color: #64748b;
}
</style>
