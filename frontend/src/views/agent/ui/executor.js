// 通用执行器：把后端推来的 ui_action 变成真实界面变化。
//
// 两类动作共用这一条通道：
//   navigate     去目的地清单里的位置（跳路由 → 等页面登记 → 调打开器 → 滚到目标 → 聚焦）
//   page_action  调用页面登记的页内操作（选楼栋、拖时间轴）
// 同一轮的多个动作串行执行；失败返回原因，由导航卡片显示，并在下一轮回传给模型。

import { destinationById } from './destinations'
import { getPage, waitForPage } from './registry'
import { findTarget, focusFirstInput, scrollToTarget, waitForTarget } from './highlight'

let router = null
// 浮窗避让：由助手外壳注册，参数是跳转后用户要看的目标元素
let avoider = null

const queue = []

export function configure({ router: appRouter, onAvoid } = {}) {
  if (appRouter) router = appRouter
  if (onAvoid) avoider = onAvoid
}

function currentRouteName() {
  return router?.currentRoute?.value?.name || ''
}

// 串行执行：同一轮里多个动作按到达顺序来，避免同时跳两个页面
export function runAction(action) {
  const task = queue.length ? queue[queue.length - 1].then(() => execute(action)) : execute(action)
  const tracked = task.catch((e) => ({
    ok: false,
    message: '界面动作执行失败'
  }))
  queue.push(tracked)
  // 队列只用来排序，不留历史
  if (queue.length > 50) queue.splice(0, queue.length - 50)
  return tracked
}

function execute(action) {
  if (!action || !action.type) return { ok: false, message: '动作格式不对' }
  if (action.type === 'navigate') return navigate(action)
  if (action.type === 'page_action') return runPageAction(action)
  return { ok: false, message: `不认识的动作类型：${action.type}` }
}

async function navigate(action) {
  const dest = destinationById(action.target)
  if (!dest) return { ok: false, message: '当前版本还不认识这个位置' }

  // 页面登记着自己不能离开（如密码框里有未保存输入）时不跳转
  const here = getPage(currentRouteName())
  if (here && dest.route && currentRouteName() !== dest.route.replace('/', '') && here.isBusy()) {
    return { ok: false, message: '当前页面有未保存的内容，先处理完再过去' }
  }

  if (dest.route) {
    const routeName = dest.route.replace('/', '')
    if (currentRouteName() !== routeName) {
      if (!router) return { ok: false, message: '页面暂时不能跳转' }
      try {
        await router.push(dest.route)
      } catch (e) {
        return { ok: false, message: '页面跳转失败' }
      }
    }
  }

  // 打开器归属的页面：目的地自带 page 时用它（助手自身），否则就是当前路由
  const pageName = dest.page || currentRouteName()
  const page = dest.open ? await waitForPage(pageName, 5000) : getPage(pageName)
  // 目标元素已经在页面上就不重复打开：openEditor 这类会重置表单，可能把用户刚输的内容清掉
  const alreadyVisible = dest.focus ? !!findTarget(dest.focus) : false
  if (dest.open && !alreadyVisible) {
    const opener = page?.openers?.[dest.open]
    if (typeof opener !== 'function') {
      return { ok: false, message: '目标页面没有准备好这个位置' }
    }
    try {
      await opener()
    } catch (e) {
      return { ok: false, message: '打开目标位置失败' }
    }
  }

  if (dest.focus) {
    const el = await waitForTarget(dest.focus, 3000)
    if (!el) return { ok: false, message: '页面元素没有出现' }
    scrollToTarget(el)
    if (dest.focusInput) focusFirstInput(el)
    avoider?.(el)
  }
  return { ok: true, message: '' }
}

async function runPageAction(action) {
  const page = getPage(currentRouteName())
  const handler = page?.actions?.[action.action]
  if (typeof handler !== 'function') {
    return { ok: false, message: '当前页面不支持这个操作' }
  }
  try {
    const result = await handler(action.args || {})
    if (result === false) return { ok: false, message: '操作没有生效' }
  } catch (e) {
    return { ok: false, message: '操作失败' }
  }
  return { ok: true, message: '' }
}
