<template>
  <div class="login-container">
    <div class="login-card">
      <div class="login-header">
        <h1>Zabbix 智能巡检系统</h1>
        <p class="subtitle">使用巡检系统账号登录</p>
      </div>
      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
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
  height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--c-bg, #f0f4f9);
}

.login-card {
  width: 400px;
  padding: 40px;
  background: var(--c-card);
  border-radius: 14px;
  box-shadow: 0 4px 24px rgba(0,0,0,0.06);
  border: 1px solid var(--c-border, #e4eaf3);
}

.login-header {
  text-align: center;
  margin-bottom: 32px;
}

.login-header h1 {
  font-size: 22px;
  font-weight: 700;
  color: var(--c-text, #1a2332);
  margin-bottom: 8px;
}

.subtitle {
  color: var(--c-text-muted, #96aabf);
  font-size: 13px;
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
</style>
