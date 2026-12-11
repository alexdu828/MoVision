<template>
  <div class="login-container">
    <div class="login-bg" aria-hidden="true">
      <span class="orb orb-a" />
      <span class="orb orb-b" />
      <span class="orb orb-c" />
      <span class="bg-grid" />
    </div>
    <div class="login-card" :class="{ 'is-loading': loading }">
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
  background: var(--c-bg, #f0f4f9);
}

/* ─── 装饰背景层（双主题品牌光晕 + 淡网格） ─── */
.login-bg {
  position: absolute;
  inset: 0;
  overflow: hidden;
  pointer-events: none;
}
.orb {
  position: absolute;
  border-radius: 50%;
  filter: blur(90px);
}
.orb-a {
  width: 560px; height: 560px;
  left: -8%; top: -22%;
  background: radial-gradient(circle, var(--orb-a, #4F6BED) 0%, rgba(79,107,237,0) 68%);
  opacity: 0.16;
}
.orb-b {
  width: 620px; height: 620px;
  right: -12%; bottom: -30%;
  background: radial-gradient(circle, var(--orb-b, #7C3AED) 0%, rgba(124,58,237,0) 68%);
  opacity: 0.15;
}
.orb-c {
  width: 380px; height: 380px;
  left: 42%; top: 4%;
  background: radial-gradient(circle, var(--orb-c, #38BDF8) 0%, rgba(56,189,248,0) 68%);
  opacity: 0.11;
}
[data-theme="dark"] {
  --orb-a: #f6862a;
  --orb-b: #e55a00;
  --orb-c: #fbbf24;
}
[data-theme="dark"] .orb-a { opacity: 0.28; }
[data-theme="dark"] .orb-b { opacity: 0.24; }
[data-theme="dark"] .orb-c { opacity: 0.15; }

.bg-grid {
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(var(--grid-color, rgba(79,107,237,0.07)) 1px, transparent 1px),
    linear-gradient(90deg, var(--grid-color, rgba(79,107,237,0.07)) 1px, transparent 1px);
  background-size: 42px 42px;
  -webkit-mask-image: radial-gradient(ellipse 80% 75% at 50% 45%, #000 42%, transparent 86%);
  mask-image: radial-gradient(ellipse 80% 75% at 50% 45%, #000 42%, transparent 86%);
}
[data-theme="dark"] .bg-grid { --grid-color: rgba(246,134,42,0.08); }

/* ─── 磨砂登录卡片 ─── */
.login-card {
  position: relative;
  z-index: 1;
  width: 400px;
  max-width: calc(100vw - 32px);
  padding: 44px 40px 36px;
  background: rgba(255, 255, 255, 0.86);
  border-radius: 18px;
  box-shadow: 0 16px 44px rgba(15,23,42,0.12), 0 4px 14px rgba(15,23,42,0.06), inset 0 1px 0 rgba(255,255,255,0.6);
  border: 1px solid rgba(226,232,240,0.9);
  backdrop-filter: blur(22px) saturate(150%);
  -webkit-backdrop-filter: blur(22px) saturate(150%);
}
[data-theme="dark"] .login-card {
  background: rgba(20, 20, 20, 0.88);
  border-color: #262626;
  box-shadow: 0 8px 32px rgba(0,0,0,0.6), 0 0 0 1px rgba(246,134,42,0.06), inset 0 1px 0 rgba(255,255,255,0.04);
}

.login-header {
  text-align: center;
  margin-bottom: 30px;
}
.brand-mark {
  width: 52px; height: 52px;
  margin: 0 auto 16px;
  border-radius: 14px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--gradient-brand, linear-gradient(135deg, #4F6BED, #7C3AED));
  box-shadow: var(--shadow-glow-primary, 0 0 20px rgba(79,107,237,0.35)), inset 0 1px 0 rgba(255,255,255,0.28);
}
.login-header h1 {
  font-family: 'Google Sans Flex', 'MiSans', sans-serif;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--c-text, #1a2332);
  margin-bottom: 8px;
}
.subtitle {
  color: var(--c-text-sub);
  font-size: 13px;
}

/* 登录按钮：品牌渐变由全局 .el-button--primary 提供，此处显式兜底排版 */
.login-container :deep(.el-button--primary) {
  height: 40px !important;
  line-height: 40px !important;
  font-size: 14px !important;
  font-weight: 600 !important;
  letter-spacing: 0.2em;
  border-radius: 10px !important;
}

.login-error {
  margin-top: 16px;
}
.login-default-cred {
  margin-top: 16px;
  padding: 12px 14px;
  background: var(--c-warn-soft, #fffbeb);
  border: 1px dashed var(--c-warning, #d97706);
  border-radius: 10px;
}
.dc-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--c-heading);
  margin-bottom: 6px;
}
.dc-row {
  font-size: 13px;
  color: var(--c-text-sub);
  font-family: 'JetBrains Mono', ui-monospace, monospace;
}
.dc-hint {
  margin-top: 6px;
  font-size: 11px;
  color: var(--c-text-muted);
  line-height: 1.5;
}

/* ─── 动效：背景光晕缓慢漂移（transform 合成，低成本） ─── */
.orb { will-change: transform; }
.orb-a { animation: login-orb-a 22s ease-in-out infinite alternate; }
.orb-b { animation: login-orb-b 26s ease-in-out infinite alternate; }
.orb-c { animation: login-orb-c 18s ease-in-out infinite alternate; }
@keyframes login-orb-a {
  from { transform: translate3d(0, 0, 0) scale(1); }
  to   { transform: translate3d(5%, 4%, 0) scale(1.08); }
}
@keyframes login-orb-b {
  from { transform: translate3d(0, 0, 0) scale(1); }
  to   { transform: translate3d(-5%, -5%, 0) scale(1.12); }
}
@keyframes login-orb-c {
  from { transform: translate3d(0, 0, 0); }
  to   { transform: translate3d(-8%, 6%, 0); }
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

/* ─── 动效：品牌光晕呼吸（主题感知） ─── */
:root {
  --breath-glow: rgba(79,107,237,0.35);
  --breath-glow-peak: rgba(79,107,237,0.5);
  --sweep-start: #4F6BED;
  --sweep-mid: #7C3AED;
}
[data-theme="dark"] {
  --breath-glow: rgba(246,134,42,0.35);
  --breath-glow-peak: rgba(246,134,42,0.5);
  --sweep-start: #f6862a;
  --sweep-mid: #e55a00;
}
.brand-mark { animation: login-breath 3.4s ease-in-out infinite; }
@keyframes login-breath {
  0%, 100% { box-shadow: 0 0 20px var(--breath-glow), inset 0 1px 0 rgba(255,255,255,0.28); }
  50%      { box-shadow: 0 0 26px var(--breath-glow-peak), inset 0 1px 0 rgba(255,255,255,0.28); }
}

/* ─── 动效：登录请求中卡片顶部扫光（主题感知） ─── */
.login-card { overflow: hidden; }
.login-card::before {
  content: '';
  position: absolute;
  top: 0; left: 0; right: 0;
  height: 2px;
  background: transparent;
  z-index: 2;
}
.login-card.is-loading::before {
  background: linear-gradient(90deg, transparent 0%, var(--sweep-start) 30%, var(--sweep-mid) 55%, transparent 80%);
  background-size: 220% 100%;
  animation: login-sweep 1.2s linear infinite;
}
@keyframes login-sweep {
  from { background-position: 180% 0; }
  to   { background-position: -80% 0; }
}

/* ─── 无障碍：跟随系统减弱动效 ─── */
@media (prefers-reduced-motion: reduce) {
  .orb, .brand-mark, .login-card::before, .login-card, .login-header,
  .login-form :deep(.el-form-item), .login-error, .login-default-cred {
    animation: none !important;
  }
}
</style>
