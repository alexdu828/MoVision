<template>
  <div class="layout">
    <el-container style="height: 100dvh">
      <!-- 侧边栏 -->
      <el-aside :width="isCollapsed ? '64px' : '240px'" class="sidebar">
        <el-menu :default-active="route.path" :collapse="isCollapsed" :router="true" class="sidebar-menu">
          <el-menu-item index="/dashboard">
            <svg width="17" height="17" viewBox="0 0 17 17" fill="none">
              <rect x="1" y="1" width="6.5" height="6.5" rx="1.5" fill="currentColor" opacity="0.9"/>
              <rect x="9.5" y="1" width="6.5" height="6.5" rx="1.5" fill="currentColor" opacity="0.5"/>
              <rect x="1" y="9.5" width="6.5" height="6.5" rx="1.5" fill="currentColor" opacity="0.5"/>
              <rect x="9.5" y="9.5" width="6.5" height="6.5" rx="1.5" fill="currentColor" opacity="0.3"/>
            </svg>
            <template #title>巡检概览</template>
          </el-menu-item>
          <el-menu-item v-if="canManageInspection" index="/templates">
            <svg width="17" height="17" viewBox="0 0 17 17" fill="none">
              <rect x="1.5" y="1" width="14" height="15" rx="2" stroke="currentColor" stroke-width="1.4" opacity="0.8"/>
              <line x1="4.5" y1="5.5" x2="12.5" y2="5.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" opacity="0.8"/>
              <line x1="4.5" y1="8.5" x2="12.5" y2="8.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" opacity="0.55"/>
              <line x1="4.5" y1="11.5" x2="9" y2="11.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" opacity="0.35"/>
            </svg>
            <template #title>巡检模板</template>
          </el-menu-item>
          <el-menu-item index="/reports">
            <svg width="17" height="17" viewBox="0 0 17 17" fill="none">
              <path d="M2 3h13v9a2 2 0 01-2 2H4a2 2 0 01-2-2V3z" stroke="currentColor" stroke-width="1.4" opacity="0.8"/>
              <polyline points="5,8 7,10 12,6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" opacity="0.8"/>
            </svg>
            <template #title>巡检报告</template>
          </el-menu-item>
          <el-menu-item v-if="canManageInspection" index="/plans">
            <svg width="17" height="17" viewBox="0 0 17 17" fill="none">
              <rect x="1.5" y="3" width="14" height="12" rx="2" stroke="currentColor" stroke-width="1.4" opacity="0.8"/>
              <line x1="1.5" y1="7" x2="15.5" y2="7" stroke="currentColor" stroke-width="1.2" opacity="0.45"/>
              <line x1="5.5" y1="1" x2="5.5" y2="5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" opacity="0.8"/>
              <line x1="11.5" y1="1" x2="11.5" y2="5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" opacity="0.8"/>
            </svg>
            <template #title>巡检计划</template>
          </el-menu-item>
          <el-menu-item v-if="canManageInspection" index="/business">
            <svg width="17" height="17" viewBox="0 0 17 17" fill="none">
              <circle cx="3.5" cy="13.5" r="2" stroke="currentColor" stroke-width="1.4" opacity="0.8"/>
              <circle cx="8.5" cy="3.5" r="2" stroke="currentColor" stroke-width="1.4" opacity="0.8"/>
              <circle cx="13.5" cy="13.5" r="2" stroke="currentColor" stroke-width="1.4" opacity="0.5"/>
              <path d="M4.5 11.7L7.5 5.3M9.5 5.3l3 6.4M5.5 13.5h6" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" opacity="0.55"/>
            </svg>
            <template #title>业务视图</template>
          </el-menu-item>
          <el-menu-item v-if="authStore.isAdmin" index="/users">
            <svg width="17" height="17" viewBox="0 0 17 17" fill="none">
              <circle cx="8.5" cy="5.5" r="3" stroke="currentColor" stroke-width="1.4" opacity="0.8"/>
              <path d="M2 15c0-3.314 2.91-6 6.5-6s6.5 2.686 6.5 6" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" opacity="0.7"/>
            </svg>
            <template #title>用户管理</template>
          </el-menu-item>
          <el-menu-item v-if="authStore.isAdmin" index="/settings">
            <svg width="17" height="17" viewBox="0 0 17 17" fill="none">
              <circle cx="8.5" cy="8.5" r="2.2" stroke="currentColor" stroke-width="1.4" opacity="0.8"/>
              <path d="M8.5 1v2M8.5 14v2M1 8.5h2M14 8.5h2M3.1 3.1l1.4 1.4M12.5 12.5l1.4 1.4M3.1 13.9l1.4-1.4M12.5 4.5l1.4-1.4" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" opacity="0.5"/>
            </svg>
            <template #title>系统设置</template>
          </el-menu-item>
        </el-menu>

        <!-- 底部: 折叠行 + 版本（OD side-foot） -->
        <div class="sidebar-footer" :class="{ 'is-collapsed': isCollapsed }">
          <button class="collapse-btn" @click="isCollapsed = !isCollapsed" :title="isCollapsed ? '展开' : '折叠'" :aria-label="isCollapsed ? '展开' : '折叠'">
            <svg width="16" height="16" viewBox="0 0 15 15" fill="none" :style="{ transform: isCollapsed ? 'rotate(180deg)' : 'none' }">
              <path d="M9.5 11.5L5.5 7.5l4-4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
            <span v-if="!isCollapsed" class="collapse-label">收起导航</span>
          </button>
          <div v-if="!isCollapsed" class="version-tag">v1.9.2</div>
        </div>
      </el-aside>

      <el-container>
        <!-- 顶栏: 状态感知 + 用户区 (Figma 对齐) -->
        <el-header class="header">
          <div class="header-left">
            <!-- 品牌（OD UI Shell：顶栏左置，黑底反白） -->
            <div class="top-brand">
              <img v-if="logoSrc" :src="logoSrc" class="logo-img" alt="logo" />
              <div v-else class="logo-tile">
                <svg width="15" height="15" viewBox="0 0 18 18" fill="none">
                  <path d="M9 1.5L16 5.5V12.5L9 16.5L2 12.5V5.5L9 1.5Z" stroke="white" stroke-width="1.5"/>
                  <circle cx="9" cy="9" r="2.2" fill="white"/>
                </svg>
              </div>
              <div class="logo-text">
                <div class="logo-name">{{ systemTitle }}</div>
                <div class="logo-sub">ZABBIX INSPECT</div>
              </div>
            </div>
            <span v-if="zabbixInfo" class="h-status" :class="zabbixInfo.server_status === 'connected' ? 'is-ok' : 'is-err'">
              <span class="h-status-dot" />
              Zabbix {{ zabbixInfo.server_status === 'connected' ? '运行正常' : '未连接' }}
            </span>
            <template v-if="zabbixInfo">
              <span class="h-meta sep">·</span>
              <span class="h-meta"><i>数据库</i><b>{{ zabbixInfo.db_version || '—' }}</b></span>
            </template>
            <template v-if="aiEnabled">
              <span class="h-meta sep">·</span>
              <span class="h-meta"><i>服务商</i><b>{{ aiProviderName }}</b></span>
              <span class="h-meta sep">·</span>
              <span class="h-meta"><i>模型</i><b>{{ aiModel }}</b></span>
            </template>
            <!-- AI 未启用：显示状态标签（原 v-else-if 双分支同条件，后者为死代码恒不渲染） -->
            <template v-else>
              <span v-if="zabbixInfo" class="h-meta sep">·</span>
              <span class="h-meta ai-off">AI 未启用</span>
            </template>
          </div>
          <div class="header-right">
            <span class="header-clock" v-if="clock">{{ clock }}</span>
            <button class="icon-btn theme-toggle" @click="toggleTheme" :title="isDark ? '切换到浅色' : '切换到深色'" :aria-label="isDark ? '切换到浅色' : '切换到深色'">
              <el-icon><Moon v-if="!isDark" /><Sunny v-else /></el-icon>
            </button>
            <span class="top-divider" aria-hidden="true"></span>
            <el-dropdown @command="handleCommand">
              <span class="user-info">
                <span class="user-avatar">{{ (authStore.username || 'A')[0] }}</span>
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
        </el-header>
        <el-main class="main-content">
          <!-- P1：深层页面面包屑（概览 / 当前页），提升深钻定位 -->
          <div v-if="!isDashboard" class="crumb">
            <router-link class="crumb-home" to="/dashboard">巡检概览</router-link>
            <span class="crumb-sep">/</span>
            <span class="crumb-cur">{{ routeTitle }}</span>
          </div>
          <!-- P1：viewer 只读提示条（后端守卫已生效，前端明示体验） -->
          <el-alert
            v-if="authStore.userRole === 'viewer'"
            type="info" :closable="false" show-icon class="readonly-banner"
            title="当前为只读视图：可查看巡检与报告，操作类功能请由 operator / admin 账号处理" />
          <router-view />
        </el-main>
      </el-container>
    </el-container>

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
const isDashboard = computed(() => route.path === '/dashboard')
const routeTitle = computed(() => String(route.meta.title || ''))
const isCollapsed = ref(false)
const clock = ref('')
const zabbixInfo = ref<any>(null)
const systemTitle = ref('Sentinel')
const logoSrc = ref('')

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
let clockTimer: any = null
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
  narrowMq = window.matchMedia('(max-width: 900px)')
  applyNarrowCollapse()
  narrowMq.addEventListener?.('change', applyNarrowCollapse)
})

