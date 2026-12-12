<script setup>
// 选课候选列表卡片：后端 `course_picker` 的渲染。
// 纯 Vue；点击课程只产出事件（透传给对话输入框预填指令），不直接发请求。
//
// 数据（backend/app/agent/ui/models.py）：
//   data.courses[{ course_id, name, teacher, credits?, slots[], remaining?,
//                  enrolled?, conflict?, full?, tags[] }]
//   data.intent?  enroll（缺省，待选清单，按钮「选这门」）| drop（已选清单，按钮「退这门」）
//   data.total / data.hint / data.footer

import { computed } from 'vue'

const props = defineProps({
  // 已由 WidgetRenderer 规范化：{ title, caption, data }
  widget: { type: Object, required: true }
})

const emit = defineEmits(['pick'])

// 动作意图：退课清单里每门课都是已选的，不能再用「已选/冲突/满员」把它们标成不可点
const intent = computed(() => (props.widget?.data?.intent === 'drop' ? 'drop' : 'enroll'))
const isDrop = computed(() => intent.value === 'drop')
const actionLabel = computed(() => (isDrop.value ? '退这门' : '选这门'))

const courses = computed(() => {
  const list = props.widget?.data?.courses
  return Array.isArray(list)
    ? list
        .filter((course) => course && typeof course === 'object' && course.course_id && course.name)
        .map((course) => ({
          course_id: String(course.course_id),
          name: String(course.name),
          teacher: typeof course.teacher === 'string' ? course.teacher : '',
          credits: typeof course.credits === 'number' ? course.credits : null,
          slots: Array.isArray(course.slots) ? course.slots.filter((slot) => typeof slot === 'string' && slot) : [],
          remaining: typeof course.remaining === 'number' ? course.remaining : null,
          enrolled: course.enrolled === true,
          conflict: course.conflict === true,
          full: course.full === true,
          tags: Array.isArray(course.tags) ? course.tags.filter((tag) => typeof tag === 'string' && tag) : []
        }))
    : []
})

const hint = computed(() => (typeof props.widget?.data?.hint === 'string' ? props.widget.data.hint : ''))
const footer = computed(() => (typeof props.widget?.data?.footer === 'string' ? props.widget.data.footer : ''))
const total = computed(() => {
  const value = props.widget?.data?.total
  return typeof value === 'number' && Number.isFinite(value) ? value : courses.value.length
})

// 能不能点：待选清单里已选 / 冲突 / 满员的课不再建议选，但仍允许点开看详情
// （预填后由用户自己决定发不发）；退课清单不适用这些限制。
function blockedReason(course) {
  if (isDrop.value) return ''
  if (course.enrolled) return '已选'
  if (course.conflict) return '时间冲突'
  if (course.full) return '已满'
  return ''
}

function buttonTitle(course) {
  const blocked = blockedReason(course)
  if (blocked) return `${blocked}，仍可填入指令自行确认`
  return isDrop.value ? '填入退课指令' : '填入选课指令'
}

function pick(course) {
  emit('pick', {
    kind: 'course',
    intent: intent.value,
    courseId: course.course_id,
    name: course.name,
    teacher: course.teacher
  })
}

function remainingText(course) {
  if (course.remaining === null) return ''
  return course.remaining > 0 ? `余 ${course.remaining}` : '无余量'
}
</script>

