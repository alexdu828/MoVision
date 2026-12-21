/** 认证与用户管理 API */
import http from './http'
import type { LoginRequest, LoginResponse, PatrolUser } from './types'

export const authAPI = {
  login: (data: LoginRequest) =>
    http.post<unknown, LoginResponse>('/auth/login', data),

  logout: () =>
    http.post('/auth/logout'),
}

/** 用户管理 API（本地账号） */
export const userAPI = {
  list: () =>
    http.get<unknown, PatrolUser[]>('/auth/users'),

  create: (data: { username: string; password: string; role: string }) =>
    http.post<unknown, PatrolUser>('/auth/users', data),

  updateRole: (username: string, role: string) =>
    http.post<unknown, PatrolUser>(`/auth/users/${encodeURIComponent(username)}/role`, { role }),

  resetPassword: (username: string, new_password: string) =>
    http.post<unknown, PatrolUser>(`/auth/users/${encodeURIComponent(username)}/password`, { new_password }),

  disable: (username: string) =>
    http.post<unknown, PatrolUser>(`/auth/users/${encodeURIComponent(username)}/disable`),

  enable: (username: string) =>
    http.post<unknown, PatrolUser>(`/auth/users/${encodeURIComponent(username)}/enable`),

  remove: (username: string) =>
    http.delete<unknown, { ok?: boolean }>(`/auth/users/${encodeURIComponent(username)}`),

  changeMyPassword: (old_password: string, new_password: string) =>
    http.post<unknown, { access_token: string; token_type: string }>(
      '/auth/users/me/password', { old_password, new_password }),
}
