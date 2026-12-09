// 复制文本到剪贴板：优先 Clipboard API，局域网 http 等不可用场景退回 textarea。
// 返回是否成功，由调用方决定提示方式，这里不弹错。

export async function copyText(text) {
  const value = String(text || '')
  if (!value) return false

  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value)
      return true
    } catch (e) {
      // 非安全上下文或权限被拒，走降级通道
    }
  }

  try {
    const area = document.createElement('textarea')
    area.value = value
    // 放在视口外，避免页面跳动；不设 readonly 的 iOS 兼容问题用 setAttribute 规避
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.top = '-9999px'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    area.setSelectionRange(0, value.length)
    const ok = document.execCommand('copy')
    area.remove()
    return ok
  } catch (e) {
    return false
  }
}
