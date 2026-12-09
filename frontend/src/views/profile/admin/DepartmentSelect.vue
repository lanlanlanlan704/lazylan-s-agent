<script setup>
// 学院下拉：原生 select 的弹出层跟不了深色主题，这里用自定义菜单。
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps({
  modelValue: { type: String, default: '' },
  options: { type: Array, default: () => [] },
  placeholder: { type: String, default: '全校公开' },
  // 是否允许清空；用户管理里学院必选，知识库上传允许“全校公开”
  allowEmpty: { type: Boolean, default: true }
})

const emit = defineEmits(['update:modelValue'])

const open = ref(false)
const root = ref(null)
const triggerRef = ref(null)
const menuRef = ref(null)
const menuStyle = ref({})

const selectedName = computed(() => {
  const hit = props.options.find((item) => item.name === props.modelValue)
  return hit ? hit.name : props.modelValue
})

function updateRect() {
  const rect = triggerRef.value?.getBoundingClientRect()
  if (!rect) return
  menuStyle.value = {
    left: `${rect.left}px`,
    top: `${rect.bottom + 4}px`,
    width: `${rect.width}px`
  }
}

function onScroll(event) {
  // 菜单自己的滚动不算，否则一滚就把菜单关掉
  if (menuRef.value?.contains(event.target)) return
  close()
}

function removeWindowListeners() {
  window.removeEventListener('scroll', onScroll, true)
  window.removeEventListener('resize', close)
}

function close() {
  open.value = false
  removeWindowListeners()
}

function toggle() {
  if (open.value) {
    close()
    return
  }
  open.value = true
  nextTick(updateRect)
  // 页面一滚动菜单就跟着错位，直接关掉；菜单内部滚动除外
  window.addEventListener('scroll', onScroll, true)
  window.addEventListener('resize', close)
}

function choose(name) {
  emit('update:modelValue', name)
  close()
}

function onDocumentClick(event) {
  if (root.value?.contains(event.target)) return
  if (menuRef.value?.contains(event.target)) return
  close()
}

onMounted(() => document.addEventListener('click', onDocumentClick))
onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick)
  removeWindowListeners()
})
</script>

<template>
  <div ref="root" class="dept-select">
    <button
      ref="triggerRef"
      type="button"
      class="dept-trigger"
      :class="{ empty: !selectedName }"
      @click="toggle"
    >
      <span class="dept-name">{{ selectedName || placeholder }}</span>
      <span class="dept-caret">▾</span>
    </button>

    <Teleport to="body">
      <div v-if="open" ref="menuRef" class="dept-menu" :style="menuStyle">
      <button
        v-if="allowEmpty"
        type="button"
        class="dept-option"
        :class="{ active: !modelValue }"
        @click="choose('')"
      >
        {{ placeholder }}
      </button>
      <button
        v-for="item in options"
        :key="item.department_id"
        type="button"
        class="dept-option"
        :class="{ active: item.name === modelValue }"
        @click="choose(item.name)"
      >
        {{ item.name }}
      </button>
      <button
        v-if="modelValue && !options.some((item) => item.name === modelValue)"
        type="button"
        class="dept-option active"
        @click="choose(modelValue)"
      >
        {{ modelValue }}（需重新选择）
        </button>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.dept-select {
  position: relative;
  width: 100%;
}
.dept-trigger {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  padding: 9px 10px;
  font-size: 13px;
  color: #e2e8f0;
  text-align: left;
  background: rgba(15, 23, 42, 0.9);
  border: 1px solid rgba(56, 130, 246, 0.24);
  border-radius: 8px;
  cursor: pointer;
}
.dept-trigger:hover {
  border-color: rgba(56, 130, 246, 0.45);
}
.dept-trigger.empty .dept-name {
  color: #64748b;
}
.dept-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dept-caret {
  flex: none;
  font-size: 11px;
  color: #94a3b8;
}
.dept-menu {
  position: fixed;
  z-index: 60;
  max-height: 220px;
  overflow-y: auto;
  padding: 4px;
  background: #0f172a;
  border: 1px solid rgba(56, 130, 246, 0.35);
  border-radius: 8px;
  box-shadow: 0 12px 30px rgba(0, 0, 0, 0.55);
  scrollbar-width: thin;
  scrollbar-color: rgba(100, 116, 139, 0.45) transparent;
}
.dept-menu::-webkit-scrollbar {
  width: 6px;
}
.dept-menu::-webkit-scrollbar-track {
  background: transparent;
}
.dept-menu::-webkit-scrollbar-thumb {
  background: rgba(100, 116, 139, 0.45);
  border-radius: 3px;
}
.dept-menu::-webkit-scrollbar-thumb:hover {
  background: rgba(148, 163, 184, 0.65);
}
.dept-option {
  display: block;
  width: 100%;
  padding: 8px 10px;
  font-size: 13px;
  color: #cbd5e1;
  text-align: left;
  background: transparent;
  border: none;
  border-radius: 6px;
  cursor: pointer;
}
.dept-option:hover {
  background: rgba(37, 99, 235, 0.18);
  color: #e2e8f0;
}
.dept-option.active {
  background: rgba(37, 99, 235, 0.25);
  color: #bfdbfe;
}
</style>
