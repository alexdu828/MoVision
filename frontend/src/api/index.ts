/** 认证 API */
import http from './http'
import type { LoginRequest, LoginResponse, PatrolUser, BizChainListItem, BizChainDetail, BizChainSavePayload, BizChainStatusOut, BizHostItem } from './types'

export const authAPI = {
  login: (data: LoginRequest) =>
    http.post<any, LoginResponse>('/auth/login', data),

  logout: () =>
    http.post('/auth/logout'),
}

/** 用户管理 API（本地账号） */
export const userAPI = {
  list: () =>
    http.get<any, PatrolUser[]>('/auth/users'),

  create: (data: { username: string; password: string; role: string }) =>
    http.post<any, PatrolUser>('/auth/users', data),

  updateRole: (username: string, role: string) =>
    http.post<any, PatrolUser>(`/auth/users/${encodeURIComponent(username)}/role`, { role }),

  resetPassword: (username: string, new_password: string) =>
    http.post<any, PatrolUser>(`/auth/users/${encodeURIComponent(username)}/password`, { new_password }),

  disable: (username: string) =>
    http.post<any, PatrolUser>(`/auth/users/${encodeURIComponent(username)}/disable`),

  enable: (username: string) =>
    http.post<any, PatrolUser>(`/auth/users/${encodeURIComponent(username)}/enable`),

  remove: (username: string) =>
    http.delete<any, any>(`/auth/users/${encodeURIComponent(username)}`),

  changeMyPassword: (old_password: string, new_password: string) =>
    http.post<any, { access_token: string; token_type: string }>(
      '/auth/users/me/password', { old_password, new_password }),
}

/** 主机与主机组 API */
export const hostAPI = {
  getGroups: () =>
    http.get<any, any[]>('/templates/host-groups'),

  getHosts: (groupIds?: string) =>
    http.get<any, any[]>('/templates/hosts', { params: { group_ids: groupIds } }),

  suggestKeys: (hostGroupIds: string, checkType: string, search: string = '') =>
    http.get<any, { items: any[] }>('/templates/suggest-keys', {
      params: { host_group_ids: hostGroupIds, check_type: checkType, search },
    }),

  previewMatch: (checkType: string, itemKey: string, hostId: number, hostGroupIds: string) =>
    http.get<any, { mode: string; host_id: number; host_name: string; items: any[] }>(
      '/templates/preview-match', {
        params: { check_type: checkType, item_key: itemKey, host_id: hostId, host_group_ids: hostGroupIds },
      }),
}

/** 巡检模板 API */
export const templateAPI = {
  list: () =>
    http.get<any, any[]>('/templates'),

  get: (id: number) =>
    http.get<any, any>(`/templates/${id}`),

  create: (data: any) =>
    http.post<any, any>('/templates', data),

  update: (id: number, data: any) =>
    http.put<any, any>(`/templates/${id}`, data),

  delete: (id: number) =>
    http.delete<any, any>(`/templates/${id}`),

  copy: (id: number) =>
    http.post<any, any>(`/templates/${id}/copy`),
}

/** 巡检执行 API */
export const inspectionAPI = {
  run: (templateId: number) =>
    // 巡检执行为长任务，超时与 Plans.vue runJob 对齐（10 分钟），两处调用方同受益
    http.post<any, any>(`/inspections/run/${templateId}`, null, { timeout: 600000 }),

  /** 模板测试：trigger_type=test，不进入报告/分析聚合 */
  runTest: (templateId: number) =>
    http.post<any, any>(`/inspections/run/${templateId}`, null, { params: { test: true }, timeout: 600000 }),

  testSend: (taskId: number, data: { channel: 'email' | 'wechat' | 'dingtalk'; to_addr?: string }) =>
    http.post<any, { success: boolean; message: string }>(`/inspections/tasks/${taskId}/test-send`, data),

  listTasks: (params?: { template_id?: number; schedule_job_id?: number; status?: string; trigger_type?: string; template_name?: string; start_date?: string; end_date?: string; scope?: string; include_test?: boolean; limit?: number; offset?: number }) =>
    http.get<any, any>('/inspections/tasks', { params }).then((r: any) => r?.items ?? r ?? []),

  listTasksByRange: (start: string, end: string) =>
    http.get<any, any[]>('/inspections/tasks/by-range', { params: { start, end } }),

  getTaskDetail: (taskId: number) =>
    http.get<any, any>(`/inspections/tasks/${taskId}`),

  getTaskSummary: (taskId: number) =>
    http.get<any, any>(`/inspections/tasks/${taskId}/summary`),
}

/** 调度任务 API */
export const scheduleAPI = {
  list: (enabled?: boolean) =>
    http.get<any, any[]>('/scheduler', { params: { enabled } }),

  get: (id: number) =>
    http.get<any, any>(`/scheduler/${id}`),

  create: (data: any) =>
    http.post<any, any>('/scheduler', data),

  update: (id: number, data: any) =>
    http.put<any, any>(`/scheduler/${id}`, data),

  delete: (id: number) =>
    http.delete<any, any>(`/scheduler/${id}`),
}

/** 报告 API */
export const reportAPI = {
  getHealthScore: (days?: number) =>
    http.get<any, any>('/reports/health-score', { params: { days } }),

  exportReport: (taskId: number, fmt: 'html' | 'json' = 'html') =>
    http.get<any, any>(`/reports/export/${taskId}`, { params: { fmt } }),

  getZabbixProblems: (hostGroupIds?: number[], limit: number = 100) =>
    http.get<any, any>('/reports/zabbix-problems', {
      params: {
        host_group_ids: hostGroupIds && hostGroupIds.length ? hostGroupIds.join(',') : undefined,
        limit,
      },
    }),
  getZabbixProblemGroups: () =>
    http.get<any, any>('/reports/zabbix-problem-groups'),

  analyzeZabbixProblem: (payload: { name: string; severity_label: string; hosts: any[]; count?: number }) =>
    http.post<any, any>('/reports/zabbix-problems/ai-analyze', payload),
}

/** Zabbix 当前问题面板：噪音规则（用户可配置，持久化到 SystemSetting） */
export const noiseRuleAPI = {
  get: () =>
    http.get<any, any>('/settings/noise-rules'),
  put: (rules: string[]) =>
    http.put<any, any>('/settings/noise-rules', { rules }),
}

/** 业务链 API（P1 业务视图：链列表 + 画布整体保存 + 状态轻量刷新） */
export const bizAPI = {
  list: () =>
    http.get<any, BizChainListItem[]>('/business/chains'),

  create: (data: { name: string; description?: string; critical?: boolean; sort_order?: number }) =>
    http.post<any, BizChainDetail>('/business/chains', data),

  get: (id: number) =>
    http.get<any, BizChainDetail>(`/business/chains/${id}`),

  save: (id: number, data: BizChainSavePayload) =>
    http.put<any, BizChainDetail>(`/business/chains/${id}`, data),

  delete: (id: number) =>
    http.delete<any, { ok: boolean }>(`/business/chains/${id}`),

  status: (id: number) =>
    http.get<any, BizChainStatusOut>(`/business/chains/${id}/status`),

  hostItems: (hostId: number) =>
    http.get<any, BizHostItem[]>('/business/host-items', { params: { host_id: hostId } }),
}
