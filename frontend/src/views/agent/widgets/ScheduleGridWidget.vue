<script setup>
// 课表网格卡片：后端 `schedule_grid` 的渲染。
// 纯 Vue + CSS Grid；布局计算在同目录 useScheduleGrid.js。
//
// 数据（backend/app/agent/ui/models.py）：
//   data.days[{ weekday, label, items[{ title, subtitle, room, start_period, end_period, tag }] }]
//   data.total / data.footer

import { computed } from 'vue'
import { layoutScheduleGrid } from './useScheduleGrid'

const props = defineProps({
  // 已由 WidgetRenderer 规范化：{ title, caption, data }
  widget: { type: Object, required: true }
})

const layout = computed(() => layoutScheduleGrid(props.widget?.data))

// 列宽：第 1 列放节次，之后每天按 lane 数分列
const gridStyle = computed(() => {
  const lanes = []
  for (const day of layout.value.days) lanes.push(`repeat(${day.laneCount}, minmax(76px, 1fr))`)
  return { gridTemplateColumns: `32px ${lanes.join(' ')}` }
})

const totalLabel = computed(() => {
  const total = layout.value.total
  return total ? `共 ${total} 节课` : ''
})
</script>

<template>
  <div class="sched-widget">
    <div v-if="!layout.hasItems" class="sched-empty">这张课表没有课程条目</div>

    <div v-else class="sched-scroll">
      <div class="sched-grid" :style="gridStyle">
        <!-- 表头：星期 -->
        <div class="sched-corner" />
        <div
          v-for="day in layout.days"
          :key="`h-${day.weekday}`"
          class="sched-day"
          :style="{ gridColumn: `${day.columnStart} / span ${day.laneCount}` }"
        >
          {{ day.label }}
        </div>

        <!-- 节次列 -->
        <div
          v-for="(period, index) in layout.rows"
          :key="`p-${period}`"
          class="sched-period"
          :style="{ gridRow: index + 2 }"
        >
          {{ period }}
        </div>

        <!-- 背景格线 -->
        <div
          v-for="cell in layout.rows.length * layout.columnCount"
          :key="`c-${cell}`"
          class="sched-cell"
          :style="{
            gridRow: Math.floor((cell - 1) / layout.columnCount) + 2,
            gridColumn: ((cell - 1) % layout.columnCount) + 1
          }"
        />

        <!-- 课程 -->
        <template v-for="day in layout.days" :key="`courses-${day.weekday}`">
          <div
            v-for="(item, index) in day.items"
            :key="`i-${day.weekday}-${index}`"
            class="sched-item"
            :style="{
              gridRow: `${item.rowStart} / span ${item.rowSpan}`,
              gridColumn: `${day.columnStart + item.lane} / span 1`
            }"
            :title="[item.title, item.subtitle, item.room].filter(Boolean).join(' · ')"
          >
            <div class="item-title">{{ item.title }}</div>
            <div v-if="item.room" class="item-room">{{ item.room }}</div>
            <div v-if="item.subtitle" class="item-sub">{{ item.subtitle }}</div>
            <div v-if="item.tag" class="item-tag">{{ item.tag }}</div>
            <div class="item-span">{{ item.start }}–{{ item.end }}</div>
          </div>
        </template>
      </div>
    </div>

    <div v-if="totalLabel || layout.footer" class="sched-foot">
      <span v-if="totalLabel">{{ totalLabel }}</span>
      <span v-if="layout.footer" class="foot-note">{{ layout.footer }}</span>
    </div>
  </div>
</template>

<style scoped>
.sched-widget {
  margin-top: 6px;
  padding: 10px;
  border: 1px solid rgba(100, 116, 139, 0.32);
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.55);
  font-size: 12px;
  color: #e2e8f0;
}
.sched-empty {
  padding: 6px 2px;
  font-size: 12px;
  color: #94a3b8;
}
.sched-scroll {
  overflow-x: auto;
  scrollbar-width: thin;
  scrollbar-color: rgba(100, 116, 139, 0.45) transparent;
}
.sched-scroll::-webkit-scrollbar { height: 6px; }
.sched-scroll::-webkit-scrollbar-thumb {
  background: rgba(100, 116, 139, 0.45);
  border-radius: 3px;
}

.sched-grid {
  display: grid;
  grid-auto-rows: minmax(26px, auto);
  gap: 3px;
  min-width: 100%;
}

.sched-corner {
  grid-row: 1;
  grid-column: 1;
}
.sched-day {
  grid-row: 1;
  padding: 4px 0;
  text-align: center;
  font-size: 11.5px;
  font-weight: 600;
  color: #cbd5e1;
  background: rgba(30, 41, 59, 0.75);
  border-radius: 6px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.sched-period {
  grid-column: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 10.5px;
  color: #64748b;
  font-variant-numeric: tabular-nums;
}
.sched-cell {
  border-radius: 5px;
  background: rgba(30, 41, 59, 0.35);
  border: 1px solid rgba(100, 116, 139, 0.14);
}

.sched-item {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 4px 6px;
  overflow: hidden;
  border-radius: 6px;
  color: #e8f1ff;
  background: linear-gradient(160deg, rgba(37, 99, 235, 0.85), rgba(14, 116, 144, 0.7));
  border: 1px solid rgba(56, 189, 248, 0.35);
  box-shadow: inset 0 0 0 1px rgba(2, 6, 23, 0.15);
  z-index: 1;
}
.item-title {
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.3;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}
.item-room,
.item-sub {
  font-size: 10.5px;
  line-height: 1.3;
  color: rgba(226, 242, 255, 0.85);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.item-tag {
  align-self: flex-start;
  margin-top: 1px;
  padding: 0 5px;
  font-size: 9.5px;
  line-height: 1.5;
  color: #0b1a2b;
  background: rgba(186, 230, 253, 0.9);
  border-radius: 999px;
  white-space: nowrap;
}
.item-span {
  margin-top: auto;
  font-size: 9.5px;
  color: rgba(226, 242, 255, 0.75);
  font-variant-numeric: tabular-nums;
}

.sched-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 6px;
  font-size: 11px;
  color: #94a3b8;
}
.foot-note { color: #64748b; }
</style>
