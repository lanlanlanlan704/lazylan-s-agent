// 定位：找 [data-agent-target]、滚动到可见、聚焦输入框。
// 只碰 DOM，不认识 Agent 的业务。

export function findTarget(focus) {
  if (!focus) return null
  return document.querySelector(`[data-agent-target="${focus}"]`)
}

// 轮询等元素出现：弹窗刚打开、数据刚回来时元素可能还没渲染
export function waitForTarget(focus, timeout = 3000, interval = 100) {
  const deadline = Date.now() + timeout
  return new Promise((resolve) => {
    const tick = () => {
      const el = findTarget(focus)
      if (el) return resolve(el)
      if (Date.now() >= deadline) return resolve(null)
      setTimeout(tick, interval)
    }
    tick()
  })
}

export function scrollToTarget(el) {
  el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'smooth' })
}

export function focusFirstInput(el) {
  const input = el?.querySelector('input, textarea, select')
  if (input) {
    input.focus({ preventScroll: true })
    scrollToTarget(input)
  }
}
