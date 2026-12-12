<script setup>
// 键值卡片：后端 `kv_card` 的渲染（天气 / 录取汇总 / 任意关键指标）。
// 纯 Vue + CSS Grid，不用表格组件。
//
// 数据（backend/app/agent/ui/models.py _validate_kv_card）：
//   data.items[{ label, value, emphasis? }]（≤12，label/value 必填）
//   data.badge?（右上角角标，如「实时天气」）  data.footer?（来源/免责声明）

import { computed } from 'vue'

const props = defineProps({
  // 已由 WidgetRenderer 规范化：{ title, caption, data }
  widget: { type: Object, required: true }
})

const items = computed(() => {
  const list = props.widget?.data?.items
  if (!Array.isArray(list)) return []
  return list
    .filter((item) => item && typeof item === 'object')
    .filter((item) => typeof item.label === 'string' && item.label !== '' && item.value != null)
    .map((item, index) => ({
      key: `${index}-${item.label}`,
      label: item.label,
      value: String(item.value),
      emphasis: item.emphasis === true
    }))
})

const badge = computed(() => (typeof props.widget?.data?.badge === 'string' ? props.widget.data.badge : ''))
const footer = computed(() => (typeof props.widget?.data?.footer === 'string' ? props.widget.data.footer : ''))
</script>

<template>
  <div class="kv-widget">
    <div v-if="!items.length" class="kv-empty">这张卡片没有可展示的条目</div>

    <template v-else>
      <div v-if="badge" class="kv-badge-row">
        <span class="kv-badge">{{ badge }}</span>
      </div>

      <dl class="kv-grid">
        <div v-for="item in items" :key="item.key" class="kv-row" :class="{ emphasis: item.emphasis }">
          <dt class="kv-label">{{ item.label }}</dt>
          <dd class="kv-value" :title="item.value">{{ item.value }}</dd>
        </div>
      </dl>
    </template>

    <div v-if="footer" class="kv-foot">{{ footer }}</div>
  </div>
</template>

<style scoped>
.kv-widget {
  margin-top: 6px;
  padding: 10px;
  border: 1px solid rgba(100, 116, 139, 0.32);
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.55);
  font-size: 12px;
  color: #e2e8f0;
}
.kv-empty {
  padding: 6px 2px;
  color: #94a3b8;
}

.kv-badge-row {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 4px;
}
.kv-badge {
  padding: 1px 8px;
  font-size: 10px;
  line-height: 1.6;
  color: #7dd3fc;
  background: rgba(37, 99, 235, 0.18);
  border: 1px solid rgba(37, 99, 235, 0.45);
  border-radius: 999px;
  white-space: nowrap;
}

/* 标签与值两列：标签定宽、值自适应，长值换行不撑破卡片 */
.kv-grid {
  display: grid;
  grid-template-columns: minmax(56px, auto) 1fr;
  gap: 0;
  margin: 0;
}
.kv-row {
  display: contents;
}
.kv-label,
.kv-value {
  padding: 5px 0;
  border-bottom: 1px solid rgba(100, 116, 139, 0.16);
  line-height: 1.5;
}
.kv-row:last-child .kv-label,
.kv-row:last-child .kv-value {
  border-bottom: none;
}
.kv-label {
  padding-right: 10px;
  color: #94a3b8;
  white-space: nowrap;
}
.kv-value {
  margin: 0;
  color: #e2e8f0;
  text-align: right;
  overflow-wrap: anywhere;
}

/* 重点条目：用左侧色条 + 加粗表达，不靠颜色单打独斗 */
.kv-row.emphasis .kv-label {
  color: #cbd5e1;
}
.kv-row.emphasis .kv-value {
  color: #f8fafc;
  font-weight: 600;
  font-size: 13px;
}

.kv-foot {
  margin-top: 6px;
  font-size: 11px;
  color: #64748b;
}
</style>
