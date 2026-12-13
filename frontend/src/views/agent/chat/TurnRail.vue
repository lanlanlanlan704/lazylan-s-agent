<script setup>
// 右侧隐形刻度轨：默认只剩一组细刻度（每条 = 最近 20 轮里的一轮），悬停展开目录卡片。
// 只碰 DOM 与滚动，不认识对话内容；标题、时间戳由调用方清洗后传进来。
//
// 交互：
//   - 点击刻度或目录项 → 平滑滚动到该轮，落点短暂微光；
//   - IntersectionObserver 监听视口内节点，滚动时同步高亮（不支持时退回几何计算）；
//   - 鼠标移出或点击后自动收起；
//   - 目录顶部可向上加载更早的记录（复用对话的向上分页），更早的轮次按天折叠；
//   - 每轮可星标，星标存 localStorage，按会话区分。

import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({
  // [{ index, key, title, createdAt }]，index 对应消息节点上的 data-turn-index；
  // key 是稳定标识（有后端 id 用 id，临时轮次用"距末尾的距离"）
  items: { type: Array, default: () => [] },
  // 滚动容器元素（ChatPanel 的 .drawer-body）
  scrollRoot: { type: Object, default: null },
  // 会话标识：星标按会话存 localStorage
  sessionKey: { type: String, default: '' },
  // 是否还有更早的记录可加载
  hasMore: { type: Boolean, default: false },
  loadingOlder: { type: Boolean, default: false },
  // 向上加载更早的一页，返回是否真的加载到了
  loadOlder: { type: Function, default: null }
})

// 活跃窗口：刻度只画最近 20 轮，更早的收进按天折叠的分组
const WINDOW = 20
const FLASH_MS = 650
const STORAGE_PREFIX = 'agent-turn-stars:'

const open = ref(false)
const active = ref(0)
const listRef = ref(null)
const railRef = ref(null)

// ---- 星标 ----
const starred = ref(new Set())
const expanded = ref(new Set())

function storageKey() {
  return STORAGE_PREFIX + (props.sessionKey || 'draft')
}

function loadStars() {
  try {
    const raw = localStorage.getItem(storageKey())
    const list = raw ? JSON.parse(raw) : []
    starred.value = new Set(Array.isArray(list) ? list : [])
  } catch {
    starred.value = new Set()
  }
}

function persistStars() {
  try {
    localStorage.setItem(storageKey(), JSON.stringify([...starred.value]))
  } catch {
    // 隐私模式等场景 localStorage 不可写：星标只在本次会话内有效
  }
}

