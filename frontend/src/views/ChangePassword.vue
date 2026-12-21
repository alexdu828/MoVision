<template>
  <div class="cp-container">
    <div class="cp-card">
      <div class="cp-header">
        <h1>修改密码</h1>
        <p class="subtitle">首次登录或密码被重置，请先设置新密码</p>
      </div>
      <el-form ref="formRef" :model="form" :rules="rules" size="large" label-position="top">
        <el-form-item label="旧密码（或临时密码）" prop="old_password">
          <el-input v-model="form.old_password" type="password" show-password autocomplete="off" />
        </el-form-item>
        <el-form-item label="新密码" prop="new_password">
          <el-input v-model="form.new_password" type="password" show-password autocomplete="off" />
        </el-form-item>
        <el-form-item label="确认新密码" prop="confirm_password">
          <el-input v-model="form.confirm_password" type="password" show-password autocomplete="off" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="loading" style="width: 100%" @click="submit">
            {{ loading ? '提交中...' : '确认修改' }}
          </el-button>
        </el-form-item>
        <el-form-item>
          <el-button link @click="logout">返回登录</el-button>
        </el-form-item>
      </el-form>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { useAuthStore } from '@/store/auth'
import { userAPI } from '@/api/auth'
import { errorMessage } from '@/utils/error'

const router = useRouter()
const authStore = useAuthStore()
const formRef = ref<FormInstance>()
const loading = ref(false)

const form = reactive({ old_password: '', new_password: '', confirm_password: '' })
const rules: FormRules = {
  old_password: [{ required: true, message: '请输入旧密码', trigger: 'blur' }],
  new_password: [
    { required: true, message: '请输入新密码', trigger: 'blur' },
    { min: 8, message: '密码长度至少 8 位', trigger: 'blur' },
  ],
  confirm_password: [
    { required: true, message: '请再次输入新密码', trigger: 'blur' },
    {
      validator: (_r, v, cb) =>
        v === form.new_password ? cb() : cb(new Error('两次输入的密码不一致')),
      trigger: 'blur',
    },
  ],
}

async function submit() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  loading.value = true
  try {
    const res = await userAPI.changeMyPassword(form.old_password, form.new_password)
    authStore.updateToken(res.access_token)
    ElMessage.success('密码修改成功')
    router.push(authStore.needsSetup ? '/setup-wizard' : '/dashboard')
  } catch (err: unknown) {
    ElMessage.error(errorMessage(err, '修改失败'))
  } finally {
    loading.value = false
  }
}

function logout() {
  authStore.logout()
  router.push('/login')
}
</script>

<style scoped>
.cp-container {
  min-height: 100dvh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: var(--c-bg);
}
.cp-card {
  width: 420px;
  max-width: 100%;
  padding: 40px 32px;
  background: var(--c-card);
  border-radius: 0;
  border: 1px solid var(--c-border);
}
.cp-header { text-align: center; margin-bottom: 28px; }
.cp-header h1 {
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 20px;
  line-height: 28px;
  font-weight: 600;
  color: var(--c-heading);
  margin: 0 0 8px;
}
.subtitle { color: var(--c-text-muted); font-size: 14px; line-height: 20px; margin: 0; }
</style>
