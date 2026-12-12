<script setup>
// Widget 分发器：按后端真实 type 选组件渲染。
//
// 协议（backend/app/agent/ui/models.py）：
//   { widget_id, type: schedule_grid | course_picker | chart | kv_card,
//     title, caption?, data }
// 三处来源同形：SSE `ui_widget`、`done.widgets`、历史消息 `widgets`。
//
// 安全约定：data 已在后端白名单校验（无 HTML / 脚本 / 外链字段），
// 前端只做插值渲染，绝不用 v-html。类型不认识或数据损坏时：
//   - 有标题与文本内容 → 退化成纯文本提示卡；
//   - 什么都没有 → 渲染为空（安全忽略），不报错、不白屏。

import { computed } from 'vue'
import ScheduleGridWidget from './ScheduleGridWidget.vue'
import CoursePickerWidget from './CoursePickerWidget.vue'
import ChartWidget from './ChartWidget.vue'
import KvCardWidget from './KvCardWidget.vue'
import { normalizeWidget } from './useWidget'

const props = defineProps({
  // 后端原样的卡片对象；WidgetRenderer 内部再规范化一次，调用方传什么都行
  widget: { type: Object, required: true }
})

const emit = defineEmits(['pick'])

// 不认识的类型：直接忽略，并记一条 debug 日志方便排查协议漂移
const KNOWN = {
  schedule_grid: ScheduleGridWidget,
  course_picker: CoursePickerWidget,
  chart: ChartWidget,
  kv_card: KvCardWidget
}

const normalized = computed(() => normalizeWidget(props.widget))

const component = computed(() => {
  const type = normalized.value?.type
  if (!type) return null
  const resolved = KNOWN[type]
  if (!resolved && typeof console !== 'undefined') {
    console.debug('[widget] unknown type:', type)
  }
  return resolved || null
})

// 选课点击：原样透传给 ChatPanel，由外层决定填输入框还是直接发
function onPick(course) {
  emit('pick', course, normalized.value)
}
</script>

<template>
  <div v-if="normalized" class="widget-card">
    <div class="widget-head">
      <span class="widget-title">{{ normalized.title }}</span>
      <span v-if="normalized.caption" class="widget-caption">{{ normalized.caption }}</span>
    </div>

    <component
      :is="component"
      v-if="component"
      :widget="normalized"
      @pick="onPick"
    />

    <!-- 未知类型 / 数据损坏：只显示标题，不猜测内容 -->
    <div v-else class="widget-unknown">暂不支持展示这类卡片</div>
  </div>
</template>

<style scoped>
.widget-card {
  margin-top: 6px;
  max-width: 100%;
}
.widget-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
  padding: 0 2px 2px;
}
.widget-title {
  font-size: 12.5px;
  font-weight: 600;
  color: #e2e8f0;
}
.widget-caption {
  font-size: 11px;
  color: #94a3b8;
  overflow-wrap: anywhere;
}
.widget-unknown {
  margin-top: 4px;
  padding: 8px 10px;
  font-size: 12px;
  color: #94a3b8;
  background: rgba(30, 41, 59, 0.5);
  border: 1px dashed rgba(100, 116, 139, 0.4);
  border-radius: 8px;
}
</style>
