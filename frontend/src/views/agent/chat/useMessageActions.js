// 消息复制：「已复制」的短暂提示状态。key 用来区分是哪条消息在提示，
// 同一时刻只提示一条。逻辑与视图分离，ChatPanel 只绑定。

import { ref } from 'vue'
import { copyText } from '../js/clipboard'

const COPIED_MS = 1500
let timer = null

export function useMessageActions() {
  const copiedKey = ref('')

  async function copy(key, text) {
    const ok = await copyText(text)
    if (!ok) return false
    copiedKey.value = key
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => {
      copiedKey.value = ''
      timer = null
    }, COPIED_MS)
    return true
  }

  return { copiedKey, copy }
}
