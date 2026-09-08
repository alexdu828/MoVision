<template>
  <div class="layout">
    <el-container style="height: 100vh">
      <!-- 侧边栏 -->
      <el-aside :width="isCollapsed ? '68px' : '220px'" class="sidebar">
        <div class="sidebar-header">
          <img v-if="logoSrc" :src="logoSrc" class="logo-img" />
          <span v-else class="logo-dot" />
          <Transition name="fade">
            <span v-if="!isCollapsed" class="logo-name">{{ systemTitle }}</span>
          </Transition>
        </div>
        <el-menu :default-active="route.path" :collapse="isCollapsed" :router="true" class="sidebar-menu">
          <el-menu-item index="/dashboard">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/></svg>
            <template #title>巡检概览</template>
          </el-menu-item>
          <el-menu-item index="/templates">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 01-2 2H5a2 2 0 01-2-2V5a2 2 0 012-2h11"/></svg>
            <template #title>巡检模板</template>
          </el-menu-item>
          <el-menu-item index="/reports">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/></svg>
            <template #title>巡检报告</template>
          </el-menu-item>
          <el-menu-item index="/plans">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/></svg>
            <template #title>巡检计划</template>
          </el-menu-item>
          <el-menu-item index="/schedules">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>
            <template #title>执行任务明细</template>
          </el-menu-item>
          <el-menu-item v-if="authStore.isAdmin" index="/users">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 00-3-3.87"/><path d="M16 3.13a4 4 0 010 7.75"/></svg>
            <template #title>用户管理</template>
          </el-menu-item>
          <el-menu-item v-if="authStore.isAdmin" index="/settings">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.07 4.93l-1.41 1.41M4.93 4.93l1.41 1.41"/></svg>
            <template #title>系统设置</template>
          </el-menu-item>
        </el-menu>
      </el-aside>

      <el-container>
        <el-header class="header">
          <div class="header-left">
            <el-button class="collapse-btn" @click="isCollapsed = !isCollapsed">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="18" x2="21" y2="18"/></svg>
            </el-button>
          </div>
          <div class="header-right">
            <el-button class="theme-toggle" @click="toggleTheme" :title="isDark ? '切换到浅色' : '切换到深色'">
              <el-icon><Moon v-if="!isDark" /><Sunny v-else /></el-icon>
            </el-button>
            <div class="header-clock" v-if="clock">{{ clock }}</div>
            <el-dropdown @command="handleCommand">
              <span class="user-info">
                <span class="user-avatar">{{ (authStore.username || 'A')[0] }}</span>
                {{ authStore.username || '用户' }}
              </span>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="changePassword">修改密码</el-dropdown-item>
                  <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </el-header>
        <!-- 状态栏 -->
        <div class="status-bar" v-if="zabbixInfo">
          <span class="status-item">
            <span class="status-dot" :class="zabbixInfo.server_status === 'connected' ? 'status-dot-ok' : 'status-dot-err'" />
            {{ zabbixInfo.server_status === 'connected' ? 'Zabbix Server 运行正常' : 'Zabbix 未连接' }}
          </span>
          <span class="status-item">
            <span class="status-dot" :class="aiEnabled ? 'status-dot-ok' : 'status-dot-off'" />
            {{ aiStatusText }}
          </span>
          <span class="status-item">数据库: {{ zabbixInfo.db_version || '—' }}</span>
          <span class="status-item" style="margin-left:auto">v1.5.0</span>
        </div>
        <el-main class="main-content">
          <router-view />
        </el-main>
      </el-container>
    </el-container>

    <!-- 自助修改密码 -->
    <el-dialog v-model="pwdDialog" title="修改密码" width="420px">
      <el-form ref="pwdFormRef" :model="pwdForm" :rules="pwdRules" label-width="90px">
        <el-form-item label="旧密码" prop="old_password">
          <el-input v-model="pwdForm.old_password" type="password" show-password autocomplete="off" />
        </el-form-item>
        <el-form-item label="新密码" prop="new_password">
          <el-input v-model="pwdForm.new_password" type="password" show-password autocomplete="off" />
        </el-form-item>
        <el-form-item label="确认密码" prop="confirm_password">
          <el-input v-model="pwdForm.confirm_password" type="password" show-password autocomplete="off" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="pwdDialog = false">取消</el-button>
        <el-button type="primary" :loading="pwdLoading" @click="submitChangePassword">确定</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Moon, Sunny } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { useAuthStore } from '@/store/auth'
