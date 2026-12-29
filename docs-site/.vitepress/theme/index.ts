import DefaultTheme from 'vitepress/theme'
import { h } from 'vue'
import type { Theme } from 'vitepress'
import GuideHome from './GuideHome.vue'
import ScreenshotViewer from './ScreenshotViewer.vue'
import './style.css'

export default {
  extends: DefaultTheme,
  enhanceApp({ app }) {
    app.component('GuideHome', GuideHome)
  },
  Layout: () => h(DefaultTheme.Layout, null, {
    'layout-bottom': () => h(ScreenshotViewer)
  })
} satisfies Theme
