import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'

import App from './App.vue'
import router from './router'
import { useAuthStore } from '@/store/auth'
import http from '@/api/http'
import { setScoreThresholds } from '@/composables/useScoreColor'
import { initBranding } from '@/composables/useBranding'
// 主题在模块加载时即应用（useTheme 模块级 apply）；此处仅保证首屏（含登录页）先于渲染生效
import '@/composables/useTheme'
import './assets/main.css'

const app = createApp(App)

// 注册所有 Element Plus 图标
for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
  app.component(key, component)
}

app.use(createPinia())
app.use(router)
app.use(ElementPlus, { locale: zhCn })

useAuthStore().restoreSession()

// 品牌 Logo / favicon 未登录也可读取，首屏即加载
initBranding()

// A3：评分阈值由后端配置（默认 85/60），登录态下异步同步到前端着色
if (localStorage.getItem('patrol_token')) {
  http.get('/settings/score-thresholds')
    .then((r: unknown) => {
      if (r && typeof r === 'object') {
        const d = r as { ok?: unknown; warn?: unknown }
        setScoreThresholds(Number(d.ok), Number(d.warn))
      }
    })
    .catch(() => {})
}

app.mount('#app')
