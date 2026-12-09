// 页面注册表：各页面把自己已有的函数登记进来，Agent 只能调用登记过的。
//
// 页面侧只写十几行、不碰任何 Agent 逻辑：
//   registerPage('profile', { openers, actions, getState, isBusy })
// 卸载时调用返回的函数注销。
// 执行器通过 waitForPage 等目标页注册完成——顺带就是"等页面加载好"。

const pages = new Map()
const waiters = new Map()

export function registerPage(name, options = {}) {
  const entry = {
    openers: options.openers || {},
    actions: options.actions || {},
    getState: options.getState || (() => ({})),
    isBusy: options.isBusy || (() => false)
  }
  pages.set(name, entry)
  const pending = waiters.get(name)
  if (pending) {
    pending.forEach((resolve) => resolve(entry))
    pending.clear()
  }
  return () => {
    // 只有当前登记的仍是本次登记时才删，避免快速切换页面误删新的登记
    if (pages.get(name) === entry) pages.delete(name)
  }
}

export function getPage(name) {
  return pages.get(name) || null
}

// 等目标页注册完成；超时返回 null（执行器按"页面没准备好"报失败）
export function waitForPage(name, timeout = 5000) {
  if (pages.has(name)) return Promise.resolve(pages.get(name))
  if (!name) return Promise.resolve(null)
  return new Promise((resolve) => {
    const set = waiters.get(name) || new Set()
    waiters.set(name, set)
    const finish = (value) => {
      set.delete(release)
      clearTimeout(timer)
      resolve(value)
    }
    const release = (page) => finish(page)
    set.add(release)
    const timer = setTimeout(() => finish(null), timeout)
  })
}
