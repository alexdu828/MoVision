<template>
  <div class="layout app-shell">
    <!-- 左侧深色图标导航栏（参考稿风格） -->
    <aside class="rail">
      <router-link to="/dashboard" class="rail-logo" aria-label="巡检概览">
        <span
          class="rail-logo-tile"
          :class="{ 'has-logo': !!branding.logo_url, 'is-dark-backdrop': branding.logo_backdrop === 'dark' }"
        >
          <img v-if="branding.logo_url" :src="branding.logo_url" alt="" class="rail-logo-img" />
          <svg v-else width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <rect x="1" y="1" width="6" height="6" fill="#0F62FE"/>
            <rect x="9" y="1" width="6" height="6" fill="#78A9FF"/>
            <rect x="1" y="9" width="6" height="6" fill="#78A9FF"/>
            <rect x="9" y="9" width="6" height="6" fill="#0F62FE"/>
          </svg>
        </span>
      </router-link>

      <nav class="rail-nav" aria-label="主导航">
        <el-tooltip content="巡检概览" placement="right" :show-after="300">
          <router-link to="/dashboard" class="rail-item" :class="{ 'is-active': route.path.startsWith('/dashboard') }" aria-label="巡检概览">
            <svg width="18" height="18" viewBox="0 0 17 17" fill="none">
              <rect x="1" y="1" width="6.5" height="6.5" rx="1.5" fill="currentColor" opacity="0.9"/>
              <rect x="9.5" y="1" width="6.5" height="6.5" rx="1.5" fill="currentColor" opacity="0.5"/>
              <rect x="1" y="9.5" width="6.5" height="6.5" rx="1.5" fill="currentColor" opacity="0.5"/>
              <rect x="9.5" y="9.5" width="6.5" height="6.5" rx="1.5" fill="currentColor" opacity="0.3"/>
            </svg>
          </router-link>
        </el-tooltip>
        <el-tooltip v-if="canManageInspection" content="巡检模板" placement="right" :show-after="300">
          <router-link to="/templates" class="rail-item" :class="{ 'is-active': route.path.startsWith('/templates') }" aria-label="巡检模板">
            <svg width="18" height="18" viewBox="0 0 17 17" fill="none">
              <rect x="1.5" y="1" width="14" height="15" rx="2" stroke="currentColor" stroke-width="1.4"/>
              <line x1="4.5" y1="5.5" x2="12.5" y2="5.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>
              <line x1="4.5" y1="8.5" x2="12.5" y2="8.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" opacity="0.7"/>
              <line x1="4.5" y1="11.5" x2="9" y2="11.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" opacity="0.5"/>
            </svg>
          </router-link>
        </el-tooltip>
        <el-tooltip v-if="canManageInspection" content="业务视图" placement="right" :show-after="300">
          <router-link to="/business" class="rail-item" :class="{ 'is-active': route.path.startsWith('/business') }" aria-label="业务视图">
            <svg width="18" height="18" viewBox="0 0 17 17" fill="none">
              <circle cx="3.5" cy="13.5" r="2" stroke="currentColor" stroke-width="1.4"/>
              <circle cx="8.5" cy="3.5" r="2" stroke="currentColor" stroke-width="1.4"/>
              <circle cx="13.5" cy="13.5" r="2" stroke="currentColor" stroke-width="1.4" opacity="0.6"/>
              <path d="M4.5 11.7L7.5 5.3M9.5 5.3l3 6.4M5.5 13.5h6" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" opacity="0.7"/>
            </svg>
          </router-link>
        </el-tooltip>
        <el-tooltip v-if="canManageInspection" content="巡检计划" placement="right" :show-after="300">
          <router-link to="/plans" class="rail-item" :class="{ 'is-active': route.path.startsWith('/plans') || route.path.startsWith('/schedules') }" aria-label="巡检计划">
            <svg width="18" height="18" viewBox="0 0 17 17" fill="none">
              <path d="M2.5 4.5h12M2.5 8.5h12M2.5 12.5h8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
            </svg>
          </router-link>
        </el-tooltip>
        <el-tooltip content="巡检报告" placement="right" :show-after="300">
          <router-link to="/reports" class="rail-item" :class="{ 'is-active': route.path.startsWith('/reports') }" aria-label="巡检报告">
            <svg width="18" height="18" viewBox="0 0 17 17" fill="none">
              <path d="M2 3h13v9a2 2 0 01-2 2H4a2 2 0 01-2-2V3z" stroke="currentColor" stroke-width="1.4"/>
              <polyline points="5,8 7,10 12,6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </router-link>
        </el-tooltip>
        <el-tooltip content="故障分析" placement="right" :show-after="300">
          <router-link to="/faults" class="rail-item" :class="{ 'is-active': route.path.startsWith('/faults') }" aria-label="故障分析">
            <svg width="18" height="18" viewBox="0 0 17 17" fill="none">
              <path d="M8.5 1.6L15.8 14.4H1.2L8.5 1.6z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>
              <line x1="8.5" y1="6.4" x2="8.5" y2="9.9" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>
              <circle cx="8.5" cy="12.1" r="0.85" fill="currentColor"/>
            </svg>
          </router-link>
        </el-tooltip>
        <el-tooltip v-if="authStore.isAdmin" content="用户管理" placement="right" :show-after="300">
          <router-link to="/users" class="rail-item" :class="{ 'is-active': route.path.startsWith('/users') }" aria-label="用户管理">
            <svg width="18" height="18" viewBox="0 0 17 17" fill="none">
              <circle cx="8.5" cy="5.5" r="3" stroke="currentColor" stroke-width="1.4"/>
              <path d="M2 15c0-3.314 2.91-6 6.5-6s6.5 2.686 6.5 6" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>
            </svg>
          </router-link>
        </el-tooltip>
      </nav>

      <div class="rail-foot">
        <el-tooltip v-if="authStore.isAdmin" content="系统设置" placement="right" :show-after="300">
          <router-link to="/settings" class="rail-item" :class="{ 'is-active': route.path.startsWith('/settings') }" aria-label="系统设置">
            <el-icon :size="18"><Setting /></el-icon>
          </router-link>
        </el-tooltip>
        <el-tooltip :content="isDark ? '切换到浅色' : '切换到深色'" placement="right" :show-after="300">
          <button class="rail-item rail-btn" @click="toggleTheme" :aria-label="isDark ? '切换到浅色' : '切换到深色'">
            <el-icon :size="17"><Moon v-if="!isDark" /><Sunny v-else /></el-icon>
          </button>
        </el-tooltip>
      </div>
    </aside>

    <!-- 右侧主区 -->
    <div class="shell-main">
      <header class="topbar">
        <div class="topbar-left">
          <span class="topbar-title">{{ systemTitle }}</span>
          <div class="topbar-status" aria-label="Zabbix 与 AI 状态">
            <span
              v-if="zabbixInfo"
              class="h-pill h-pill-zabbix"
              :class="zabbixConnected ? 'is-ok' : 'is-err'"
              :title="zabbixConnected ? 'Zabbix 服务连接正常' : 'Zabbix 服务未连接'"
            >
              <span class="h-pill-value">{{ zabbixConnected ? '运行正常' : '未连接' }}</span>
            </span>
            <span
              v-if="aiEnabled"
              class="h-pill h-pill-ai"
              :title="aiTitle"
            >
              <svg class="h-pill-ai-icon" width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path d="M8 1.5l1.35 4.15L13.5 7 9.35 8.35 8 12.5 6.65 8.35 2.5 7l4.15-1.35L8 1.5z" fill="currentColor"/>
                <path d="M12.6 10.4l.55 1.45 1.45.55-1.45.55-.55 1.45-.55-1.45-1.45-.55 1.45-.55.55-1.45z" fill="currentColor" opacity=".65"/>
              </svg>
              <span class="h-pill-name">AI</span>
              <span class="h-pill-value h-pill-ai-value">
                <span>{{ aiProviderName }}</span>
                <span v-if="aiModel" class="h-pill-model" :title="aiModel">{{ aiModel }}</span>
              </span>
            </span>
            <span v-else class="h-pill h-pill-ai is-off" title="AI 分析未启用">
              <svg class="h-pill-ai-icon" width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path d="M8 1.5l1.35 4.15L13.5 7 9.35 8.35 8 12.5 6.65 8.35 2.5 7l4.15-1.35L8 1.5z" fill="currentColor"/>
                <path d="M12.6 10.4l.55 1.45 1.45.55-1.45.55-.55 1.45-.55-1.45-1.45-.55 1.45-.55.55-1.45z" fill="currentColor" opacity=".65"/>
              </svg>
              <span class="h-pill-name">AI</span>
              <span class="h-pill-value">未启用</span>
            </span>
          </div>
        </div>
        <div class="topbar-right">
          <span class="header-clock" v-if="clock">{{ clock }}</span>
          <el-dropdown @command="handleCommand">
            <span class="user-info">
              <span class="user-avatar">{{ (authStore.username || 'A')[0].toUpperCase() }}</span>
              <span class="user-name">{{ authStore.username || '用户' }}</span>
              <svg class="user-caret" width="10" height="10" viewBox="0 0 10 10" fill="none">
                <path d="M2 3.5l3 3 3-3" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>
              </svg>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="changePassword">修改密码</el-dropdown-item>
                <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>
      <main class="main-content">
        <!-- 只读账号提示 -->
        <el-alert
          v-if="authStore.userRole === 'viewer'"
          type="info" :closable="false" show-icon class="readonly-banner"
          title="当前为只读视图：可查看巡检与报告，操作类功能请由 operator / admin 账号处理" />
        <router-view />
        <footer class="app-footer">
          <div class="app-footer-head">
            <span class="app-footer-name">{{ branding.system_title || 'Zabbix 智能巡检系统' }}</span>
            <span class="app-footer-version">v{{ branding.app_version }}</span>
          </div>
          <p class="app-footer-desc">{{ branding.product_description }}</p>
        </footer>
      </main>
    </div>

    <!-- 自助修改密码 -->
    <el-dialog v-model="pwdDialog" title="修改密码" :width="'min(420px, 94vw)'">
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
import { Moon, Sunny, Setting } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { useAuthStore } from '@/store/auth'
import { userAPI } from '@/api/auth'
import { useTheme } from '@/composables/useTheme'
import { branding } from '@/composables/useBranding'
import http from '@/api/http'
import { errorMessage } from '@/utils/error'
import { SETTINGS_UPDATED_EVENT } from '@/utils/appEvents'

