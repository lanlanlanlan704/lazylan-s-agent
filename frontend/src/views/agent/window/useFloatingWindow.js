// 浮动窗口：位置、大小、拖动与八方向缩放。
// 只处理窗口几何和指针事件，不关心窗口里显示什么。

import { onBeforeUnmount, onMounted, ref } from 'vue'

const DRAWER_WIDTH = 560
const EDGE_GAP = 8
const MIN_WIDTH = 320
const MIN_HEIGHT = 360
const TOP_MIN = 64

export function useFloatingWindow() {
  const drawerRef = ref(null)
  const position = ref({ x: 0, y: 80 })
  const size = ref({ width: DRAWER_WIDTH, height: 640 })
  let dragOffset = null
  let resizeStart = null

  function clamp(value, min, max) {
    return Math.min(Math.max(value, min), Math.max(min, max))
  }

  function drawerWidth() {
    return drawerRef.value?.offsetWidth || Math.min(DRAWER_WIDTH, window.innerWidth - EDGE_GAP * 2)
  }

  function drawerHeight() {
    return drawerRef.value?.offsetHeight || Math.min(640, window.innerHeight - 96)
  }

  function clampIntoView() {
    const maxW = window.innerWidth - EDGE_GAP * 2
    const maxH = window.innerHeight - TOP_MIN - EDGE_GAP

    size.value = {
      width: clamp(size.value.width, Math.min(MIN_WIDTH, maxW), maxW),
      height: clamp(size.value.height, Math.min(MIN_HEIGHT, maxH), maxH)
    }
    position.value = {
      x: clamp(position.value.x, EDGE_GAP, window.innerWidth - size.value.width - EDGE_GAP),
      y: clamp(position.value.y, TOP_MIN, window.innerHeight - size.value.height - EDGE_GAP)
    }
  }

  function initPosition() {
    size.value = {
      width: Math.min(DRAWER_WIDTH, window.innerWidth - EDGE_GAP * 2),
      height: Math.min(640, window.innerHeight - 96)
    }
    position.value = {
      x: Math.max(EDGE_GAP, window.innerWidth - size.value.width - 24),
      y: 80
    }
  }

  function onResizeStart(event, direction) {
    event.preventDefault()
    event.stopPropagation()

    resizeStart = {
      x: event.clientX,
      y: event.clientY,
      left: position.value.x,
      top: position.value.y,
      right: position.value.x + size.value.width,
      bottom: position.value.y + size.value.height,
      direction
    }
    window.addEventListener('pointermove', onResizeMove)
    window.addEventListener('pointerup', onResizeEnd)
  }

  function onResizeMove(event) {
    if (!resizeStart) return

    const { direction } = resizeStart
    const dx = event.clientX - resizeStart.x
    const dy = event.clientY - resizeStart.y

    let left = resizeStart.left
    let top = resizeStart.top
    let right = resizeStart.right
    let bottom = resizeStart.bottom

    if (direction.includes('e')) right += dx
    if (direction.includes('w')) left += dx
    if (direction.includes('s')) bottom += dy
    if (direction.includes('n')) top += dy

    // 限制在可视区域内
    left = clamp(left, EDGE_GAP, window.innerWidth - MIN_WIDTH - EDGE_GAP)
    top = clamp(top, TOP_MIN, window.innerHeight - MIN_HEIGHT - EDGE_GAP)
    right = clamp(right, EDGE_GAP + MIN_WIDTH, window.innerWidth - EDGE_GAP)
    bottom = clamp(bottom, TOP_MIN + MIN_HEIGHT, window.innerHeight - EDGE_GAP)

    // 保证最小尺寸：拖动的那条边不能越过另一条边
    if (direction.includes('w')) left = Math.max(EDGE_GAP, Math.min(left, right - MIN_WIDTH))
    if (direction.includes('e')) right = Math.min(window.innerWidth - EDGE_GAP, Math.max(right, left + MIN_WIDTH))
    if (direction.includes('n')) top = Math.max(TOP_MIN, Math.min(top, bottom - MIN_HEIGHT))
    if (direction.includes('s')) bottom = Math.min(window.innerHeight - EDGE_GAP, Math.max(bottom, top + MIN_HEIGHT))

    position.value = { x: left, y: top }
    size.value = { width: right - left, height: bottom - top }
  }

  function onResizeEnd() {
    resizeStart = null
    window.removeEventListener('pointermove', onResizeMove)
    window.removeEventListener('pointerup', onResizeEnd)
  }

  function onDragStart(event) {
    // 点标题栏上的按钮时不触发拖动
    if (event.target.closest('button, input')) return

    dragOffset = {
      x: event.clientX - position.value.x,
      y: event.clientY - position.value.y
    }
    window.addEventListener('pointermove', onDragMove)
    window.addEventListener('pointerup', onDragEnd)
    event.preventDefault()
  }

  function onDragMove(event) {
    if (!dragOffset) return
    position.value = {
      x: clamp(event.clientX - dragOffset.x, EDGE_GAP, window.innerWidth - drawerWidth() - EDGE_GAP),
      y: clamp(event.clientY - dragOffset.y, TOP_MIN, window.innerHeight - drawerHeight() - EDGE_GAP)
    }
  }

  function onDragEnd() {
    dragOffset = null
    window.removeEventListener('pointermove', onDragMove)
    window.removeEventListener('pointerup', onDragEnd)
  }

  onMounted(() => {
    initPosition()
    window.addEventListener('resize', clampIntoView)
  })

  onBeforeUnmount(() => {
    window.removeEventListener('resize', clampIntoView)
    onDragEnd()
    onResizeEnd()
  })

  return {
    drawerRef,
    position,
    size,
    onDragStart,
    onResizeStart,
    clampIntoView
  }
}
