// 图片附件：选择 / 粘贴 / 拖拽 → 校验 → 上传，发送时只带 file_id。

import { computed, onBeforeUnmount, ref } from 'vue'
import { uploadImage } from '../js/api'

export const MAX_IMAGES = 4
export const MAX_IMAGE_MB = 10
export const ALLOWED_TYPES = ['image/jpeg', 'image/png', 'image/webp']

let seed = 0

export function useImageAttach(onError) {
  // 每一项：{ key, name, size, file_id, url, width, height, uploading, error }
  const items = ref([])
  const uploading = computed(() => items.value.some((item) => item.uploading))
  const hasFailed = computed(() => items.value.some((item) => item.error))

  function pushError(message) {
    onError?.(message)
  }

  // 必须通过数组里的响应式代理改属性，直接改 push 进去的原始对象不会触发更新
  function patch(key, changes) {
    const target = items.value.find((entry) => entry.key === key)
    if (target) Object.assign(target, changes)
  }

  async function uploadOne(key, file) {
    try {
      const res = await uploadImage(file)
      if (res.code === 0) {
        patch(key, {
          file_id: res.data.file_id,
          width: res.data.width,
          height: res.data.height,
          name: res.data.name || file.name,
          uploading: false
        })
      } else {
        patch(key, { error: res.message || '上传失败', uploading: false })
      }
    } catch (e) {
      patch(key, { error: '上传失败，请稍后重试', uploading: false })
    }
  }

  function addFiles(files) {
    const list = Array.from(files || [])
    for (const file of list) {
      if (items.value.length >= MAX_IMAGES) {
        pushError(`单轮最多 ${MAX_IMAGES} 张图片`)
        break
      }
      if (!ALLOWED_TYPES.includes(file.type)) {
        pushError('只支持 JPG / PNG / WebP 图片')
        continue
      }
      if (file.size > MAX_IMAGE_MB * 1024 * 1024) {
        pushError(`图片不能超过 ${MAX_IMAGE_MB} MB`)
        continue
      }

      const item = {
        key: `img-${++seed}`,
        name: file.name,
        size: file.size,
        file_id: '',
        url: URL.createObjectURL(file),
        width: 0,
        height: 0,
        uploading: true,
        error: ''
      }
      items.value.push(item)
      uploadOne(item.key, file)
    }
  }

  function remove(item) {
    if (item.url) URL.revokeObjectURL(item.url)
    items.value = items.value.filter((entry) => entry.key !== item.key)
  }

  function clear() {
    for (const item of items.value) {
      if (item.url) URL.revokeObjectURL(item.url)
    }
    items.value = []
  }

  function readyIds() {
    return items.value.filter((item) => item.file_id).map((item) => item.file_id)
  }

  // 交给队列接管：取出附件但从不清空预览 URL——排队的气泡还要显示缩略图，
  // 由队列项在执行完或移除时负责释放
  function take() {
    const taken = items.value
    items.value = []
    return taken
  }

  onBeforeUnmount(clear)

  return { items, uploading, hasFailed, addFiles, remove, clear, readyIds, take }
}
