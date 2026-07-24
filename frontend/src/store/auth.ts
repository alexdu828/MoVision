import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { authAPI } from '@/api'
import type { LoginRequest } from '@/api/types'

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string | null>(null)
  const username = ref<string>('')
  const role = ref<string>('viewer')

  const isLoggedIn = computed(() => !!token.value)
  const userRole = computed(() => role.value)

  async function login(credentials: LoginRequest) {
    const res = await authAPI.login(credentials)
    token.value = res.access_token
    username.value = res.username
    role.value = res.role || 'viewer'
    localStorage.setItem('patrol_token', res.access_token)
    localStorage.setItem('patrol_username', res.username)
    localStorage.setItem('patrol_role', role.value)
  }

  function restoreSession() {
    const savedToken = localStorage.getItem('patrol_token')
    const savedUsername = localStorage.getItem('patrol_username')
    if (savedToken) {
      token.value = savedToken
      username.value = savedUsername || ''
      role.value = localStorage.getItem('patrol_role') || 'viewer'
    }
  }

  async function logout() {
    try {
      await authAPI.logout()
    } catch {
      // 忽略登出错误
    }
    token.value = null
    username.value = ''
    localStorage.removeItem('patrol_token')
    localStorage.removeItem('patrol_username')
  }

  return { token, username, role, isLoggedIn, userRole, login, restoreSession, logout }
})
