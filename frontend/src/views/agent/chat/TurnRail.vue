<script setup>
// 右侧隐形刻度轨：默认只剩一组细刻度（每条 = 一轮对话），悬停展开目录卡片。
// 只碰 DOM 与滚动，不认识对话内容；标题由调用方清洗后传进来。
//
// 交互：
//   - 点击刻度或目录项 → 平滑滚动到该轮，落点短暂微光；
//   - IntersectionObserver 监听视口内节点，滚动时同步高亮（不支持时退回几何计算）；
//   - 鼠标移出或点击后自动收起。

import { nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({
  // [{ index, title }]，index 对应消息节点上的 data-turn-index
  items: { type: Array, default: () => [] },
  // 滚动容器元素（ChatPanel 的 .drawer-body）
  scrollRoot: { type: Object, default: null }
})

const open = ref(false)
const active = ref(0)
const listRef = ref(null)
const railRef = ref(null)

// 微光时长与卡片收起延迟
const FLASH_MS = 650

let observer = null
let scrollFallback = false
let settleTimer = 0
const visible = new Map()

function rootEl() {
  return props.scrollRoot || null
}

function turnElement(index) {
  const el = rootEl()
  return el ? el.querySelector(`[data-turn-index="${index}"]`) : null
}

// 几何兜底：取"顶部已越过正文 35% 处"的最后一轮
function pickByGeometry() {
  const el = rootEl()
  if (!el) return
  const line = el.getBoundingClientRect().top + el.clientHeight * 0.35
  let current = 0
  for (const item of props.items) {
    const node = turnElement(item.index)
    if (!node) continue
    if (node.getBoundingClientRect().top <= line) current = item.index
    else break
  }
  active.value = current
}

function onObserver(entries) {
  for (const entry of entries) {
    const index = Number(entry.target.dataset.turnIndex)
    if (entry.isIntersecting) visible.set(index, entry.boundingClientRect.top)
    else visible.delete(index)
  }
  if (visible.size) {
    active.value = Math.min(...visible.keys())
  } else {
    pickByGeometry()
  }
}

function observeTurns() {
  const el = rootEl()
  if (!el) return
  if (observer) {
    observer.disconnect()
    visible.clear()
  }
  if (typeof IntersectionObserver === 'undefined') {
    // 老内核：退回滚动监听（只挂一次）
    if (!scrollFallback) {
      el.addEventListener('scroll', pickByGeometry, { passive: true })
      scrollFallback = true
    }
    pickByGeometry()
    return
  }
  if (!observer) {
    observer = new IntersectionObserver(onObserver, {
      root: el,
      // 只看靠近正文上沿的一条窄带，谁越过了它谁就是当前轮
      rootMargin: '-30% 0px -55% 0px',
      threshold: 0
    })
  }
  for (const item of props.items) {
    const node = turnElement(item.index)
    if (node) observer.observe(node)
  }
  if (!visible.size) pickByGeometry()
}

// 记录增减、切换会话、流式开始/结束都会换一份 items，重新挂观察；
// immediate 保证首帧就挂上（父组件的 scrollRoot ref 在模板里已解包成元素）
watch(
  () => props.items,
  () => nextTick(observeTurns),
  { immediate: true }
)
watch(
  () => props.scrollRoot,
  () => nextTick(observeTurns),
  { immediate: true }
)

// 展开时把当前项滚到卡片可视范围内
watch(open, (isOpen) => {
  if (!isOpen) return
  nextTick(() => {
    const list = listRef.value
    const current = list?.querySelector('.rail-item.active')
    if (list && current) current.scrollIntoView({ block: 'nearest' })
  })
})

// 落点微光：目标节点在 ChatPanel 里、样式被 scoped，用内联动画 + Web Animations 直接作用在节点本身
function flash(node, el) {
  let done = false
  const fire = () => {
    if (done) return
    done = true
    clearTimeout(settleTimer)
    el?.removeEventListener('scrollend', fire)
    node.animate(
      [
        { backgroundColor: 'rgba(37, 99, 235, 0.15)', boxShadow: '0 0 0 2px rgba(37, 99, 235, 0.45)' },
        { backgroundColor: 'rgba(37, 99, 235, 0)', boxShadow: '0 0 0 2px rgba(37, 99, 235, 0)' }
      ],
      { duration: FLASH_MS, easing: 'ease-out' }
    )
  }
  if (el) el.addEventListener('scrollend', fire, { once: true })
  // 不支持 scrollend 的浏览器：给平滑滚动留够时间后直接亮
  settleTimer = setTimeout(fire, 600)
}

function jump(index) {
  const node = turnElement(index)
  if (!node) return
  active.value = index
  open.value = false
  node.scrollIntoView({ block: 'start', behavior: 'smooth' })
  flash(node, rootEl())
}

function onEnter() {
  open.value = true
}

function onLeave() {
  open.value = false
}

onBeforeUnmount(() => {
  clearTimeout(settleTimer)
  if (observer) observer.disconnect()
  const el = rootEl()
  if (el && scrollFallback) el.removeEventListener('scroll', pickByGeometry)
})
</script>

<template>
  <div
    ref="railRef"
    class="turn-rail"
    :class="{ open }"
    aria-label="对话目录"
    @mouseenter="onEnter"
    @mouseleave="onLeave"
  >
    <!-- 收起态：每条刻度对应一轮，当前项更长并高亮 -->
    <div class="rail-ticks">
      <button
        v-for="item in items"
        :key="item.index"
        class="rail-tick"
        :class="{ active: item.index === active }"
        :title="`第 ${item.index + 1} 轮：${item.title}`"
        :aria-label="`跳到第 ${item.index + 1} 轮：${item.title}`"
        @click="jump(item.index)"
      ></button>
    </div>

    <!-- 展开态：目录卡片浮在刻度左侧，长列表内部滚动 -->
    <transition name="rail-fade">
      <div v-if="open" class="rail-card" role="navigation" aria-label="对话目录列表">
        <div class="rail-card-head">
          <span>目录</span>
          <span class="rail-count">{{ items.length }} 轮</span>
        </div>
        <ul ref="listRef" class="rail-list">
          <li v-for="item in items" :key="item.index">
            <button
              class="rail-item"
              :class="{ active: item.index === active }"
              :title="item.title"
              @click="jump(item.index)"
            >
              <span class="rail-no">{{ item.index + 1 }}</span>
              <span class="rail-title">{{ item.title }}</span>
            </button>
          </li>
        </ul>
      </div>
    </transition>
  </div>
</template>

<style scoped>
/* 配色全部取项目现有色板（与上传菜单、审批卡片同一套值），集中声明方便将来接主题 */
.turn-rail {
  --rail-accent: #2563eb;
  --rail-accent-soft: rgba(37, 99, 235, 0.15);
  --rail-text: #e2e8f0;
  --rail-text-dim: #94a3b8;
  --rail-surface: #1e293b;
  --rail-border: rgba(100, 116, 139, 0.4);
  --rail-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);
  --rail-radius: 10px;

  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: 18px;
  z-index: 3;
  /* 容器本身不接收鼠标：展开后铺开的透明区域不能挡住下面的消息点击 */
  pointer-events: none;
}
/* 展开时向左整块铺开：刻度与卡片之间不留缝隙，鼠标横移不会掉出悬停区 */
.turn-rail.open { width: 244px; }
.rail-ticks,
.rail-card { pointer-events: auto; }

