import { createApp } from 'vue'
import { createPinia } from 'pinia'
import 'element-plus/theme-chalk/dark/css-vars.css'
import 'element-plus/es/components/message/style/css'
import 'element-plus/es/components/message-box/style/css'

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

app.use(createPinia())
app.use(router)

useAuthStore().restoreSession()

// 品牌 Logo / favicon 未登录也可读取，首屏即加载
initBranding()

// A3：评分阈值与标签由后端配置（默认 80/60），登录态下异步同步到前端着色
if (localStorage.getItem('patrol_token')) {
  http.get('/settings/score-thresholds')
    .then((r: unknown) => {
      if (r && typeof r === 'object') {
        const d = r as { ok?: unknown; warn?: unknown; labels?: unknown }
        const labels = d.labels && typeof d.labels === 'object'
          ? d.labels as { ok?: string; warn?: string; err?: string }
          : undefined
        setScoreThresholds(Number(d.ok), Number(d.warn), labels)
      }
    })
    .catch(() => {})
}

app.mount('#app')