<template>
  <div class="course-widget">
    <div v-if="!courses.length" class="course-empty">这张清单没有可展示的课程</div>

    <ul v-else class="course-list">
      <li
        v-for="course in courses"
        :key="course.course_id"
        class="course-item"
        :class="{ blocked: blockedReason(course) }"
      >
        <div class="course-head">
          <span class="course-name" :title="course.name">{{ course.name }}</span>
          <span class="course-id">{{ course.course_id }}</span>
          <button
            class="course-pick"
            :class="{ drop: isDrop }"
            :title="buttonTitle(course)"
            @click="pick(course)"
          >
            {{ actionLabel }}
          </button>
        </div>

        <div class="course-meta">
          <span v-if="course.teacher" class="meta-item">教师 {{ course.teacher }}</span>
          <span v-if="course.credits !== null" class="meta-item">{{ course.credits }} 学分</span>
          <span v-if="remainingText(course)" class="meta-item">{{ remainingText(course) }}</span>
          <span v-if="blockedReason(course)" class="meta-item warn">{{ blockedReason(course) }}</span>
        </div>

        <div v-if="course.slots.length" class="course-slots">
          <span v-for="slot in course.slots" :key="slot" class="slot-chip">{{ slot }}</span>
        </div>

        <div v-if="course.tags.length" class="course-tags">
          <span v-for="tag in course.tags" :key="tag" class="tag-chip">{{ tag }}</span>
        </div>
      </li>
    </ul>

    <div v-if="hint || footer || total" class="course-foot">
      <span v-if="total">共 {{ total }} 门</span>
      <span v-if="hint" class="foot-note">{{ hint }}</span>
      <span v-if="footer" class="foot-note">{{ footer }}</span>
    </div>
  </div>
</template>

<style scoped>
.course-widget {
  margin-top: 6px;
  padding: 10px;
  border: 1px solid rgba(100, 116, 139, 0.32);
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.55);
  font-size: 12px;
  color: #e2e8f0;
}
.course-empty {
  padding: 6px 2px;
  color: #94a3b8;
}

.course-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
  max-height: 320px;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: rgba(100, 116, 139, 0.45) transparent;
}
.course-list::-webkit-scrollbar { width: 6px; }
.course-list::-webkit-scrollbar-thumb {
  background: rgba(100, 116, 139, 0.45);
  border-radius: 3px;
}

.course-item {
  padding: 7px 9px;
  border: 1px solid rgba(100, 116, 139, 0.25);
  border-left: 3px solid rgba(56, 189, 248, 0.65);
  border-radius: 8px;
  background: rgba(30, 41, 59, 0.5);
}
.course-item.blocked { border-left-color: rgba(148, 163, 184, 0.5); }

.course-head {
  display: flex;
  align-items: center;
  gap: 6px;
}
.course-name {
  flex: 1;
  min-width: 0;
  font-size: 12.5px;
  font-weight: 600;
  color: #f8fafc;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.course-id {
  flex-shrink: 0;
  font-size: 10.5px;
  color: #64748b;
  font-variant-numeric: tabular-nums;
}
.course-pick {
  flex-shrink: 0;
  padding: 2px 8px;
  font-size: 11px;
  color: #7dd3fc;
  background: rgba(37, 99, 235, 0.18);
  border: 1px solid rgba(37, 99, 235, 0.45);
  border-radius: 999px;
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s, background 0.15s;
}
.course-pick:hover {
  color: #fff;
  border-color: #2563eb;
  background: rgba(37, 99, 235, 0.35);
}
/* 退课清单：按钮用暖色，和「选这门」区分开 */
.course-pick.drop {
  color: #fca5a5;
  background: rgba(239, 68, 68, 0.14);
  border-color: rgba(239, 68, 68, 0.45);
}
.course-pick.drop:hover {
  color: #fff;
  border-color: #dc2626;
  background: rgba(220, 38, 38, 0.45);
}

.course-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin-top: 3px;
  font-size: 11px;
  color: #94a3b8;
}
.meta-item.warn { color: #fcd34d; }

.course-slots {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 4px;
}
.slot-chip {
  padding: 1px 6px;
  font-size: 10.5px;
  color: #cbd5e1;
  background: rgba(51, 65, 85, 0.6);
  border: 1px solid rgba(100, 116, 139, 0.3);
  border-radius: 4px;
  white-space: nowrap;
}

.course-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 4px;
}
.tag-chip {
  padding: 0 6px;
  font-size: 10px;
  line-height: 1.6;
  color: #bae6fd;
  background: rgba(14, 116, 144, 0.35);
  border: 1px solid rgba(56, 189, 248, 0.35);
  border-radius: 999px;
}

.course-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 6px;
  font-size: 11px;
  color: #94a3b8;
}
.foot-note { color: #64748b; }
</style>