interface SettingsLite {
  system_title?: string
  ai_enabled?: string | boolean
  ai_provider_preset?: string
  ai_model?: string
}
interface ZabbixInfo {
  server_status?: string
}

const { isDark, toggleTheme } = useTheme()

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const isCollapsed = ref(false)
const clock = ref('')
const zabbixInfo = ref<ZabbixInfo | null>(null)
const systemTitle = ref('Sentinel')

// 管理性菜单（巡检模板/巡检计划）按角色过滤：viewer 无权访问，隐藏避免被守卫弹回首页
const canManageInspection = computed(() => ['admin', 'operator'].includes(authStore.userRole))

// AI 分析状态（顶栏展示：启用状态 + 服务商:模型）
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
const zabbixConnected = computed(() => zabbixInfo.value?.server_status === 'connected')
const aiTitle = computed(() => `AI 分析已启用：${aiProviderName.value}${aiModel.value ? ` ${aiModel.value}` : ''}`)
let clockTimer: ReturnType<typeof setInterval> | null = null
let narrowMq: MediaQueryList | null = null

// P2-lite：≤900px 视口自动折叠侧栏（保留用户手动展开/折叠的后续控制）
function applyNarrowCollapse() {
  if (narrowMq && narrowMq.matches) isCollapsed.value = true
}

