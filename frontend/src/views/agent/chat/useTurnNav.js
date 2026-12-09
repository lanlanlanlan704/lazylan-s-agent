// 轮数导航：生成每轮的圆点与当前高亮，点击滚动到对应轮。
// 一轮 = 一个用户问题 + 对应回答；正在流式输出的那一轮也算一个点。
// 只碰 DOM 与滚动，不认识对话数据的内容。

import { computed, nextTick, ref } from 'vue'

// 当前轮的判定线：轮顶部越过正文上沿这个比例以内，就算"在看这一轮"
const ACTIVE_RATIO = 0.35

export function useTurnNav(bodyRef, turnCount) {
  const activeTurn = ref(0)

  // 少于一屏看不到时也照样生成，要不要显示由调用方决定
  const turns = computed(() => Array.from({ length: turnCount.value }, (_, i) => i))

  function turnElement(index) {
    const el = bodyRef.value
    if (!el) return null
    return el.querySelector(`[data-turn-index="${index}"]`)
  }

  // 滚动或翻页后更新当前轮：取"顶部已越过判定线"的最后一个轮
  function updateActive() {
    const el = bodyRef.value
    if (!el) return
    const top = el.getBoundingClientRect().top
    const line = el.clientHeight * ACTIVE_RATIO
    let current = 0
    for (let i = 0; i < turnCount.value; i += 1) {
      const node = turnElement(i)
      if (!node) continue
      // 轮顶相对正文上沿的位置：越过判定线就算"已经滚到这一轮"
      const offset = node.getBoundingClientRect().top - top
      if (offset <= line) current = i
      else break
    }
    activeTurn.value = current
  }

  async function jumpTo(index) {
    const node = turnElement(index)
    if (!node) return
    node.scrollIntoView({ block: 'start', behavior: 'smooth' })
    activeTurn.value = index
    // 平滑滚动过程中补两次校正，避免长气泡下判定线落后
    await nextTick()
    setTimeout(updateActive, 200)
    setTimeout(updateActive, 500)
  }

  return { turns, activeTurn, updateActive, jumpTo }
}
