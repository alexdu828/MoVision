<template>
  <div class="layout app-shell">
    <!-- 移动端抽屉遮罩 -->
    <div v-if="isMobile && mobileNavOpen" class="sidebar-backdrop" aria-hidden="true" @click="closeMobileNav"></div>

    <!-- 侧边导航：≥1200px 可展开/收起；900–1199px 自动收为图标栏；<900px 抽屉 -->
    <aside
      class="sidebar"
      :class="{ 'is-collapsed': !isMobile && !desktopExpanded, 'is-mobile': isMobile, 'is-mobile-open': mobileNavOpen }"
      aria-label="侧边导航"
    >
      <div class="sidebar-head">
        <router-link to="/dashboard" class="sidebar-logo" aria-label="首页">
          <span
            class="sidebar-logo-tile"
            :class="{ 'has-logo': !!branding.logo_url, 'is-dark-backdrop': branding.logo_backdrop === 'dark' }"
          >
            <img v-if="branding.logo_url" :src="branding.logo_url" alt="" class="sidebar-logo-img" />
            <svg v-else width="18" height="18" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <rect x="1" y="1" width="6" height="6" fill="#0F62FE"/>
              <rect x="9" y="1" width="6" height="6" fill="#78A9FF"/>
              <rect x="1" y="9" width="6" height="6" fill="#78A9FF"/>
              <rect x="9" y="9" width="6" height="6" fill="#0F62FE"/>
            </svg>
          </span>
          <span class="sidebar-logo-text">{{ systemTitle }}</span>
        </router-link>
        <button v-if="isMobile" class="nav-item sidebar-close" type="button" aria-label="关闭导航" @click="closeMobileNav">
          <el-icon :size="18"><Close /></el-icon>
        </button>
      </div>

      <nav class="sidebar-nav" aria-label="主导航">
        <div v-for="group in navGroups" :key="group.title" class="nav-group">
          <div class="nav-group-title">{{ group.title }}</div>
          <el-tooltip
            v-for="item in group.items"
            :key="item.to"
            :content="navTooltip(item)"
            placement="right"
            :show-after="300"
            :disabled="showLabels"
          >
            <router-link
              :to="item.to"
              class="nav-item"
              :class="{ 'is-active': item.active(route.path) }"
              :aria-label="navAriaLabel(item)"
              :aria-current="item.active(route.path) ? 'page' : undefined"
            >
              <el-icon :size="18"><component :is="item.icon" /></el-icon>
              <span class="nav-label">{{ item.label }}</span>
              <span v-if="navCount(item) > 0" class="nav-badge" aria-hidden="true">
                {{ navCount(item) > 99 ? '99+' : navCount(item) }}
              </span>
            </router-link>
          </el-tooltip>
        </div>
      </nav>

      <div class="sidebar-foot">
        <el-dropdown
          trigger="click"
          :placement="showLabels ? 'top-start' : 'right-end'"
          @command="handleCommand"
        >
          <button
            class="nav-item nav-btn user-info"
            type="button"
            :aria-label="`账户菜单：${accountName}`"
            :title="showLabels ? undefined : accountName"
          >
            <span class="user-avatar" aria-hidden="true">{{ accountName[0].toUpperCase() }}</span>
            <span class="nav-label user-name">{{ accountName }}</span>
            <el-icon v-if="showLabels" class="user-caret" :size="12"><ArrowDown /></el-icon>
          </button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="changePassword">修改密码</el-dropdown-item>
              <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-tooltip v-if="!showLabels" :content="isDark ? '切换到浅色' : '切换到深色'" placement="right" :show-after="300">
          <button class="nav-item nav-btn" type="button" @click="toggleTheme" :aria-label="isDark ? '切换到浅色' : '切换到深色'">
            <el-icon :size="18"><Moon v-if="!isDark" /><Sunny v-else /></el-icon>
          </button>
        </el-tooltip>
        <div v-else class="theme-switch" role="group" aria-label="主题">
          <button
            type="button"
            class="theme-option"
            :class="{ 'is-active': !isDark }"
            :aria-pressed="!isDark"
            @click="setTheme('light')"
          >
            <el-icon :size="15"><Sunny /></el-icon>
            <span>浅色</span>
          </button>
          <button
            type="button"
            class="theme-option"
            :class="{ 'is-active': isDark }"
            :aria-pressed="isDark"
            @click="setTheme('dark')"
          >
            <el-icon :size="15"><Moon /></el-icon>
            <span>深色</span>
          </button>
        </div>
      </div>

      <!-- 侧栏右缘悬浮收起/展开按钮 -->
      <div v-if="!isNarrow" class="sidebar-toggle-wrap">
        <el-tooltip :content="sidebarCollapsed ? '展开导航' : '收起导航'" placement="right" :show-after="300">
          <button
            class="sidebar-toggle"
            type="button"
            @click="toggleSidebar"
            :aria-label="sidebarCollapsed ? '展开导航' : '收起导航'"
            :aria-expanded="!sidebarCollapsed"
          >
            <el-icon :size="13"><Expand v-if="sidebarCollapsed" /><Fold v-else /></el-icon>
          </button>
        </el-tooltip>
      </div>
    </aside>

    <!-- 右侧主区 -->
    <div class="shell-main">
      <header class="topbar">
        <div class="topbar-left">
          <button v-if="isMobile" class="topbar-menu" type="button" aria-label="打开导航" @click="openMobileNav">
            <el-icon :size="18"><Menu /></el-icon>
          </button>
          <span class="topbar-title">{{ pageTitle }}</span>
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
import { ref, reactive, computed, watch, onMounted, onUnmounted } from 'vue'
import type { Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Moon, Sunny, Setting, DataAnalysis, List, Share, Timer, TrendCharts, Warning, User,
  Fold, Expand, Menu, Close, ArrowDown,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { useAuthStore } from '@/store/auth'
import { userAPI } from '@/api/auth'
import { useTheme } from '@/composables/useTheme'
import { branding } from '@/composables/useBranding'
import http from '@/api/http'
import { errorMessage } from '@/utils/error'
import { SETTINGS_UPDATED_EVENT } from '@/utils/appEvents'
import { reportAPI } from '@/api/reports'

interface SettingsLite {
  system_title?: string
  ai_enabled?: string | boolean
  ai_provider_preset?: string
  ai_model?: string
}
interface ZabbixInfo {
  server_status?: string
}

const { isDark, setTheme, toggleTheme } = useTheme()

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const clock = ref('')
const zabbixInfo = ref<ZabbixInfo | null>(null)
const systemTitle = ref('Sentinel')
const accountName = computed(() => authStore.username || '用户')

// 侧边栏：≥1200px 可手动收起并持久化；900–1199px 自动收为图标栏；<900px 移动抽屉
const SIDEBAR_STORAGE_KEY = 'patrol-sidebar-collapsed'
const sidebarCollapsed = ref(localStorage.getItem(SIDEBAR_STORAGE_KEY) === '1')
const isNarrow = ref(window.matchMedia('(max-width: 1199px)').matches)
const isMobile = ref(window.matchMedia('(max-width: 899px)').matches)
const mobileNavOpen = ref(false)
const desktopExpanded = computed(() => !sidebarCollapsed.value && !isNarrow.value)
const showLabels = computed(() => (isMobile.value ? mobileNavOpen.value : desktopExpanded.value))

// 管理性菜单（巡检模板/巡检计划）按角色过滤：viewer 无权访问，隐藏避免被守卫弹回首页
const canManageInspection = computed(() => ['admin', 'operator'].includes(authStore.userRole))

interface NavItem {
  to: string
  label: string
  icon: Component
  active: (path: string) => boolean
  badge?: () => number
  badgeHint?: (count: number) => string
}
interface NavGroup {
  title: string
  items: NavItem[]
}

const navGroups = computed<NavGroup[]>(() => {
  const inspection: NavItem[] = [
    { to: '/dashboard', label: '巡检概览', icon: DataAnalysis, active: p => p.startsWith('/dashboard') },
  ]
  if (canManageInspection.value) {
    inspection.push(
      { to: '/templates', label: '巡检模板', icon: List, active: p => p.startsWith('/templates') },
      { to: '/business', label: '业务视图', icon: Share, active: p => p.startsWith('/business') },
      { to: '/plans', label: '巡检计划', icon: Timer, active: p => p.startsWith('/plans') || p.startsWith('/schedules') },
    )
  }
  const groups: NavGroup[] = [
    { title: '巡检', items: inspection },
    {
      title: '分析',
      items: [
        {
          to: '/reports', label: '巡检报告', icon: TrendCharts, active: p => p.startsWith('/reports'),
          badge: () => failedReports.value, badgeHint: n => `${n} 份报告未送达`,
        },
        {
          to: '/faults', label: '故障分析', icon: Warning, active: p => p.startsWith('/faults'),
          badge: () => activeProblems.value ?? 0, badgeHint: n => `当前 ${n} 个活跃问题`,
        },
      ],
    },
  ]
  if (authStore.isAdmin) {
    groups.push({
      title: '系统',
      items: [
        { to: '/users', label: '用户管理', icon: User, active: p => p.startsWith('/users') },
        { to: '/settings', label: '系统设置', icon: Setting, active: p => p.startsWith('/settings') },
      ],
    })
  }
  return groups
})

const pageTitle = computed(() => (route.meta.title as string | undefined) || systemTitle.value)

// 侧边栏徽标：活跃故障数（Zabbix 不可达时为 null）+ 未送达报告数
const activeProblems = ref<number | null>(null)
const failedReports = ref(0)

function navCount(item: NavItem): number {
  return Math.max(0, item.badge?.() ?? 0)
}
function navAriaLabel(item: NavItem): string {
  const n = navCount(item)
  return n > 0 && item.badgeHint ? `${item.label}，${item.badgeHint(n)}` : item.label
}
function navTooltip(item: NavItem): string {
  return navAriaLabel(item)
}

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
let badgeTimer: ReturnType<typeof setInterval> | null = null
let narrowMq: MediaQueryList | null = null
let mobileMq: MediaQueryList | null = null

async function fetchNavBadges() {
  try {
    const res = await reportAPI.getNavBadges()
    activeProblems.value = res?.active_problems ?? null
    failedReports.value = res?.failed_reports ?? 0
  } catch {
    // 静默降级：徽标失败不影响导航使用
  }
}

function syncViewport() {
  isNarrow.value = !!narrowMq?.matches
  isMobile.value = !!mobileMq?.matches
  if (!isMobile.value) mobileNavOpen.value = false
}
function openMobileNav() { mobileNavOpen.value = true }
function closeMobileNav() { mobileNavOpen.value = false }
function toggleSidebar() {
  sidebarCollapsed.value = !sidebarCollapsed.value
  localStorage.setItem(SIDEBAR_STORAGE_KEY, sidebarCollapsed.value ? '1' : '0')
}
function handleKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && mobileNavOpen.value) closeMobileNav()
}

