// 悬浮按钮拖动：像拖动 Windows 桌面图标那样——按下即跟手，松手立即停住，
// 拖到屏幕边缘就被挡住，不做惯性甩动、不做边缘吸附。
// 位置只在当前页面内有效：刷新或重新打开页面后，按钮回到右下角默认位置。

import { onBeforeUnmount, onMounted, ref } from 'vue'

const EDGE = 8
const FAB_SIZE = 60

export function useDraggableFab() {
  // null 表示使用默认的右下角定位（right/bottom）
  const position = ref({ x: null, y: null })
  const dragging = ref(false)

  let start = null
  let moved = false

  // 最近一次拖动时认识到的容器尺寸，clamp 用它换算边界
  let containerSize = { width: 0, height: 0 }

  function measureContainer(el) {
    const parent = el?.offsetParent
    if (parent) {
      containerSize = { width: parent.clientWidth, height: parent.clientHeight }
    } else {
      containerSize = { width: window.innerWidth, height: window.innerHeight }
    }
  }

  // 位置是容器坐标：限制在容器内，不越出抽屉所在的 .twin-screen
  function clampToViewport(p) {
    const w = containerSize.width || window.innerWidth
    const h = containerSize.height || window.innerHeight
    const maxX = Math.max(EDGE, w - FAB_SIZE - EDGE)
    const maxY = Math.max(EDGE, h - FAB_SIZE - EDGE)
    return {
      x: Math.min(Math.max(p.x, EDGE), maxX),
      y: Math.min(Math.max(p.y, EDGE), maxY)
    }
  }

  // 定位用的坐标是"相对 offsetParent"（.twin-screen，从顶栏下方开始），
  // 而指针事件、getBoundingClientRect 都是视口坐标，必须换算。
  function containerOrigin(el, rect) {
    const parent = el?.offsetParent
    if (!parent) return { x: 0, y: 0 }
    const pr = parent.getBoundingClientRect()
    return { x: pr.left, y: pr.top }
  }

  function onPointerDown(event) {
    if (event.button !== undefined && event.button !== 0) return
    const el = event.currentTarget
    const rect = el.getBoundingClientRect()
    measureContainer(el)
    const origin = containerOrigin(el, rect)

    // 第一次按下时把视觉位置固化成显式的 left/top（相对容器），
    // 否则定位靠 right/bottom，拖动后改 left/top 会让元素跳一下。
    if (position.value.x === null) {
      position.value = clampToViewport({ x: rect.left - origin.x, y: rect.top - origin.y })
    }
    // 抓取偏移：指针相对图标左上角的位置，拖动时保持不变，
    // 指针就一直停在你按下的那个点上，图标不会跳到中心或左上角。
    start = {
      pointerX: event.clientX,
      pointerY: event.clientY,
      grabOffsetX: event.clientX - rect.left,
      grabOffsetY: event.clientY - rect.top,
      originX: origin.x,
      originY: origin.y
    }
    moved = false
    dragging.value = true
    try {
      event.currentTarget.setPointerCapture?.(event.pointerId)
    } catch (e) {
      // 合成事件或旧浏览器不支持捕获
    }
  }

  function onPointerMove(event) {
    if (!start) return
    const dx = event.clientX - start.pointerX
    const dy = event.clientY - start.pointerY
    if (!moved && Math.abs(dx) + Math.abs(dy) > 4) moved = true
    if (!moved) return

    // 指针视口坐标 → 减去抓取偏移得到图标视口左上角 → 再减去容器原点
    // 换算成 left/top 使用的容器坐标
    position.value = clampToViewport({
      x: event.clientX - start.grabOffsetX - start.originX,
      y: event.clientY - start.grabOffsetY - start.originY
    })
  }

  function onPointerUp(event) {
    if (!start) return
    try {
      event.currentTarget.releasePointerCapture?.(event.pointerId)
    } catch (e) {
      // 与 setPointerCapture 对应
    }
    start = null
    dragging.value = false
  }

  // 返回 true 表示这次是拖动而不是点击
  function consumedAsDrag() {
    return moved
  }

  // 把按钮放回默认的右下角
  function reset() {
    position.value = { x: null, y: null }
  }

  // 窗口缩放后若图标跑到视口外，拉回可见范围之内
  function onWindowResize() {
    if (position.value.x !== null) {
      position.value = clampToViewport(position.value)
    }
  }

  onMounted(() => {
    window.addEventListener('resize', onWindowResize)
  })
  onBeforeUnmount(() => window.removeEventListener('resize', onWindowResize))

  return {
    position,
    dragging,
    onPointerDown,
    onPointerMove,
    onPointerUp,
    consumedAsDrag,
    reset
  }
}
