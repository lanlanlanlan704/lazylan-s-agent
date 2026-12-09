// 文档模块的状态与逻辑：上传、列表、选中当前文档、按指令修改、一句话生成新文档、下载。
// 不操作 DOM；工具调用与流式文字的状态交给 ChatPanel 渲染。

import { ref } from 'vue'
import {
  deleteFile as apiDeleteFile,
  downloadFile,
  editStream,
  fetchFiles,
  generateStream,
  uploadFile
} from '../js/api'

// 「我的文件」只保留最近 20 个：更早的记录与磁盘文件由后端在列文件时清掉。
export const FILE_LIST_LIMIT = 20

export function useFiles({ onRecord, getSessionId, onSession } = {}) {
  const files = ref([])
  const currentFile = ref(null)
  const uploading = ref(false)
  const error = ref('')
  // 正在进行的修改：{ question, text, tools: [{id, name, ok, summary}] }
  const editing = ref(null)
  // 正在进行的生成：结构同 editing
  const generating = ref(null)

  async function refresh() {
    const res = await fetchFiles(FILE_LIST_LIMIT)
    if (res.code === 0) files.value = res.data.items
    else error.value = res.message || '加载文件失败'
  }

  async function upload(file) {
    if (!file || uploading.value) return
    uploading.value = true
    error.value = ''

    try {
      const res = await uploadFile(file, getSessionId?.())
      if (res.code !== 0) {
        error.value = res.message || '上传失败'
        return
      }
      // 前插后仍只留最近 FILE_LIST_LIMIT 个，和打开面板时的清理口径一致
      files.value = [res.data, ...files.value].slice(0, FILE_LIST_LIMIT)
      currentFile.value = res.data
      // 上传时后端可能新建了会话，同步成当前会话
      if (res.data?.session_id) onSession?.(res.data.session_id)
    } catch (e) {
      error.value = '上传失败，请稍后重试'
    } finally {
      uploading.value = false
    }
  }

  function select(file) {
    if (editing.value) return
    currentFile.value = currentFile.value?.file_id === file.file_id ? null : file
  }

  function clearSelection() {
    currentFile.value = null
  }

  async function remove(file) {
    if (editing.value) return
    const res = await apiDeleteFile(file.file_id)
    if (res.code !== 0) {
      error.value = res.message || '删除失败'
      return
    }
    files.value = files.value.filter((item) => item.file_id !== file.file_id)
    if (currentFile.value?.file_id === file.file_id) currentFile.value = null
  }

  async function download(file) {
    const ok = await downloadFile(file.file_id, file.original_name)
    if (!ok) error.value = '下载失败'
  }

  // 发起修改：工具过程与文字实时更新，结束时把这一轮并入对话记录
  async function edit(question) {
    const target = currentFile.value
    if (!target || editing.value) return

    error.value = ''
    editing.value = { question, text: '', tools: [] }

    let answer = ''
    const tools = []
    let newFile = null

    try {
      await editStream(target.file_id, question, getSessionId?.(), {
        onToken: (piece) => {
          answer += piece
          if (editing.value) editing.value.text = answer
        },
        onToolCall: (data) => {
          tools.push({ id: data.id, name: data.name, ok: null, summary: '正在执行…' })
          if (editing.value) editing.value.tools = [...tools]
        },
        onToolResult: (data) => {
          const item = tools.find((entry) => entry.id === data.id)
          if (item) {
            item.ok = data.ok
            item.summary = data.summary || (data.ok ? '完成' : '失败')
          }
          if (editing.value) editing.value.tools = [...tools]
        },
        onDone: (data) => {
          newFile = data.file
          if (!answer && data.summary) answer = data.summary
          // 后端在没有会话时会补建一个，这里同步成当前会话，后续操作也能挂上去
          if (data.file?.session_id) onSession?.(data.file.session_id)
        },
        onError: (message) => {
          error.value = message
        }
      })
    } catch (e) {
      error.value = '修改失败，请稍后重试'
    } finally {
      editing.value = null
      onRecord?.({
        id: null,
        user_message: question,
        output: answer || error.value || '已完成',
        tools: [...tools]
      })

      if (newFile) {
        await refresh()
        currentFile.value = files.value.find((f) => f.file_id === newFile.file_id) || newFile
      }
    }
  }

  // 新建文档：用户没选文件，用一句话让后端产出一份新文件（可能为 null）
  async function generate(question, outputType = "", useTemplate = true) {
    if (generating.value) return

    error.value = ''
    generating.value = { question, text: '', tools: [] }

    let answer = ''
    const tools = []
    let newFile = null

    try {
      await generateStream(question, getSessionId?.(), outputType, useTemplate, {
        onToken: (piece) => {
          answer += piece
          if (generating.value) generating.value.text = answer
        },
        onToolCall: (data) => {
          tools.push({ id: data.id, name: data.name, ok: null, summary: '正在执行…' })
          if (generating.value) generating.value.tools = [...tools]
        },
        onToolResult: (data) => {
          const item = tools.find((entry) => entry.id === data.id)
          if (item) {
            item.ok = data.ok
            item.summary = data.summary || (data.ok ? '完成' : '失败')
          }
          if (generating.value) generating.value.tools = [...tools]
        },
        onDone: (data) => {
          newFile = data.file
          if (!answer && data.summary) answer = data.summary
          // 后端在没有会话时会补建一个，这里同步成当前会话，后续操作也能挂上去
          if (data.file?.session_id) onSession?.(data.file.session_id)
        },
        onError: (message) => {
          error.value = message
        }
      })
    } catch (e) {
      error.value = '生成失败，请稍后重试'
    } finally {
      generating.value = null
      onRecord?.({
        id: null,
        user_message: question,
        output: answer || error.value || '已完成',
        tools: [...tools]
      })

      // 生成成功才前插并选中；file 为 null 时只留下这一轮对话
      if (newFile) {
        await refresh()
        currentFile.value = files.value.find((f) => f.file_id === newFile.file_id) || newFile
      }
    }
  }

  return {
    files,
    currentFile,
    uploading,
    editing,
    generating,
    error,
    refresh,
    upload,
    select,
    clearSelection,
    remove,
    download,
    edit,
    generate
  }
}
