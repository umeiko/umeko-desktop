import DefaultTheme from 'vitepress/theme'
import { h } from 'vue'
import type { Theme } from 'vitepress'
import GuideHome from './GuideHome.vue'
import ScreenshotViewer from './ScreenshotViewer.vue'
import PetPreview from './PetPreview.vue'
import './style.css'

export default {
  extends: DefaultTheme,
  enhanceApp({ app }) {
    app.component('GuideHome', GuideHome)
    app.component('PetPreview', PetPreview)
  },
  Layout: () => h(DefaultTheme.Layout, null, {
    'layout-bottom': () => h(ScreenshotViewer)
  })
} satisfies Theme
