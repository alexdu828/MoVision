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
          <el-menu-item index="/schedules">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/></svg>
            <template #title>巡检计划</template>
          </el-menu-item>
          <el-menu-item index="/settings">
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
            <div class="header-clock" v-if="clock">{{ clock }}</div>
            <el-dropdown @command="handleCommand">
              <span class="user-info">
                <span class="user-avatar">{{ (authStore.username || 'A')[0] }}</span>
                {{ authStore.username || '用户' }}
              </span>
            </el-dropdown>
          </div>
        </el-header>
        <!-- 状态栏 -->
        <div class="status-bar" v-if="zabbixInfo">
          <span class="status-item">
            <span class="status-dot" :class="zabbixInfo.server_status === 'connected' ? 'status-dot-ok' : 'status-dot-err'" />
            {{ zabbixInfo.server_status === 'connected' ? 'Zabbix Server 运行正常' : 'Zabbix 未连接' }}
          </span>
          <span class="status-item">数据库: {{ zabbixInfo.db_version || '—' }}</span>
          <span class="status-item" style="margin-left:auto">v1.0.0</span>
        </div>
        <el-main class="main-content">
          <router-view />
        </el-main>
      </el-container>
    </el-container>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/store/auth'
import http from '@/api/http'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const isCollapsed = ref(false)
const clock = ref('')
const zabbixInfo = ref<any>(null)
const systemTitle = ref('ITOps-Watch')
const logoSrc = ref('')
let clockTimer: any = null

function updateClock() {
  const now = new Date()
  const date = now.toLocaleDateString('zh-CN', { month:'2-digit', day:'2-digit', weekday:'short' })
  const time = now.toLocaleTimeString('zh-CN', { hour:'2-digit', minute:'2-digit', second:'2-digit' })
  clock.value = date + ' ' + time
}

async function fetchSettings() {
  try {
    const res = await http.get('/settings')
    if (res.system_title) systemTitle.value = res.system_title
    if (res.logo_url) logoSrc.value = res.logo_url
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

function handleCommand(command: string) {
  if (command === 'logout') {
    authStore.logout()
    router.push('/login')
  }
}
</script>

<style scoped>
.sidebar {
  background: #fff;
  border-right: 1px solid #e4eaf3;
  transition: width 0.2s ease;
  overflow: hidden;
}

.sidebar-header {
  height: 56px;
  display: flex;
  align-items: center;
  padding: 0 18px;
  gap: 10px;
  border-bottom: 1px solid #e4eaf3;
}

.logo-img { width: 28px; height: 28px; border-radius: 6px; object-fit: cover; flex-shrink: 0; }
.logo-dot {
  width: 8px; height: 8px;
  background: #2563eb;
  border-radius: 50%;
  flex-shrink: 0;
  animation: pulse-dot 2s infinite;
}

.logo-name {
  font-weight: 700;
  font-size: 15px;
  color: #1a2332;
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
  color: #5a6f8a;
  font-size: 13px;
  padding: 0 12px !important;
  transition: all 0.15s;
  display: flex;
  align-items: center;
  gap: 10px;
}

.sidebar-menu .el-menu-item:hover {
  background: #eff4ff;
  color: #2563eb;
}

.sidebar-menu .el-menu-item.is-active {
  background: #eff4ff;
  color: #2563eb;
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
  border: 1px solid #e4eaf3;
  border-radius: 8px;
  background: #fff;
  cursor: pointer;
  color: #5a6f8a;
}
.collapse-btn:hover { background: #f1f5f9; }

.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: #fff;
  border-bottom: 1px solid #e4eaf3;
  padding: 0 20px;
  height: 56px;
}

.header-clock {
  font-family: 'JetBrains Mono', monospace;
  font-size: 11px;
  color: #5a6f8a;
  background: #f8fafc;
  padding: 4px 10px;
  border-radius: 6px;
  border: 1px solid #e4eaf3;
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
  color: #5a6f8a;
}

.user-avatar {
  width: 28px; height: 28px;
  background: #eff4ff;
  color: #2563eb;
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
  background: #f8fafc;
  border-bottom: 1px solid #e4eaf3;
  font-size: 11px;
  color: #5a6f8a;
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
.status-dot-ok { background: #16a34a; animation: pulse-dot 2s infinite; }
.status-dot-err { background: #dc2626; animation: pulse-dot 2s infinite; }

.main-content {
  background: #f0f4f9;
  padding: 0;
  overflow-y: auto;
}
</style>
