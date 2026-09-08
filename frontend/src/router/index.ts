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
        path: 'plans',
        name: 'Plans',
        component: () => import('@/views/Plans.vue'),
        meta: { title: '巡检计划', icon: 'Timer', roles: ['admin','operator'] },
      },
      {
        path: 'schedules',
        name: 'Schedules',
        component: () => import('@/views/Schedules.vue'),
        meta: { title: '执行任务明细', icon: 'Clock', roles: ['admin','operator'] },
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
      authStore.needsSetup
        ? '/setup-wizard'
        : authStore.mustChangePassword
          ? '/change-password'
          : '/dashboard',
    )
    return
  }
  // 首次配置向导优先于改密：未完成向导前强制留在向导页
  if (authStore.isLoggedIn && authStore.needsSetup && to.path !== '/setup-wizard') {
    next('/setup-wizard')
    return
  }
  // 强制改密：未改密前只允许停留在改密页（向导已完成的前提下）
  if (
    authStore.isLoggedIn &&
    authStore.mustChangePassword &&
    !authStore.needsSetup &&
    to.path !== '/change-password'
  ) {
    next('/change-password')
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
