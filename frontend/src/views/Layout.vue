<template>
  <div class="layout">
    <el-container style="height: 100dvh">
      <!-- 侧边栏 -->
      <el-aside :width="isCollapsed ? '64px' : '220px'" class="sidebar">
        <!-- Logo -->
        <div class="sidebar-header">
          <img v-if="logoSrc" :src="logoSrc" class="logo-img" alt="logo" />
          <div v-else class="logo-tile">
            <svg width="17" height="17" viewBox="0 0 18 18" fill="none">
              <path d="M9 1.5L16 5.5V12.5L9 16.5L2 12.5V5.5L9 1.5Z" stroke="white" stroke-width="1.5"/>
              <circle cx="9" cy="9" r="2.2" fill="white"/>
            </svg>
          </div>
          <Transition name="fade">
            <div v-if="!isCollapsed" class="logo-text">
              <div class="logo-name">{{ systemTitle }}</div>
              <div class="logo-sub">ZABBIX INSPECT</div>
            </div>
          </Transition>
        </div>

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

        <!-- 底部: 版本 + 折叠 -->
        <div class="sidebar-footer">
          <div v-if="!isCollapsed" class="version-tag">v1.9.2</div>
          <button class="collapse-btn" @click="isCollapsed = !isCollapsed" :title="isCollapsed ? '展开' : '折叠'" :aria-label="isCollapsed ? '展开' : '折叠'">
            <svg width="15" height="15" viewBox="0 0 15 15" fill="none" :style="{ transform: isCollapsed ? 'rotate(180deg)' : 'none' }">
              <path d="M9.5 11.5L5.5 7.5l4-4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </button>
        </div>
      </el-aside>

      <el-container>
        <!-- 顶栏: 状态感知 + 用户区 (Figma 对齐) -->
        <el-header class="header">
          <div class="header-left">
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

/* Logo 区 */
.sidebar-header {
  height: 64px;
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 0 16px;
  border-bottom: 1px solid var(--c-border);
  flex-shrink: 0;
}

.logo-tile {
  width: 34px; height: 34px;
  border-radius: 10px;
  flex-shrink: 0;
  display: flex; align-items: center; justify-content: center;
  background: var(--gradient-brand);
  box-shadow: var(--shadow-glow-primary);
}
.logo-img { width: 34px; height: 34px; border-radius: 10px; object-fit: cover; flex-shrink: 0; }

.logo-text { min-width: 0; }
.logo-name {
  font-family: 'Google Sans Flex', 'MiSans', sans-serif;
  font-weight: 700;
  font-size: 15px;
  color: var(--c-text);
  letter-spacing: -0.01em;
  white-space: nowrap;
}
.logo-sub {
  font-size: 9.5px;
  color: var(--c-active-color, #f6862a);
  letter-spacing: 0.1em;
  margin-top: 2px;
  white-space: nowrap;
}

.fade-enter-active, .fade-leave-active { transition: opacity 0.15s; }
.fade-enter-from, .fade-leave-to { opacity: 0; }

/* 主导航 */
.sidebar-menu {
  border-right: none !important;
  flex: 1;
  padding: 12px 8px;
  width: 100% !important;
  overflow-y: auto;
}

.sidebar-menu .el-menu-item {
  margin: 2px 0;
  border-radius: 12px;
  height: 42px;
  line-height: 42px;
  color: var(--c-text-muted);
  font-size: 13px;
  padding: 0 12px !important;
  transition: all 0.18s ease;
  display: flex;
  align-items: center;
  gap: 10px;
}
.sidebar-menu .el-menu-item:hover {
  background: var(--c-blue-soft);
  color: var(--c-blue);
}
.sidebar-menu .el-menu-item.is-active {
  background: var(--c-active-bg);
  border: 1px solid var(--c-active-border);
  color: var(--c-active-color);
  font-weight: 600;
}
.sidebar-menu .el-menu-item.is-active::after {
  content: '';
  margin-left: auto;
  width: 6px; height: 6px;
  border-radius: 50%;
  background: var(--c-active-color);
  flex-shrink: 0;
}
.sidebar-menu .el-menu-item .el-menu-tooltip__trigger {
  display: flex;
  align-items: center;
  gap: 10px;
}
.sidebar-menu .el-menu-item svg,
.sidebar-menu .el-menu-item .el-menu-tooltip__trigger svg {
  flex-shrink: 0;
}

/* collapsed */
.el-menu--collapse { width: 64px; }
.el-menu--collapse .el-menu-item {
  padding: 0 !important;
  justify-content: center;
}
.el-menu--collapse .el-menu-item span { display: none; }
.el-menu--collapse .el-menu-item.is-active::after { display: none; }

/* 底部: 版本 + 折叠 */
.sidebar-footer {
  padding: 8px 8px 14px;
  border-top: 1px solid var(--c-border);
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: center;
}
.version-tag {
  font-size: 10px;
  color: var(--c-text-muted);
  letter-spacing: 0.04em;
}
.collapse-btn {
  width: 100%;
  max-width: 190px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--c-border);
  border-radius: 10px;
  background: var(--c-soft-bg);
  cursor: pointer;
  color: var(--c-text-sub);
  transition: all 0.15s;
}
.collapse-btn:hover { background: var(--c-blue-soft); color: var(--c-blue); }
.collapse-btn svg { transition: transform 0.2s ease; }