import { userAPI } from '@/api'
import { useTheme } from '@/composables/useTheme'
import http from '@/api/http'

const { isDark, toggleTheme } = useTheme()

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const isCollapsed = ref(false)
const clock = ref('')
const zabbixInfo = ref<any>(null)
const systemTitle = ref('Sentinel')
const logoSrc = ref('')

// AI 分析状态（状态栏展示：启用状态 + 服务商:模型）
const aiEnabled = ref(false)
const aiProviderPreset = ref('deepseek')
const aiModel = ref('')
const AI_PROVIDER_NAMES: Record<string, string> = {
  deepseek: 'DeepSeek',
  openai: 'OpenAI',
  qwen: '通义千问',
  ollama: 'Ollama',
  custom: '自定义',
}
const aiProviderName = computed(() => AI_PROVIDER_NAMES[aiProviderPreset.value] || aiProviderPreset.value)
const aiStatusText = computed(() => {
  if (!aiEnabled.value) return 'AI 未启用'
  return `服务商：${aiProviderName.value} · 模型：${aiModel.value}`
})
let clockTimer: any = null

function updateClock() {
  const now = new Date()
  const date = now.toLocaleDateString('zh-CN', { month:'2-digit', day:'2-digit', weekday:'short' })
  const time = now.toLocaleTimeString('zh-CN', { hour:'2-digit', minute:'2-digit', second:'2-digit' })
  clock.value = date + ' ' + time
}

async function fetchSettings() {
  try {
    const res: any = await http.get('/settings')
    if (res.system_title) systemTitle.value = res.system_title
    if (res.logo_url) logoSrc.value = res.logo_url
    aiEnabled.value = res.ai_enabled === 'true' || res.ai_enabled === true
    aiProviderPreset.value = res.ai_provider_preset || 'deepseek'
    aiModel.value = res.ai_model || ''
  } catch {}
}

async function fetchZabbixInfo() {
  try { zabbixInfo.value = await http.get('/settings/zabbix-info') }
  catch { }
}

onMounted(() => {
  updateClock()
  clockTimer = setInterval(updateClock, 1000)
  fetchSettings()
  fetchZabbixInfo()
})

onUnmounted(() => {
  if (clockTimer) clearInterval(clockTimer)
})

// ─── 自助改密 ───────────────────────────────────────────
const pwdDialog = ref(false)
const pwdLoading = ref(false)
const pwdFormRef = ref<FormInstance>()
const pwdForm = reactive({ old_password: '', new_password: '', confirm_password: '' })
const pwdRules: FormRules = {
  old_password: [{ required: true, message: '请输入旧密码', trigger: 'blur' }],
  new_password: [
    { required: true, message: '请输入新密码', trigger: 'blur' },
    { min: 8, message: '密码长度至少 8 位', trigger: 'blur' },
  ],
  confirm_password: [
    { required: true, message: '请再次输入新密码', trigger: 'blur' },
    {
      validator: (_r: any, v: string, cb: any) =>
        v === pwdForm.new_password ? cb() : cb(new Error('两次输入的密码不一致')),
      trigger: 'blur',
    },
  ],
}

function openChangePassword() {
  pwdForm.old_password = ''
  pwdForm.new_password = ''
  pwdForm.confirm_password = ''
  pwdDialog.value = true
}

async function submitChangePassword() {
  const valid = await pwdFormRef.value?.validate().catch(() => false)
  if (!valid) return
  pwdLoading.value = true
  try {
    const res = await userAPI.changeMyPassword(pwdForm.old_password, pwdForm.new_password)
    authStore.updateToken(res.access_token)
    ElMessage.success('密码修改成功')
    pwdDialog.value = false
  } catch (err: any) {
    ElMessage.error(err.response?.data?.detail || '修改失败')
  } finally {
    pwdLoading.value = false
  }
}

async function handleCommand(command: string) {
  if (command === 'logout') {
    await authStore.logout()
    router.push('/login')
  } else if (command === 'changePassword') {
    openChangePassword()
  }
}
</script>

