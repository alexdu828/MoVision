import { createRouter, createWebHistory } from 'vue-router'
import type { RouteRecordRaw } from 'vue-router'
import { useAuthStore } from '@/store/auth'

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/Login.vue'),
    meta: { requiresAuth: false },
  },
  {
    path: '/change-password',
    name: 'ChangePassword',
    component: () => import('@/views/ChangePassword.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/setup-wizard',
    name: 'SetupWizard',
    component: () => import('@/views/SetupWizard.vue'),
    meta: { requiresAuth: true },
  },
  {
    path: '/',
    component: () => import('@/views/Layout.vue'),
    meta: { requiresAuth: true },
    redirect: '/dashboard',
    children: [
      {
        path: 'dashboard',
        name: 'Dashboard',
        component: () => import('@/views/Dashboard.vue'),
        meta: { title: '巡检概览', icon: 'DataAnalysis', roles: ['admin','operator','viewer'] },
      },
      {
        path: 'templates',
        name: 'Templates',
        component: () => import('@/views/Templates.vue'),
        meta: { title: '巡检模板', icon: 'List', roles: ['admin','operator'] },
      },
      {
        path: 'templates/create',
        name: 'TemplateCreate',
        component: () => import('@/views/TemplateEdit.vue'),
        meta: { title: '创建模板', roles: ['admin','operator'] },
      },
      {
        path: 'templates/:id/edit',
        name: 'TemplateEdit',
        component: () => import('@/views/TemplateEdit.vue'),
        meta: { title: '编辑模板', roles: ['admin','operator'] },
      },
      {
        path: 'tasks',
        redirect: '/reports',
      },
      {
        path: 'tasks/:id',
        name: 'TaskDetail',
        component: () => import('@/views/TaskDetail.vue'),
        meta: { title: '巡检详情', roles: ['admin','operator','viewer'] },
      },
      {
        path: 'reports',
        name: 'Reports',
        component: () => import('@/views/Reports.vue'),
        meta: { title: '巡检报告', icon: 'TrendCharts', roles: ['admin','operator','viewer'] },
      },
      {
        path: 'reports/digest/:id',
        name: 'DigestReport',
        component: () => import('@/views/DigestReport.vue'),
        meta: { title: '综合报告详情', roles: ['admin','operator','viewer'] },
      },
      {
        path: 'faults',
        name: 'FaultAnalysis',
        component: () => import('@/views/FaultAnalysis.vue'),
        meta: { title: '故障分析', icon: 'Warning', roles: ['admin','operator','viewer'] },
      },
      {
        path: 'plans',
        name: 'Plans',
        component: () => import('@/views/Plans.vue'),
        meta: { title: '巡检计划', icon: 'Timer', roles: ['admin','operator'] },
      },
      {
        path: 'business',
        name: 'Business',
        component: () => import('@/views/Business.vue'),
        meta: { title: '业务视图', roles: ['admin','operator'] },
      },
      { // v1.5.1：执行任务明细已合入巡检计划页抽屉，旧地址重定向兼容书签
        path: 'schedules',
        redirect: '/plans',
      },
      {
        path: 'users',
        name: 'Users',
        component: () => import('@/views/Users.vue'),
        meta: { title: '用户管理', icon: 'User', roles: ['admin'] },
      },
      {
        path: 'settings',
        name: 'Settings',
        component: () => import('@/views/Settings.vue'),
        meta: { title: '系统设置', icon: 'Setting', roles: ['admin'] },
      },
    ],
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

// 路由守卫：验证登录状态
router.beforeEach((to, _from, next) => {
  const authStore = useAuthStore()
  if (to.meta.requiresAuth !== false && !authStore.isLoggedIn) {
    next('/login')
    return
  }
  if (to.path === '/login' && authStore.isLoggedIn) {
    next(
      authStore.mustChangePassword
        ? '/change-password'
        : authStore.needsSetup
          ? '/setup-wizard'
          : '/dashboard',
    )
    return
  }
  // 强制改密优先于配置向导：后端改密白名单只放行改密接口，向导 API 会被 403
  if (
    authStore.isLoggedIn &&
    authStore.mustChangePassword &&
    to.path !== '/change-password'
  ) {
    next('/change-password')
    return
  }
  // 改密完成后，未完成向导前强制留在向导页。
  // 必须排除 mustChangePassword：否则双 flag 同真时 change-password ↔ setup-wizard
  // 互踢死循环（vue-router 环检测仅 dev 生效，生产构建同步递归卡死渲染进程）。
  if (
    authStore.isLoggedIn &&
    authStore.needsSetup &&
    !authStore.mustChangePassword &&
    to.path !== '/setup-wizard'
  ) {
    next('/setup-wizard')
    return
  }
  const roles = to.meta.roles as string[] | undefined
  if (roles && roles.length && !roles.includes(authStore.userRole)) {
    next('/dashboard')
    return
  }
  next()
})

export default router
