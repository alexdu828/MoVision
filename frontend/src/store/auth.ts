import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { authAPI } from '@/api'
import type { LoginRequest } from '@/api/types'

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string | null>(null)
  const username = ref<string>('')
  const role = ref<string>('viewer')
  const mustChangePassword = ref<boolean>(false)

  const isLoggedIn = computed(() => !!token.value)
  const userRole = computed(() => role.value)
  const isAdmin = computed(() => role.value === 'admin')

  async function login(credentials: LoginRequest) {
    const res = await authAPI.login(credentials)
    token.value = res.access_token
    username.value = res.username
    role.value = res.role || 'viewer'
    mustChangePassword.value = !!res.must_change_password
    localStorage.setItem('patrol_token', res.access_token)
    localStorage.setItem('patrol_username', res.username)
    localStorage.setItem('patrol_role', role.value)
    localStorage.setItem('patrol_must_change', mustChangePassword.value ? '1' : '0')
  }

  /** 自助改密成功后更新 token（含新 pv），并清除强制改密标记 */
  function updateToken(newToken: string) {
    token.value = newToken
    mustChangePassword.value = false
    localStorage.setItem('patrol_token', newToken)
    localStorage.setItem('patrol_must_change', '0')
  }

  function restoreSession() {
    const savedToken = localStorage.getItem('patrol_token')
    const savedUsername = localStorage.getItem('patrol_username')
    if (savedToken) {
      token.value = savedToken
      username.value = savedUsername || ''
      role.value = localStorage.getItem('patrol_role') || 'viewer'
      mustChangePassword.value = localStorage.getItem('patrol_must_change') === '1'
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
    role.value = 'viewer'
    mustChangePassword.value = false
    localStorage.removeItem('patrol_token')
    localStorage.removeItem('patrol_username')
    localStorage.removeItem('patrol_role')
    localStorage.removeItem('patrol_must_change')
  }

  return {
    token, username, role, mustChangePassword,
    isLoggedIn, userRole, isAdmin,
    login, updateToken, restoreSession, logout,
  }
})
