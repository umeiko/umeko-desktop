<script setup lang="ts">
import { computed, ref } from 'vue'
import { useData, withBase } from 'vitepress'

const { frontmatter: page, lang } = useData()
const english = computed(() => lang.value === 'en')
const current = ref(0)
const scene = computed(() => page.value.scenes[current.value])
const image = computed(() => withBase('/images/' + scene.value[1] + (english.value ? '-en.png' : '-zh.png')))
function link(target: string) {
  const [path, anchor] = target.split('#')
  return withBase((english.value ? '/en/' : '/') + path + '.html' + (anchor ? '#' + anchor : ''))
}
</script>

<template>
  <main class="handbook">
    <section class="intro">
      <div>
        <div class="name">Umeko Desktop</div>
        <h1>{{ page.heading }}</h1>
        <p>{{ page.intro }}</p>
        <div class="actions">
          <a :href="link('start/quick-start')">{{ page.start }} <span aria-hidden="true">→</span></a>
          <a :href="link('start/install')">{{ page.install }}</a>
        </div>
      </div>
      <div class="demo">
        <div class="choices" role="group" :aria-label="page.switcher">
          <button v-for="([name], index) in page.scenes" :key="name"
                  :aria-pressed="current === index" @click="current = index">{{ name }}</button>
        </div>
        <a :href="image" class="screen"><img width="1440" height="960" :src="image" :alt="scene[2]" /></a>
        <a class="caption" :href="link('guide/' + scene[3])" aria-live="polite">{{ scene[2] }} <span aria-hidden="true">→</span></a>
      </div>
    </section>
    <h2>{{ page.explore }}</h2>
    <div class="topics">
      <section v-for="([title, summary, links], i) in page.topics" :key="title">
        <h3><span aria-hidden="true">0{{ i + 1 }}</span>{{ title }}</h3>
        <p>{{ summary }}</p>
        <div class="links">
          <a v-for="[label, target] in links" :key="target" :href="link(target)">{{ label }}</a>
        </div>
      </section>
    </div>
    <aside>{{ page.note }}</aside>
  </main>
</template>

<style scoped>
.handbook { width: min(1152px, 100% - 96px); margin: 0 auto; padding-top: 48px; }
.intro { display: grid; grid-template-columns: 4fr 5fr; gap: 6%; align-items: center; padding: 0 0 52px; }
.name { color: var(--vp-c-brand-1); font-size: 20px; font-weight: 650; line-height: 1.5; }
h1 { margin: 12px 0 20px; font-size: clamp(32px, 4vw, 52px); font-weight: 750; line-height: 1.2; letter-spacing: -.035em; text-wrap: balance; }
p, aside { color: var(--vp-c-text-2); line-height: 1.75; }
.intro p { max-width: 26em; font-size: 17px; }
.actions, .choices, .links { display: flex; flex-wrap: wrap; gap: 10px; }
.actions { margin-top: 26px; }
.actions a { padding: 10px 20px; background: var(--vp-c-bg-soft); border-radius: 12px; font-size: 15px; font-weight: 600; }
.actions a:first-child { color: white; background: var(--vp-c-brand-3); }
.actions a:hover { box-shadow: 0 0 0 2px var(--vp-c-brand-1); }
.choices { gap: 2px; justify-content: center; margin-bottom: 14px; }
.choices button { font-size: 14px; font-weight: 550; padding: 5px 14px; color: var(--vp-c-text-2); border-radius: 8px; }
.choices button[aria-pressed="true"], .choices button:hover { background: var(--vp-c-brand-soft); color: var(--vp-c-brand-1); }
.screen { display: block; border-radius: 14px; overflow: hidden; border: 1px solid var(--vp-c-divider); box-shadow: 0 12px 38px -10px rgb(35 68 133 / 20%); }
.screen img { display: block; width: 100%; height: auto; cursor: zoom-in; }
.caption { display: block; margin: 14px auto 0; width: fit-content; }
.caption, .links a { color: var(--vp-c-brand-1); font-size: 14px; font-weight: 550; }
.caption:hover, .links a:hover { text-decoration: underline; text-underline-offset: 4px; }
h2 { margin-bottom: 20px; font-size: 26px; font-weight: 680; line-height: 1.35; }
.topics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
.topics section { display: flex; flex-direction: column; padding: 24px; border: 1px solid var(--vp-c-divider); border-radius: 16px; background: var(--vp-c-bg-alt); }
h3 { font-weight: 650; font-size: 18px; }
h3 span { color: var(--vp-c-brand-1); font-size: 13px; margin-right: 12px; font-family: var(--vp-font-family-mono); }
.topics p { font-size: 15px; margin: 10px 0 16px; }
.links { margin-top: auto; gap: 4px 16px; }
aside { margin-top: 28px; font-size: 14px; }
@media (max-width: 960px) {
  .handbook { width: min(680px, 100% - 48px); }
  .intro { grid-template-columns: 1fr; gap: 32px; }
  .intro p { max-width: none; }
  .topics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 600px) {
  .handbook { padding-top: 28px; width: calc(100% - 36px); }
  .intro { padding-bottom: 32px; }
  .intro p { font-size: 16px; }
  .topics { grid-template-columns: 1fr; gap: 12px; }
  .choices button { padding: 6px clamp(4px, 1.6vw, 9px); font-size: 13px; }
  .actions a { padding: 9px 14px; }
}
</style>
