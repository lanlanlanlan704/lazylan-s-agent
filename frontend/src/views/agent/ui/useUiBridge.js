// 界面状态上报：每次发消息带上"当前在哪一页、选中了什么"；
// 上一轮失败的界面动作也在这里记着，下一次发送时回传给模型纠正说法。
// 状态由各页面的 registerPage({ getState }) 提供，这里只管汇总。

import { getPage } from './registry'

const PAGE_BY_ROUTE = { profile: 'profile' }

let pendingFeedback = []
// 当前路由名：助手外壳监听路由变化后写入（useChat 不在 setup 里读 route）
let currentRoute = ''

export function setCurrentRoute(name) {
  currentRoute = name || ''
}

export function pageNameOf(routeName) {
  return PAGE_BY_ROUTE[routeName || currentRoute] || ''
}

// 当前页面的界面上下文；没有界面能力时返回 undefined
export function buildUiContext(routeName) {
  const page = pageNameOf(routeName)
  if (!page) return undefined
  const entry = getPage(page)
  let state = {}
  try {
    state = entry?.getState?.() || {}
  } catch (e) {
    state = {}
  }
  return {
    page,
    actions: Object.keys(entry?.actions || {}),
    state
  }
}

// 记一条失败结果，下一次发送时带回（只保留最近 5 条）
export function rememberFeedback(target, message) {
  if (!target || !message) return
  pendingFeedback.push({ target, message, ok: false })
  if (pendingFeedback.length > 5) pendingFeedback = pendingFeedback.slice(-5)
}

// 取出待回传的失败结果并清空
export function takeFeedback() {
  const items = pendingFeedback
  pendingFeedback = []
  return items
}