function updateClock() {
  const now = new Date()
  const date = now.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit', weekday: 'short' })
  const time = now.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
  clock.value = date + ' ' + time
}

async function fetchSettings() {
  try {
    const res = await http.get<unknown, SettingsLite>('/settings')
    systemTitle.value = res.system_title || 'Sentinel'
    aiEnabled.value = res.ai_enabled === 'true' || res.ai_enabled === true
    aiProviderPreset.value = res.ai_provider_preset || 'deepseek'
    aiModel.value = res.ai_model || ''
  } catch {}
}

async function fetchZabbixInfo() {
  try { zabbixInfo.value = await http.get<unknown, ZabbixInfo>('/settings/zabbix-info') }
  catch { }
}

function handleSettingsUpdated() {
  fetchSettings()
}

onMounted(() => {
  updateClock()
  clockTimer = setInterval(updateClock, 1000)
  fetchSettings()
  fetchZabbixInfo()
  window.addEventListener(SETTINGS_UPDATED_EVENT, handleSettingsUpdated)
  narrowMq = window.matchMedia('(max-width: 900px)')
  applyNarrowCollapse()
  narrowMq.addEventListener?.('change', applyNarrowCollapse)
})

onUnmounted(() => {
  if (clockTimer) clearInterval(clockTimer)
  window.removeEventListener(SETTINGS_UPDATED_EVENT, handleSettingsUpdated)
  narrowMq?.removeEventListener?.('change', applyNarrowCollapse)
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
      validator: (_r, v, cb) =>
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
  } catch (err: unknown) {
    ElMessage.error(errorMessage(err, '修改失败'))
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
.app-shell {
  display: flex;
  height: 100dvh;
  background: var(--c-bg);
}

/* ─── 深色图标侧栏 ─── */
.rail {
  width: 60px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 14px 0 12px;
  background: #101114;
  gap: 10px;
  z-index: 20;
}
.rail-logo { display: flex; align-items: center; justify-content: center; margin-bottom: 12px; }
.rail-logo-tile {
  width: 32px; height: 32px;
  display: flex; align-items: center; justify-content: center;
  background: #FFFFFF;
  border-radius: 0;
}
.rail-logo-tile.has-logo { padding: 0; box-sizing: border-box; background: transparent; }
.rail-logo-tile.is-dark-backdrop { background: #161616; box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.16); }
.rail-logo-img { width: 100%; height: 100%; object-fit: contain; display: block; }
.rail-nav { display: flex; flex-direction: column; align-items: center; gap: 6px; flex: 1; }
.rail-foot { display: flex; flex-direction: column; align-items: center; gap: 6px; }
.rail-item {
  width: 38px; height: 38px;
  display: inline-flex; align-items: center; justify-content: center;
  border-radius: 0;
  color: #8E929C;
  background: transparent;
  border: none;
  cursor: pointer;
  text-decoration: none;
  transition: background 0.15s ease, color 0.15s ease;
}
.rail-item:hover { background: rgba(255, 255, 255, 0.09); color: #FFFFFF; }
.rail-item.is-active { background: #FFFFFF; color: #16181D; }
.rail-btn { padding: 0; }

/* ─── 主区域 ─── */
.shell-main { flex: 1; min-width: 0; display: flex; flex-direction: column; background: var(--c-bg); }

.topbar {
  height: 54px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 0 28px;
  background: var(--c-card);
  border-bottom: 1px solid var(--c-border);
}
.topbar-left { display: flex; align-items: center; gap: 14px; min-width: 0; overflow: hidden; }
.topbar-title {
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 14px; font-weight: 500; color: var(--c-heading); white-space: nowrap;
}
.topbar-status { display: flex; align-items: center; gap: 8px; min-width: 0; }
.h-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border: 1px solid transparent;
  border-radius: 24px;
  font-size: 12px;
  line-height: 1;
  white-space: nowrap;
  color: var(--c-text-sub);
  background: var(--c-soft-bg);
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.h-pill-name { font-weight: 500; opacity: 0.78; letter-spacing: 0.1px; }
.h-pill-value { font-weight: 500; }
.h-pill-zabbix.is-ok { background: var(--c-ok-soft); border-color: var(--c-tag-ok-border); color: var(--c-ok-deep); }
.h-pill-zabbix.is-err { background: var(--c-danger-soft); border-color: var(--c-tag-danger-border); color: var(--c-danger); }
.h-pill-ai { background: var(--c-purple-soft); color: var(--c-purple); }
.h-pill-ai-icon { width: 13px; height: 13px; flex-shrink: 0; }
.h-pill-ai.is-off { background: var(--c-soft-bg); border-color: var(--c-border); color: var(--c-text-muted); }
.h-pill-ai-value { display: inline-flex; align-items: center; gap: 6px; min-width: 0; }
.h-pill-model {
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 11px;
  font-weight: 400;
}
.topbar-right { display: flex; align-items: center; gap: 16px; flex-shrink: 0; }
.header-clock { font-size: 12px; color: var(--c-text-muted); font-variant-numeric: tabular-nums; white-space: nowrap; }
.user-info { display: inline-flex; align-items: center; gap: 8px; cursor: pointer; color: var(--c-text); outline: none; }
.user-avatar {
  width: 28px; height: 28px; border-radius: 50%;
  display: inline-flex; align-items: center; justify-content: center;
  background: var(--c-blue-soft); color: var(--c-blue-deep);
  font-size: 12px; font-weight: 600;
}
.user-name { font-size: 13px; color: var(--c-text-sub); }
.user-caret { color: var(--c-text-muted); }

.main-content { flex: 1; overflow-y: auto; overflow-x: hidden; display: flex; flex-direction: column; }
.readonly-banner { margin: 16px 28px 0; width: auto; }
.app-footer {
  margin-top: auto;
  flex-shrink: 0;
  padding: 16px 28px 20px;
  border-top: 1px solid var(--c-border);
  color: var(--c-text-muted);
  font-size: 11px;
  line-height: 1.55;
}
.app-footer-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.app-footer-name { color: var(--c-text); font-weight: 600; }
.app-footer-version { font-family: 'IBM Plex Mono', Menlo, Consolas, monospace; font-size: 10px; letter-spacing: 0.04em; white-space: nowrap; }
.app-footer-desc { margin: 3px 0 0; font-size: 11px; line-height: 1.6; color: var(--c-text-muted); }

@media (max-width: 900px) {
  .topbar { padding: 0 16px; gap: 8px; }
  .topbar-left { gap: 10px; }
  .topbar-status { gap: 6px; }
  .h-pill { height: 26px; padding: 0 8px; gap: 5px; }
  .h-pill-model { max-width: 140px; }
  .header-clock { display: none; }
  .rail { width: 52px; }
  .rail-item { width: 34px; height: 34px; }
  .app-footer { padding: 14px 16px 18px; }
}
</style>