onUnmounted(() => {
  if (clockTimer) clearInterval(clockTimer)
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
  display: flex;
  flex-direction: column;
}

/* 品牌区（OD UI Shell：顶栏左置 · 黑底反白 · 双主题一致用字面量） */
.top-brand {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
  margin-right: 8px;
}
.logo-tile {
  width: 28px; height: 28px;
  border-radius: 0;
  flex-shrink: 0;
  display: flex; align-items: center; justify-content: center;
  background: #0F62FE;  /* Carbon 品牌色双主题一致（OD --app-brand） */
}
.logo-img { width: 28px; height: 28px; border-radius: 0; object-fit: cover; flex-shrink: 0; }

.logo-text { min-width: 0; line-height: 1.25; }
.logo-name {
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-weight: 600;
  font-size: 14px;
  color: #FFFFFF;
  letter-spacing: 0.16px;
  white-space: nowrap;
}
.logo-sub {
  font-size: 9.5px;
  color: #8D8D8D;
  letter-spacing: 0.1em;
  margin-top: 1px;
  white-space: nowrap;
}

/* 主导航（OD：行高 48 · 14px · 图标 20px · hover 仅底色 · 激活 = 底 + 600 + 左 3px 竖条） */
.sidebar-menu {
  border-right: none !important;
  flex: 1;
  padding: 8px 0;
  width: 100% !important;
  overflow-y: auto;
}

.sidebar-menu .el-menu-item {
  margin: 0;
  border-radius: 0;
  height: 48px;
  line-height: 48px;
  color: var(--c-text-sub);
  font-size: 14px;
  letter-spacing: 0.16px;
  padding: 0 16px !important;
  transition: background 0.11s ease-out;
  display: flex;
  align-items: center;
  gap: 12px;
  white-space: nowrap;
}
.sidebar-menu .el-menu-item:hover {
  background: var(--c-nav-hover);
  color: var(--c-text-sub);
}
.sidebar-menu .el-menu-item.is-active {
  background: var(--c-active-bg);
  border: none;
  color: var(--c-active-color);
  font-weight: 600;
  box-shadow: inset 3px 0 0 var(--c-active-border);
}
.sidebar-menu .el-menu-item .el-menu-tooltip__trigger {
  display: flex;
  align-items: center;
  gap: 12px;
}
.sidebar-menu .el-menu-item svg,
.sidebar-menu .el-menu-item .el-menu-tooltip__trigger svg {
  flex-shrink: 0;
  width: 20px;
  height: 20px;
}

/* collapsed：64px 图标轨，图标居中，仅 tooltip（OD） */
.el-menu--collapse { width: 64px; }
.el-menu--collapse .el-menu-item {
  padding: 0 !important;
  justify-content: center;
}
.el-menu--collapse .el-menu-item span { display: none; }

/* 底部（OD side-foot：48px 折叠行 + Mono 版本） */
.sidebar-footer {
  border-top: 1px solid var(--c-border);
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}
.collapse-btn {
  width: 100%;
  height: 48px;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 16px;
  border: 0;
  border-radius: 0;
  background: transparent;
  cursor: pointer;
  color: var(--c-text-sub);
  font-size: 14px;
  letter-spacing: 0.16px;
  transition: background 0.11s ease-out;
}
.collapse-btn:hover { background: var(--c-nav-hover); }
.collapse-btn svg { transition: transform 0.2s ease; flex-shrink: 0; }
.collapse-label { white-space: nowrap; }
.version-tag {
  padding: 0 16px 14px;
  font-family: 'IBM Plex Mono', ui-monospace, monospace;
  font-size: 12px;
  color: var(--c-text-sub);
  letter-spacing: 0.32px;
}
.sidebar-footer.is-collapsed .collapse-btn { justify-content: center; padding: 0; }

/* 顶栏（OD UI Shell：48px 黑底反白 · 双主题一致） */
.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  background: var(--c-header-bg);
  border-bottom: 1px solid var(--c-header-line);
  padding: 0 16px;
  height: 48px;
  flex-shrink: 0;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
}
/* 状态感知（保留功能换皮：黑底上语义圆点 + 白字，去 pill 容器） */
.h-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 8px;
  font-size: 12px;
  font-weight: 400;
  letter-spacing: 0.16px;
  color: #FFFFFF;
  flex-shrink: 0;
  white-space: nowrap;
}
.h-status.is-ok .h-status-dot { background: #42BE65; }
.h-status.is-err .h-status-dot { background: #FA4D56; }
.h-status-dot {
  width: 6px; height: 6px;
  border-radius: 50%;
  background: #42BE65;
  animation: pulse-dot 2s infinite;
  flex-shrink: 0;
}
.h-meta { font-size: 12px; color: #C6C6C6; white-space: nowrap; }
.h-meta.sep { color: #525252; }
.h-meta i { font-style: normal; color: #8D8D8D; }
.h-meta b { font-weight: 400; color: #FFFFFF; }
.h-meta.ai-off { color: #8D8D8D; }

.header-right {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}
.header-clock {
  font-family: 'IBM Plex Mono', ui-monospace, monospace;
  font-size: 12px;
  color: #C6C6C6;
  letter-spacing: 0.32px;
  white-space: nowrap;
}
/* OD：图标点击面 48×48 透明无边框，hover #393939 */
.icon-btn {
  width: 48px; height: 48px;
  display: flex; align-items: center; justify-content: center;
  border: 0;
  border-radius: 0;
  background: transparent;
  cursor: pointer;
  color: #C6C6C6;
  font-size: 20px;
  transition: background 0.11s ease-out, color 0.11s ease-out;
}
.icon-btn:hover { background: #393939; color: #FFFFFF; }

.top-divider {
  width: 1px;
  height: 24px;
  background: #525252;
  flex: none;
}

/* OD：用户区无容器 · 圆形头像 #393939/#525252 边 */
.user-info {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 0 0 4px;
  border: 0;
  border-radius: 0;
  background: transparent;
  cursor: pointer;
  outline: none;
}
.user-avatar {
  width: 24px; height: 24px;
  border-radius: 50%;
  background: #393939;
  border: 1px solid #525252;
  color: #FFFFFF;
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-weight: 500;
  font-size: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.user-name {
  font-size: 14px;
  font-weight: 400;
  letter-spacing: 0.16px;
  color: #FFFFFF;
  white-space: nowrap;
}
.user-caret { color: #C6C6C6; flex-shrink: 0; }

.main-content {
  background: var(--c-bg);
  padding: 0;
  overflow-y: auto;
}

/* ─── P0 响应式：窄屏顶栏降密度 ─── */
@media (max-width: 1180px) {
  .header-left .h-meta { display: none; }
  .header-left .h-meta.ai-off { display: inline-flex; } /* 保留「AI 未启用」状态 */
}
@media (max-width: 900px) {
  .header-clock { display: none; }
}
@media (max-width: 720px) {
  .header { padding: 0 12px; }
  .user-name, .user-caret { display: none; }
  .header-left { gap: 6px; }
}
@media (max-width: 640px) {
  .top-brand .logo-text { display: none; }
}


/* P1 面包屑 */
.crumb {
  display: flex; align-items: center; gap: 6px;
  font-size: 12px; color: var(--c-text-muted);
  margin-bottom: 10px;
}
.crumb-home { color: var(--c-blue); text-decoration: none; }
.crumb-home:hover { text-decoration: underline; }
.crumb-cur { color: var(--c-text-sub); max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.readonly-banner { margin-bottom: 12px; }
.readonly-banner :deep(.el-alert__title) { font-size: 12px; }

</style>