watch([isMobile, mobileNavOpen], ([mobile, open]) => {
  document.body.style.overflow = mobile && open ? 'hidden' : ''
})
watch(() => route.fullPath, () => { mobileNavOpen.value = false })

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
  void fetchNavBadges()
}

onMounted(() => {
  updateClock()
  clockTimer = setInterval(updateClock, 1000)
  fetchSettings()
  fetchZabbixInfo()
  void fetchNavBadges()
  badgeTimer = setInterval(() => { void fetchNavBadges() }, 60_000)
  window.addEventListener(SETTINGS_UPDATED_EVENT, handleSettingsUpdated)
  narrowMq = window.matchMedia('(max-width: 1199px)')
  mobileMq = window.matchMedia('(max-width: 899px)')
  syncViewport()
  narrowMq.addEventListener?.('change', syncViewport)
  mobileMq.addEventListener?.('change', syncViewport)
  window.addEventListener('keydown', handleKeydown)
})

onUnmounted(() => {
  if (clockTimer) clearInterval(clockTimer)
  if (badgeTimer) clearInterval(badgeTimer)
  window.removeEventListener(SETTINGS_UPDATED_EVENT, handleSettingsUpdated)
  narrowMq?.removeEventListener?.('change', syncViewport)
  mobileMq?.removeEventListener?.('change', syncViewport)
  window.removeEventListener('keydown', handleKeydown)
  document.body.style.overflow = ''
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

/* ─── 侧边导航（Carbon 令牌：表面/激活/hover 随主题） ─── */
.sidebar {
  width: 232px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  padding: 12px 0;
  background: var(--c-sidebar);
  border-right: 1px solid var(--c-border);
  position: relative;
  z-index: 30;
  overflow: visible;
  transition: width 0.18s ease;
}
.sidebar.is-collapsed { width: 64px; }
.sidebar-head { display: flex; align-items: center; gap: 4px; padding: 0 12px 0 20px; margin-bottom: 10px; }
.sidebar.is-collapsed .sidebar-head { justify-content: center; padding: 0; }
.sidebar-logo {
  display: flex; align-items: center; gap: 10px;
  flex: 1; min-width: 0; height: 44px;
  color: var(--c-heading); text-decoration: none;
}
.sidebar-logo:hover { opacity: 1; }
.sidebar.is-collapsed .sidebar-logo { flex: 0 0 auto; justify-content: center; }
.sidebar-logo-tile {
  width: 32px; height: 32px; flex-shrink: 0;
  display: flex; align-items: center; justify-content: center;
}
.sidebar-logo-tile.has-logo { padding: 0; box-sizing: border-box; }
.sidebar-logo-tile.is-dark-backdrop { background: #161616; box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.16); }
.sidebar-logo-img { width: 100%; height: 100%; object-fit: contain; display: block; }
.sidebar-logo-text { font-size: 14px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sidebar.is-collapsed .sidebar-logo-text { display: none; }

.sidebar-nav { flex: 1; min-height: 0; overflow-y: auto; overflow-x: hidden; display: flex; flex-direction: column; gap: 12px; }
.nav-group { display: flex; flex-direction: column; gap: 2px; }
.nav-group-title {
  padding: 4px 20px;
  font-size: 11px; font-weight: 500; letter-spacing: 0.06em;
  color: var(--c-text-muted); white-space: nowrap;
}
.sidebar.is-collapsed .nav-group-title {
  height: 1px; padding: 0; margin: 6px 16px;
  font-size: 0; line-height: 0; overflow: hidden;
  background: var(--c-border);
}

.nav-item {
  position: relative;
  display: flex; align-items: center; gap: 10px;
  width: 100%; height: 44px;
  padding: 0 20px;
  border: none; background: transparent;
  color: var(--c-text-sub);
  font: inherit; font-size: 13px; font-weight: 400;
  text-align: left; text-decoration: none; white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.nav-item:hover { background: var(--c-nav-hover); color: var(--c-text); }
.nav-item.is-active { background: var(--c-active-bg); color: var(--c-active-color); font-weight: 600; }
.nav-item.is-active::before {
  content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 3px;
  background: var(--c-active-border);
}
.nav-item .el-icon { flex-shrink: 0; }
.nav-label { overflow: hidden; text-overflow: ellipsis; }
.nav-badge {
  margin-left: auto;
  min-width: 18px; height: 18px; padding: 0 5px;
  display: inline-flex; align-items: center; justify-content: center;
  border: 1px solid var(--c-tag-danger-border);
  background: var(--c-danger-soft); color: var(--c-danger);
  font-size: 11px; font-weight: 600; line-height: 1;
  font-variant-numeric: tabular-nums;
}
.nav-item:focus-visible { outline: 2px solid var(--c-active-border); outline-offset: -2px; }
.sidebar.is-collapsed .nav-item { justify-content: center; padding: 0; gap: 0; }
.sidebar.is-collapsed .nav-label { display: none; }
.sidebar.is-collapsed .nav-badge {
  position: absolute; top: 5px; right: 5px;
  margin: 0; min-width: 16px; height: 16px; padding: 0 3px; font-size: 10px;
}

.sidebar-close { width: 44px; flex: 0 0 44px; padding: 0; justify-content: center; }
.sidebar-foot { display: flex; flex-direction: column; gap: 2px; margin-top: 8px; padding-top: 8px; border-top: 1px solid var(--c-border); }
.nav-btn { flex: none; }

.sidebar-toggle-wrap {
  position: absolute;
  top: 50%; right: -13px;
  transform: translateY(-50%);
  z-index: 31;
  display: flex;
}
.sidebar-toggle {
  width: 26px; height: 26px;
  display: inline-flex; align-items: center; justify-content: center;
  padding: 0;
  border: 1px solid var(--c-border);
  border-radius: 50%;
  background: var(--c-sidebar);
  color: var(--c-text-sub);
  cursor: pointer;
  box-shadow: var(--shadow-overlay);
  transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}
.sidebar-toggle:hover { background: var(--c-nav-hover); color: var(--c-text); border-color: var(--c-active-border); }
.sidebar-toggle:focus-visible { outline: 2px solid var(--c-active-border); outline-offset: 2px; }

.theme-switch {
  display: flex; gap: 2px;
  margin: 4px 12px 0; padding: 2px;
  height: 40px;
  border: 1px solid var(--c-border);
  background: var(--c-soft-bg);
}
.theme-option {
  flex: 1;
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  border: none; background: transparent;
  color: var(--c-text-sub);
  font: inherit; font-size: 12px; font-weight: 400;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.theme-option:hover { background: var(--c-nav-hover); color: var(--c-text); }
.theme-option.is-active {
  background: var(--c-active-bg); color: var(--c-active-color); font-weight: 600;
}
.theme-option.is-active .el-icon { color: var(--c-active-border); }
.theme-option:focus-visible { outline: 2px solid var(--c-active-border); outline-offset: -2px; }

.sidebar-backdrop { position: fixed; inset: 0; z-index: 29; background: var(--el-mask-color); }

/* <900px：抽屉从左侧滑入，始终显示标签 */
.sidebar.is-mobile {
  position: fixed; top: 0; bottom: 0; left: 0;
  width: 232px; max-width: 86vw;
  padding-bottom: calc(12px + env(safe-area-inset-bottom));
  overflow: hidden;
  box-shadow: var(--shadow-overlay);
  transform: translateX(-100%);
  visibility: hidden;
  transition: transform 0.18s ease, visibility 0.18s;
}
.sidebar.is-mobile.is-mobile-open { transform: none; visibility: visible; }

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
.topbar-menu {
  width: 36px; height: 36px; flex-shrink: 0;
  display: inline-flex; align-items: center; justify-content: center;
  border: 1px solid var(--c-border);
  background: transparent; color: var(--c-text);
  cursor: pointer;
}
.topbar-menu:hover { background: var(--c-nav-hover); }
.topbar-title {
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 14px; font-weight: 600; color: var(--c-heading);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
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

/* 侧栏底部账户菜单 */
.user-info { gap: 10px; }
.user-avatar {
  width: 28px; height: 28px; flex-shrink: 0; border-radius: 50%;
  display: inline-flex; align-items: center; justify-content: center;
  background: var(--c-blue-soft); color: var(--c-blue-deep);
  font-size: 12px; font-weight: 600;
}
.user-name { overflow: hidden; text-overflow: ellipsis; font-size: 13px; color: var(--c-text-sub); }
.user-caret { margin-left: auto; flex-shrink: 0; color: var(--c-text-muted); }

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

@media (max-width: 899px) {
  .topbar { padding: 0 16px; gap: 8px; }
  .topbar-left { gap: 10px; }
  .topbar-status { display: none; }
  .header-clock { display: none; }
  .app-footer { padding: 14px 16px 18px; }
}
</style>
