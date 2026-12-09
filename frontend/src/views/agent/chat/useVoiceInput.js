// 语音输入：录音、上传转写、把文字交给调用方。
// 不直接操作 DOM；按钮和状态由 ChatPanel 展示。

import { onBeforeUnmount, onMounted, ref } from 'vue'
import { transcribeVoice } from '../js/api'

const MAX_SECONDS = 60

function pickMime() {
  if (typeof MediaRecorder === 'undefined') return ''
  const candidates = [
    'audio/webm;codecs=opus',
    'audio/webm',
    'audio/mp4',
    'audio/ogg;codecs=opus'
  ]
  return candidates.find((type) => MediaRecorder.isTypeSupported?.(type)) || ''
}

export function useVoiceInput(onText) {
  const supported = ref(
    typeof navigator !== 'undefined' &&
      !!navigator.mediaDevices?.getUserMedia &&
      typeof MediaRecorder !== 'undefined'
  )
  const recording = ref(false)
  const transcribing = ref(false)
  const seconds = ref(0)
  const error = ref('')

  let stream = null
  let recorder = null
  let chunks = []
  let timer = null
  let cancelled = false
  let stopping = false

  function cleanup() {
    if (timer) {
      clearInterval(timer)
      timer = null
    }
    if (stream) {
      stream.getTracks().forEach((track) => track.stop())
      stream = null
    }
    recorder = null
    chunks = []
  }

  async function start() {
    if (!supported.value || recording.value || transcribing.value) return
    error.value = ''
    cancelled = false
    stopping = false

    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (e) {
      error.value = '没有拿到麦克风权限，请在浏览器设置里允许后重试'
      return
    }

    const mimeType = pickMime()
    try {
      recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream)
    } catch (e) {
      cleanup()
      error.value = '当前浏览器不支持录音'
      return
    }

    chunks = []
    recorder.ondataavailable = (event) => {
      if (event.data && event.data.size) chunks.push(event.data)
    }
    recorder.onstop = () => handleStop()
    recorder.start(250)
    recording.value = true
    seconds.value = 0
    timer = setInterval(() => {
      seconds.value += 1
      if (seconds.value >= MAX_SECONDS) stop()
    }, 1000)
  }

  function stop() {
    if (!recording.value || stopping) return
    stopping = true
    recording.value = false
    if (timer) {
      clearInterval(timer)
      timer = null
    }
    try {
      recorder?.stop()
    } catch (e) {
      cleanup()
    }
  }

  function cancel() {
    if (!recording.value) return
    cancelled = true
    stop()
  }

  async function handleStop() {
    const mime = recorder?.mimeType || 'audio/webm'
    const blob = new Blob(chunks, { type: mime })
    cleanup()

    if (cancelled) return
    if (!blob.size) {
      error.value = '没有录到声音，请再试一次'
      return
    }

    transcribing.value = true
    try {
      const filename = mime.includes('mp4') ? 'voice.mp4' : 'voice.webm'
      const res = await transcribeVoice(blob, filename)
      if (res.code === 0) {
        const text = (res.data?.text || '').trim()
        if (text) onText(text)
        else error.value = '没有识别到内容，请再说一次'
      } else {
        error.value = res.message || '转写失败，请稍后重试'
      }
    } catch (e) {
      error.value = '转写失败，请检查网络后重试'
    } finally {
      transcribing.value = false
    }
  }

  // 录音中按 Esc 取消，不上传
  function onKeydown(event) {
    if (event.key === 'Escape' && recording.value) cancel()
  }

  onMounted(() => window.addEventListener('keydown', onKeydown))
  onBeforeUnmount(() => {
    window.removeEventListener('keydown', onKeydown)
    cancelled = true
    if (recording.value) stop()
    cleanup()
  })

  return { supported, recording, transcribing, seconds, error, start, stop, cancel }
}
