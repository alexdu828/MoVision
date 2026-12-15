<template>
  <div class="login-container">
    <div class="login-card">
      <div class="login-header">
        <div class="brand-mark">
          <svg width="20" height="20" viewBox="0 0 18 18" fill="none">
            <path d="M9 1.5L16 5.5V12.5L9 16.5L2 12.5V5.5L9 1.5Z" stroke="white" stroke-width="1.5"/>
            <circle cx="9" cy="9" r="2.2" fill="white"/>
          </svg>
        </div>
        <h1>Zabbix 智能巡检系统</h1>
        <p class="subtitle">使用巡检系统账号登录</p>
      </div>
      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        class="login-form"
        @keyup.enter="handleLogin"
        size="large"
      >
        <el-form-item prop="username">
          <el-input
            v-model="form.username"
            placeholder="账号"
            :prefix-icon="User"
          />
        </el-form-item>
        <el-form-item prop="password">
          <el-input
            v-model="form.password"
            type="password"
            placeholder="密码"
            :prefix-icon="Lock"
            show-password
          />
        </el-form-item>
        <el-form-item>
          <el-button
            type="primary"
            :loading="loading"
            style="width: 100%"
            @click="handleLogin"
          >
            {{ loading ? '登录中...' : '登 录' }}
          </el-button>
        </el-form-item>
      </el-form>
      <div v-if="error" class="login-error">
        <el-alert :title="error" type="error" :closable="false" show-icon />
      </div>
      <!-- 初始账号密码提示：仅种子管理员未改密时展示，改密后接口不再返回、提示自动消失 -->
      <div v-if="defaultCred" class="login-default-cred">
        <div class="dc-title">🔑 初始登录账号（首次登录必须修改密码）</div>
        <div class="dc-row">账号：<b>{{ defaultCred.username }}</b>　密码：<b>{{ defaultCred.password }}</b></div>
        <div class="dc-hint">为保障安全，使用初始密码登录后将强制修改密码；修改成功后本提示自动消失。</div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { User, Lock } from '@element-plus/icons-vue'
import type { FormInstance, FormRules } from 'element-plus'
import { useAuthStore } from '@/store/auth'
import http from '@/api/http'

const router = useRouter()
const authStore = useAuthStore()

// 初始账密提示（公开接口；仅种子密码仍有效时返回，改密后消失）
const defaultCred = ref<{ username: string; password: string } | null>(null)
onMounted(async () => {
  try {
    const res: any = await http.get('/auth/default-credentials')
    if (res?.available) defaultCred.value = { username: res.username, password: res.password }
  } catch { /* 提示属增强，获取失败不影响登录 */ }
})

const formRef = ref<FormInstance>()
const loading = ref(false)
const error = ref('')

const form = reactive({
  username: '',
  password: '',
})

const rules: FormRules = {
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
}

async function handleLogin() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return

  loading.value = true
  error.value = ''

  try {
    await authStore.login(form)
      // 强制首登改密优先于配置向导：向导页需调认证接口，未改密前会被后端 403 拦截
      if (authStore.mustChangePassword) {
        router.push('/change-password')
      } else if (authStore.needsSetup) {
        router.push('/setup-wizard')
      } else {
        router.push('/dashboard')
      }
  } catch (err: any) {
    error.value = err.response?.data?.detail || '登录失败，请检查账号密码'
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-container {
  position: relative;
  height: 100dvh;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: var(--c-bg);
}

/* ─── 登录卡片（Carbon：平面卡片 · 1px 边框 · 全直角 · 无阴影无玻璃拟态） ─── */
.login-card {
  position: relative;
  z-index: 1;
  width: 400px;
  max-width: calc(100vw - 32px);
  padding: 44px 40px 36px;
  background: var(--c-card);
  border: 1px solid var(--c-border);
  border-radius: 0;
}

.login-header {
  text-align: center;
  margin-bottom: 30px;
}
.brand-mark {
  width: 48px; height: 48px;
  margin: 0 auto 16px;
  border-radius: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #0F62FE;  /* Carbon 品牌色，双主题一致 */
}
.login-header h1 {
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 22px;
  font-weight: 600;
  letter-spacing: 0;
  color: var(--c-text);
  margin-bottom: 8px;
}
.subtitle {
  color: var(--c-text-sub);
  font-size: 14px;
}

/* 登录按钮：全局 .el-button--primary 已 Carbon 化（实心 Blue 60 直角），此处显式兜底排版 */
.login-container :deep(.el-button--primary) {
  height: 40px !important;
  line-height: 40px !important;
  font-size: 14px !important;
  font-weight: 400 !important;
  letter-spacing: 0.16px;
  border-radius: 0 !important;
}

.login-error {
  margin-top: 16px;
}
.login-default-cred {
  margin-top: 16px;
  padding: 12px 14px;
  background: var(--c-warn-soft);
  border: 1px dashed var(--c-warning);
  border-radius: 0;
}
.dc-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--c-heading);
  margin-bottom: 6px;
}
.dc-row {
  font-size: 13px;
  color: var(--c-text-sub);
  font-family: 'IBM Plex Mono', ui-monospace, monospace;
}
.dc-hint {
  margin-top: 6px;
  font-size: 11px;
  color: var(--c-text-muted);
  line-height: 1.5;
}

/* ─── 动效：卡片入场 / 表单级联 / 提示淡入 ─── */
.login-card { animation: login-rise 0.5s cubic-bezier(0.22, 0.61, 0.36, 1) 0.06s both; }
.login-header { animation: login-rise 0.5s cubic-bezier(0.22, 0.61, 0.36, 1) 0.12s both; }
.login-form :deep(.el-form-item) { animation: login-rise 0.45s cubic-bezier(0.22, 0.61, 0.36, 1) both; }
.login-form :deep(.el-form-item:nth-child(1)) { animation-delay: 0.16s; }
.login-form :deep(.el-form-item:nth-child(2)) { animation-delay: 0.22s; }
.login-form :deep(.el-form-item:nth-child(3)) { animation-delay: 0.28s; }
.login-error,
.login-default-cred { animation: login-rise 0.35s ease-out 0.34s both; }
.login-error { animation-delay: 0s; }
@keyframes login-rise {
  from { opacity: 0; transform: translateY(12px); }
  to   { opacity: 1; transform: translateY(0); }
}

/* ─── 无障碍：跟随系统减弱动效 ─── */
@media (prefers-reduced-motion: reduce) {
  .login-card, .login-header,
  .login-form :deep(.el-form-item), .login-error, .login-default-cred {
    animation: none !important;
  }
}
</style>