/* 顶栏 */
.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  background: var(--c-header-bg);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--c-border);
  padding: 0 20px;
  height: 56px;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
}
.h-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 12px;
  border-radius: 9999px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.02em;
  flex-shrink: 0;
}
.h-status.is-ok {
  background: var(--c-ok-soft);
  border: 1px solid var(--c-tag-ok-border, rgba(34,211,165,0.3));
  color: var(--c-ok);
}
.h-status.is-err {
  background: var(--c-danger-soft);
  border: 1px solid var(--c-tag-danger-border, rgba(244,63,94,0.3));
  color: var(--c-danger);
}
.h-status-dot {
  width: 6px; height: 6px;
  border-radius: 50%;
  background: currentColor;
  animation: pulse-dot 2s infinite;
}
.h-meta { font-size: 11px; color: var(--c-text-secondary); white-space: nowrap; }
.h-meta.sep { color: var(--c-border); }
.h-meta i { font-style: normal; color: var(--c-text-muted); }
.h-meta b { font-weight: 500; color: var(--c-text); }
.h-meta.ai-off { color: var(--c-text-muted); }

.header-right {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}
.header-clock {
  font-family: 'JetBrains Mono', monospace;
  font-size: 11px;
  color: var(--c-text-sub);
  background: var(--c-soft-bg);
  padding: 5px 10px;
  border-radius: 8px;
  border: 1px solid var(--c-border);
}
.icon-btn {
  width: 32px; height: 32px;
  display: flex; align-items: center; justify-content: center;
  border: 1px solid var(--c-border);
  border-radius: 10px;
  background: var(--c-soft-bg);
  cursor: pointer;
  color: var(--c-text-sub);
  font-size: 15px;
  transition: all 0.15s;
}
.icon-btn:hover { background: var(--c-blue-soft); color: var(--c-blue); }

.user-info {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 12px 4px 4px;
  border-radius: 10px;
  border: 1px solid var(--c-border);
  background: var(--c-soft-bg);
  cursor: pointer;
  outline: none;
  transition: border-color 0.15s;
}
.user-info:hover { border-color: var(--c-active-border); }
.user-avatar {
  width: 26px; height: 26px;
  border-radius: 8px;
  background: var(--gradient-brand);
  color: #fff;
  font-family: 'Google Sans Flex', 'MiSans', sans-serif;
  font-weight: 700;
  font-size: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
}
.user-name {
  font-size: 12px;
  font-weight: 500;
  color: var(--c-active-color);
}
.user-caret { color: var(--c-text-muted); flex-shrink: 0; }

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
  .sidebar-header .logo-text { display: none; }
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
