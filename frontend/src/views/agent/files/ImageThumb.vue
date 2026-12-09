<script setup>
// 图片缩略图：优先用调用方给的本地预览 URL，否则按 file_id 从后端取。
import { onBeforeUnmount, ref, watch } from 'vue'
import { fetchImageUrl } from '../js/api'

const props = defineProps({
  fileId: { type: String, default: '' },
  src: { type: String, default: '' },
  name: { type: String, default: '' },
  size: { type: Number, default: 0 }
})
const emit = defineEmits(['preview'])

const url = ref('')
const failed = ref(false)
let owned = false

async function load() {
  if (props.src) {
    url.value = props.src
    owned = false
    failed.value = false
    return
  }
  if (!props.fileId) return
  const next = await fetchImageUrl(props.fileId)
  url.value = next || ''
  owned = !!next
  failed.value = !next
}

watch(() => [props.src, props.fileId], load, { immediate: true })

onBeforeUnmount(() => {
  if (owned && url.value) URL.revokeObjectURL(url.value)
})

function open() {
  if (url.value) emit('preview', url.value)
}
</script>

<template>
  <button class="image-thumb" type="button" :title="name" @click="open">
    <img v-if="url" :src="url" :alt="name" />
    <span v-else class="image-thumb-fallback">{{ failed ? '图片加载失败' : '加载中…' }}</span>
  </button>
</template>

<style scoped>
.image-thumb {
  width: 84px;
  height: 84px;
  padding: 0;
  overflow: hidden;
  background: #0f172a;
  border: 1px solid rgba(100, 116, 139, 0.4);
  border-radius: 8px;
  cursor: zoom-in;
}
.image-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.image-thumb-fallback {
  display: flex; align-items: center; justify-content: center;
  width: 100%; height: 100%;
  font-size: 11px; color: #64748b;
}
</style>