<style scoped>
.sidebar {
  background: var(--c-sidebar);
  border-right: 1px solid var(--c-border);
  transition: width 0.2s ease;
  overflow: hidden;
}

.sidebar-header {
  height: 56px;
  display: flex;
  align-items: center;
  padding: 0 18px;
  gap: 10px;
  border-bottom: 1px solid var(--c-border);
}

.logo-img { width: 28px; height: 28px; border-radius: 6px; object-fit: cover; flex-shrink: 0; }
.logo-dot {
  width: 8px; height: 8px;
  background: var(--c-blue);
  border-radius: 50%;
  flex-shrink: 0;
  animation: pulse-dot 2s infinite;
}

.logo-name {
  font-weight: 700;
  font-size: 15px;
  color: var(--c-text);
  white-space: nowrap;
}

.fade-enter-active, .fade-leave-active { transition: opacity 0.15s; }
.fade-enter-from, .fade-leave-to { opacity: 0; }

.sidebar-menu {
  border-right: none !important;
  padding: 8px 0;
  width: 100% !important;
}

.sidebar-menu .el-menu-item {
  margin: 1px 8px;
  border-radius: 8px;
  height: 40px;
  line-height: 40px;
  color: var(--c-text-sub);
  font-size: 13px;
  padding: 0 12px !important;
  transition: all 0.15s;
  display: flex;
  align-items: center;
  gap: 10px;
}

.sidebar-menu .el-menu-item:hover {
  background: var(--c-blue-soft);
  color: var(--c-blue);
}

.sidebar-menu .el-menu-item.is-active {
  background: var(--c-blue-soft);
  color: var(--c-blue);
  font-weight: 600;
}

.sidebar-menu .el-menu-item .el-menu-tooltip__trigger {
  display: flex;
  align-items: center;
  gap: 10px;
}

.sidebar-menu .el-menu-item .el-menu-tooltip__trigger svg {
  flex-shrink: 0;
}

/* collapsed state */
.el-menu--collapse {
  width: 68px;
}
.el-menu--collapse .el-menu-item {
  padding: 0 !important;
  justify-content: center;
}
.el-menu--collapse .el-menu-item span {
  display: none;
}

.collapse-btn {
  width: 32px; height: 32px;
  padding: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--c-border);
  border-radius: 8px;
  background: var(--c-sidebar);
  cursor: pointer;
  color: var(--c-text-sub);
}
.collapse-btn:hover { background: var(--c-hover-bg); }

.theme-toggle {
  width: 32px; height: 32px;
  padding: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--c-border);
  border-radius: 8px;
  background: var(--c-sidebar);
  cursor: pointer;
  color: var(--c-text-sub);
  font-size: 15px;
}
.theme-toggle:hover { background: var(--c-hover-bg); color: var(--c-blue); }

.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: var(--c-sidebar);
  border-bottom: 1px solid var(--c-border);
  padding: 0 20px;
  height: 56px;
}

.header-clock {
  font-family: 'JetBrains Mono', monospace;
  font-size: 11px;
  color: var(--c-text-sub);
  background: var(--c-soft-bg);
  padding: 4px 10px;
  border-radius: 6px;
  border: 1px solid var(--c-border);
}

.header-right {
  display: flex;
  align-items: center;
  gap: 12px;
}

.user-info {
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  font-size: 13px;
  color: var(--c-text-sub);
}

.user-avatar {
  width: 28px; height: 28px;
  background: var(--c-blue-soft);
  color: var(--c-blue);
  border-radius: 50%;
  font-weight: 700;
  font-size: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.status-bar {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 5px 20px;
  background: var(--c-soft-bg);
  border-bottom: 1px solid var(--c-border);
  font-size: 11px;
  color: var(--c-text-sub);
}

.status-item {
  display: flex;
  align-items: center;
  gap: 5px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 10px;
}

.status-dot {
  width: 6px; height: 6px;
  border-radius: 50%;
  display: inline-block;
}
.status-dot-ok { background: var(--c-ok); animation: pulse-dot 2s infinite; }
.status-dot-err { background: var(--c-danger); animation: pulse-dot 2s infinite; }
.status-dot-off { background: var(--c-text-sub); }

.main-content {
  background: var(--c-bg);
  padding: 0;
  overflow-y: auto;
}
</style>