// 星标点击不能触发整行跳转：必须在事件里 stopPropagation
function toggleStar(key, event) {
  event.stopPropagation()
  const next = new Set(starred.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  starred.value = next
  persistStars()
}

watch(() => props.sessionKey, loadStars, { immediate: true })

// ---- 目录数据 ----
// 最近 20 轮：刻度和带日期分隔的列表主体
const windowItems = computed(() => {
  const list = props.items
  return list.length > WINDOW ? list.slice(list.length - WINDOW) : list
})

// 更早的轮次：按天分组，默认折叠
const olderItems = computed(() => {
  const list = props.items
  return list.length > WINDOW ? list.slice(0, list.length - WINDOW) : []
})

const olderGroups = computed(() => {
  const groups = []
  for (const item of olderItems.value) {
    const dayKey = dayKeyOf(item.createdAt)
    const last = groups[groups.length - 1]
    if (last && last.dayKey === dayKey) {
      last.items.push(item)
    } else {
      groups.push({
        key: `g-${dayKey}-${item.key}`,
        dayKey,
        label: item.createdAt ? dayLabel(item.createdAt) : '更早',
        items: [item]
      })
    }
  }
  return groups
})

// 活跃窗口里的行：跨天时插一条日期分隔（今天 / 昨天 / M月D日，跨年才带年份）
const windowRows = computed(() => {
  const rows = []
  let prevDay = null
  for (const item of windowItems.value) {
    const dayKey = dayKeyOf(item.createdAt)
    if (dayKey !== 'none' && dayKey !== prevDay) {
      rows.push({ kind: 'day', key: `day-${item.key}`, label: dayLabel(item.createdAt) })
    }
    if (dayKey !== 'none') prevDay = dayKey
    rows.push({ kind: 'turn', key: item.key, item })
  }
  return rows
})

// 当前视口所在轮次对应的折叠分组（展开时自动打开它）
const activeGroup = computed(() =>
  olderGroups.value.find((group) => group.items.some((item) => item.index === active.value))
)

function groupHasStar(group) {
  return group.items.some((item) => starred.value.has(item.key))
}

function toggleGroup(key) {
  const next = new Set(expanded.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expanded.value = next
}

async function loadMore() {
  if (!props.hasMore || props.loadingOlder || !props.loadOlder) return
  // 弹窗保持打开：加载完直接看到新出现的分组
  await props.loadOlder()
}

// ---- 日期 ----
const DAY_MS = 86400000

function startOfDay(date) {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
}

function dayKeyOf(ts) {
  if (!ts) return 'none'
  const d = new Date(Number(ts) * 1000)
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`
}

function dayLabel(ts) {
  if (!ts) return ''
  const d = new Date(Number(ts) * 1000)
  const now = new Date()
  const diff = Math.round((startOfDay(now) - startOfDay(d)) / DAY_MS)
  if (diff === 0) return '今天'
  if (diff === 1) return '昨天'
  if (d.getFullYear() === now.getFullYear()) return `${d.getMonth() + 1}月${d.getDate()}日`
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`
}

function timeLabel(ts) {
  if (!ts) return ''
  const d = new Date(Number(ts) * 1000)
  const pad = (n) => String(n).padStart(2, '0')
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`
}

// ---- ScrollSpy ----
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

// 展开时定位到当前项：当前轮在折叠分组里就先展开该组，再把行滚进可视范围
watch(open, async (isOpen) => {
  if (!isOpen) return
  const group = activeGroup.value
  if (group && !expanded.value.has(group.key)) {
    expanded.value = new Set([...expanded.value, group.key])
  }
  await nextTick()
  const list = listRef.value
  const current = list?.querySelector('.rail-item.active')
  if (list && current) current.scrollIntoView({ block: 'nearest' })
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
    <!-- 收起态：最近 20 轮每轮一条刻度，当前项更长并高亮，星标项为琥珀色 -->
    <div class="rail-ticks">
      <button
        v-for="item in windowItems"
        :key="item.key"
        class="rail-tick"
        :class="{ active: item.index === active, starred: starred.has(item.key) }"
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
        <div ref="listRef" class="rail-list">
          <!-- 向上加载更早的记录：复用对话的向上分页，加载时弹窗不关 -->
          <button
            v-if="hasMore"
            class="rail-more"
            :disabled="loadingOlder"
            @click="loadMore"
          >{{ loadingOlder ? '加载中…' : `↑ 加载更早 ${WINDOW} 轮` }}</button>
          <div v-else-if="olderGroups.length" class="rail-all">已加载全部</div>

          <!-- 更早的轮次：按天折叠，组内有过星标时标题带一个琥珀小点 -->
          <div v-for="group in olderGroups" :key="group.key" class="rail-group">
            <button
              class="rail-group-head"
              :class="{ open: expanded.has(group.key) }"
              :aria-expanded="expanded.has(group.key)"
              @click="toggleGroup(group.key)"
            >
              <span class="rail-chevron" aria-hidden="true">
                <svg viewBox="0 0 12 12" width="10" height="10"><path d="M4 2l4 4-4 4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" /></svg>
              </span>
              <span class="rail-group-label">{{ group.label }}</span>
              <span class="rail-group-count">· {{ group.items.length }} 轮</span>
              <span v-if="groupHasStar(group)" class="rail-group-dot" aria-label="含星标"></span>
            </button>
            <template v-if="expanded.has(group.key)">
              <div
                v-for="item in group.items"
                :key="item.key"
                class="rail-item"
                :class="{ active: item.index === active, starred: starred.has(item.key) }"
                role="button"
                tabindex="0"
                :title="item.title"
                @click="jump(item.index)"
                @keydown.enter="jump(item.index)"
              >
                <span class="rail-no">{{ item.index + 1 }}</span>
                <span class="rail-title">{{ item.title }}</span>
                <button
                  class="rail-star"
                  :class="{ on: starred.has(item.key) }"
                  :aria-label="starred.has(item.key) ? '取消星标' : '星标这一轮'"
                  @click="toggleStar(item.key, $event)"
                >
                  <svg viewBox="0 0 16 16" width="11" height="11" aria-hidden="true">
                    <path d="M8 1.6l1.9 3.9 4.3.6-3.1 3 .7 4.3L8 11.4l-3.8 2 .7-4.3-3.1-3 4.3-.6z" />
                  </svg>
                </button>
                <span class="rail-time">{{ timeLabel(item.createdAt) }}</span>
              </div>
            </template>
          </div>

          <!-- 活跃窗口：最近 20 轮，跨天处插入日期分隔 -->
          <template v-for="row in windowRows" :key="row.key">
            <div v-if="row.kind === 'day'" class="rail-day">{{ row.label }}</div>
            <div
              v-else
              class="rail-item"
              :class="{ active: row.item.index === active, starred: starred.has(row.item.key) }"
              role="button"
              tabindex="0"
              :title="row.item.title"
              @click="jump(row.item.index)"
              @keydown.enter="jump(row.item.index)"
            >
              <span class="rail-no">{{ row.item.index + 1 }}</span>
              <span class="rail-title">{{ row.item.title }}</span>
              <button
                class="rail-star"
                :class="{ on: starred.has(row.item.key) }"
                :aria-label="starred.has(row.item.key) ? '取消星标' : '星标这一轮'"
                @click="toggleStar(row.item.key, $event)"
              >
                <svg viewBox="0 0 16 16" width="11" height="11" aria-hidden="true">
                  <path d="M8 1.6l1.9 3.9 4.3.6-3.1 3 .7 4.3L8 11.4l-3.8 2 .7-4.3-3.1-3 4.3-.6z" />
                </svg>
              </button>
              <span class="rail-time">{{ timeLabel(row.item.createdAt) }}</span>
            </div>
          </template>
        </div>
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
  --rail-text-faint: #64748b;
  --rail-surface: #1e293b;
  --rail-border: rgba(100, 116, 139, 0.4);
  --rail-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);
  --rail-radius: 10px;
  /* 星标：琥珀色，与选课卡片的警示色同一族 */
  --rail-star: #fbbf24;
  --rail-star-line: #f59e0b;
  --rail-star-soft: rgba(245, 158, 11, 0.1);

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
.turn-rail.open { width: 256px; }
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
/* 星标优先于灰色；同时又是当前轮时保留更长的刻度 + 琥珀色 */
.rail-tick.starred {
  background: var(--rail-star);
}
.rail-tick.starred:hover { background: #fcd34d; }
.rail-tick.starred.active {
  width: 16px;
  background: var(--rail-star);
  box-shadow: 0 0 6px rgba(245, 158, 11, 0.7);
}

.rail-card {
  position: absolute;
  top: 50%;
  right: 22px;
  transform: translateY(-50%);
  width: 232px;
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
  flex: 1;
  min-height: 0;
  margin: 0;
  padding: 4px;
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

/* 向上加载更早：细线按钮，加载中置灰 */
.rail-more {
  display: block;
  width: 100%;
  padding: 5px 8px;
  margin-bottom: 2px;
  font-size: 11.5px;
  color: var(--rail-text-dim);
  text-align: center;
  background: transparent;
  border: 1px dashed rgba(100, 116, 139, 0.35);
  border-radius: 6px;
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s;
}
.rail-more:hover:not(:disabled) {
  color: var(--rail-text);
  border-color: rgba(148, 163, 184, 0.55);
}
.rail-more:disabled { cursor: default; opacity: 0.6; }
.rail-all {
  padding: 4px 8px 6px;
  font-size: 11px;
  color: var(--rail-text-faint);
  text-align: center;
}

/* 更早的轮次：按天折叠的分组 */
.rail-group { margin-bottom: 2px; }
.rail-group-head {
  display: flex;
  align-items: center;
  gap: 4px;
  width: 100%;
  padding: 5px 8px;
  font-size: 11.5px;
  color: var(--rail-text-dim);
  text-align: left;
  background: rgba(100, 116, 139, 0.1);
  border: none;
  border-radius: 6px;
  cursor: pointer;
  transition: color 0.15s, background 0.15s;
}
.rail-group-head:hover { color: var(--rail-text); }
.rail-chevron {
  display: inline-flex;
  align-items: center;
  transition: transform 0.15s ease;
}
.rail-group-head.open .rail-chevron { transform: rotate(90deg); }
.rail-group-label { flex-shrink: 0; }
.rail-group-count {
  flex: 1;
  min-width: 0;
  color: var(--rail-text-faint);
}
.rail-group-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--rail-star);
  box-shadow: 0 0 4px rgba(251, 191, 36, 0.7);
}

/* 活跃窗口里的日期分隔 */
.rail-day {
  padding: 6px 8px 3px;
  font-size: 10.5px;
  color: var(--rail-text-faint);
  letter-spacing: 0.02em;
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
/* 星标项：琥珀左竖条 + 淡暖底色，位置不动 */
.rail-item.starred {
  color: var(--rail-text);
  background: var(--rail-star-soft);
  box-shadow: inset 2px 0 0 var(--rail-star-line);
}
.rail-item.starred:hover { background: rgba(245, 158, 11, 0.16); }
.rail-no {
  flex-shrink: 0;
  min-width: 14px;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--rail-text-faint);
}
.rail-item.active .rail-no { font-weight: 700; }
.rail-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 时间固定在最右，星标在时间左侧：悬浮出现时不会压住 HH:mm */
.rail-time {
  flex-shrink: 0;
  font-size: 10.5px;
  font-variant-numeric: tabular-nums;
  color: var(--rail-text-faint);
}
.rail-star {
  flex-shrink: 0;
  /* 行内是 baseline 对齐，星标改为与行高中线对齐，和 HH:mm 齐平 */
  align-self: center;
  width: 14px;
  height: 14px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--rail-text-faint);
  background: transparent;
  border: none;
  border-radius: 3px;
  cursor: pointer;
  opacity: 0;
  transition: opacity 0.15s, color 0.15s, transform 0.15s;
}
.rail-star svg path { fill: none; stroke: currentColor; stroke-width: 1.4; }
.rail-item:hover .rail-star,
.rail-star:focus-visible { opacity: 1; }
.rail-star:hover { color: var(--rail-star); transform: scale(1.15); }
/* 已星标：始终显示，实心亮黄 */
.rail-star.on {
  opacity: 1;
  color: var(--rail-star);
}
.rail-star.on svg path {
  fill: var(--rail-star);
  stroke: var(--rail-star);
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
  .rail-item,
  .rail-chevron,
  .rail-star {
    transition: none;
  }
}
</style>
