<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useData, withBase } from 'vitepress'

const { lang } = useData()
const en = computed(() => lang.value === 'en')
const playing = ref(false)
onMounted(() => {
  playing.value = !window.matchMedia('(prefers-reduced-motion: reduce)').matches
})
</script>

<template>
  <figure class="pet-preview">
    <img :src="withBase(playing ? '/examples/yanami-live.webp' : '/examples/yanami-still.png')"
      width="320" height="320" :alt="en ? 'Anna Yanami, the built-in desktop pet' : 'Umeko 内置桌宠八奈见杏菜'">
    <figcaption>
      <strong>{{ en ? 'Anna Yanami' : '八奈见杏菜' }}</strong>
      <span>{{ en ? 'Idle and tap reactions recorded in Umeko' : 'Umeko 实录 · 待机与点按反应' }}</span>
      <button type="button" @click="playing = !playing">
        <svg viewBox="0 0 16 16" width="14" height="14" fill="currentColor" aria-hidden="true">
          <path v-if="playing" d="M2 2h12v12H2zm1 1v8l3-3 2 2 2-2 3 3V3z" fill-rule="evenodd" />
          <path v-else d="M4 2v12l10-6z" />
        </svg>
        {{ en ? (playing ? 'Show still' : 'Play animation') : (playing ? '查看静图' : '播放动图') }}
      </button>
    </figcaption>
  </figure>
</template>

<style scoped>
.pet-preview {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px 32px;
  flex-wrap: wrap;
  margin: 24px 0;
  padding: 16px;
  border-radius: 16px;
  background: radial-gradient(ellipse at 32% 60%, var(--vp-c-brand-soft), transparent 72%), var(--vp-c-bg-alt);
}
.pet-preview img { width: 204px; height: auto; border: 0; }
figcaption { display: grid; justify-items: start; gap: 6px; font-size: 14px; color: var(--vp-c-text-2); }
strong { color: var(--vp-c-text-1); font-size: 20px; }
button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: var(--vp-c-bg);
  color: var(--vp-c-brand-1);
  padding: 5px 14px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 20px;
  margin-top: 8px;
  font-weight: 500;
}
button:hover, button:focus-visible { border-color: currentColor; }
@media (max-width: 620px) {
  figcaption { justify-items: center; text-align: center; }
  .pet-preview { flex-direction: column; }
}
</style>