.rail-ticks {
  position: absolute;
  top: 50%;
  right: 8px;
  transform: translateY(-50%);
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
  padding: 4px 0;
  max-height: 70%;
}

.rail-tick {
  position: relative;
  width: 8px;
  height: 2px;
  padding: 0;
  border: none;
  border-radius: 1px;
  background: rgba(148, 163, 184, 0.45);
  cursor: pointer;
  transition: width 0.18s ease, background 0.18s ease;
}
/* 加大点击热区，但不改变刻度的视觉长度 */
.rail-tick::before {
  content: '';
  position: absolute;
  left: -6px;
  right: 0;
  top: -4px;
  bottom: -4px;
}
.rail-tick:hover {
  width: 12px;
  background: #7dd3fc;
}
/* 当前视口所在的节点：刻度更长 + 主强调色 */
.rail-tick.active {
  width: 16px;
  background: var(--rail-accent);
  box-shadow: 0 0 6px rgba(37, 99, 235, 0.7);
}

.rail-card {
  position: absolute;
  top: 50%;
  right: 22px;
  transform: translateY(-50%);
  width: 216px;
  max-height: 58%;
  display: flex;
  flex-direction: column;
  background: var(--rail-surface);
  border: 1px solid var(--rail-border);
  border-radius: var(--rail-radius);
  box-shadow: var(--rail-shadow);
  overflow: hidden;
  font-size: 12.5px;
  color: var(--rail-text);
}
.rail-card-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--rail-text);
  border-bottom: 1px solid rgba(100, 116, 139, 0.25);
}
.rail-count {
  font-size: 11px;
  font-weight: 400;
  color: var(--rail-text-dim);
}

.rail-list {
  margin: 0;
  padding: 4px;
  list-style: none;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: rgba(100, 116, 139, 0.45) transparent;
}
.rail-list::-webkit-scrollbar { width: 4px; }
.rail-list::-webkit-scrollbar-track { background: transparent; }
.rail-list::-webkit-scrollbar-thumb {
  background: rgba(100, 116, 139, 0.45);
  border-radius: 2px;
}

.rail-item {
  display: flex;
  align-items: baseline;
  gap: 8px;
  width: 100%;
  padding: 5px 8px;
  text-align: left;
  color: var(--rail-text-dim);
  background: transparent;
  border: none;
  border-radius: 6px;
  cursor: pointer;
  transition: color 0.15s, background 0.15s;
}
.rail-item:hover {
  color: var(--rail-text);
  background: rgba(148, 163, 184, 0.12);
}
.rail-item.active {
  color: var(--rail-text);
  background: var(--rail-accent-soft);
}
.rail-item.active .rail-no { color: var(--rail-accent); }
.rail-no {
  flex-shrink: 0;
  min-width: 14px;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: #64748b;
}
.rail-item.active .rail-no { font-weight: 700; }
.rail-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rail-fade-enter-active,
.rail-fade-leave-active {
  transition: opacity 0.16s ease, transform 0.16s ease;
}
.rail-fade-enter-from,
.rail-fade-leave-to {
  opacity: 0;
  transform: translateY(-50%) translateX(6px);
}

@media (prefers-reduced-motion: reduce) {
  .rail-card,
  .rail-tick,
  .rail-item {
    transition: none;
  }
}
</style>
