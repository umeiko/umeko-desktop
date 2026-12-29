<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { useData, useRoute } from 'vitepress'

const { lang } = useData()
const route = useRoute()
const dialog = ref<HTMLDialogElement>()
const src = ref('')
const description = ref('')

function open(event: MouseEvent) {
  if (event.button || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey || event.defaultPrevented) return
  const link = (event.target as Element)?.closest('.vp-doc a, .handbook a')
  const image = link?.querySelector('img')
  if (!dialog.value?.showModal || !(link instanceof HTMLAnchorElement) || !image || link.href !== image.src) return
  event.preventDefault()
  src.value = image.src
  description.value = image.alt
  dialog.value.showModal()
}

onMounted(() => document.addEventListener('click', open, true))
onUnmounted(() => document.removeEventListener('click', open, true))
watch(() => route.path, () => dialog.value?.close())
</script>

<template>
  <dialog ref="dialog" :aria-label="description" @click="dialog?.close()" @close="src = ''">
    <img v-if="src" :src="src" :alt="description">
    <button autofocus :aria-label="lang === 'en' ? 'Close' : '关闭'">×</button>
  </dialog>
</template>

<style scoped>
dialog { margin: auto; padding: 0; border: 0; background: transparent; max-width: 96vw; max-height: 96dvh; cursor: zoom-out; }
dialog::backdrop { background: rgb(8 15 30 / 76%); }
img { display: block; max-width: 96vw; max-height: 96dvh; border-radius: 10px; object-fit: contain; }
button { position: absolute; top: 8px; right: 8px; width: 36px; height: 36px; background: #1e2d46; border-radius: 50%; color: white; font-size: 22px; }
</style>
