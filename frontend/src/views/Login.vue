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
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive } from 'vue'
import { useRouter } from 'vue-router'
import { User, Lock } from '@element-plus/icons-vue'
import type { FormInstance, FormRules } from 'element-plus'
import { useAuthStore } from '@/store/auth'

const router = useRouter()
const authStore = useAuthStore()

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
      if (authStore.needsSetup) {
        router.push('/setup-wizard')
      } else if (authStore.mustChangePassword) {
        router.push('/change-password')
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
</style>
