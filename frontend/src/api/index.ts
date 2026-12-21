/** 认证 API */
import http from './http'
import type {
  LoginRequest, LoginResponse, PatrolUser, Host, HostGroup, InspectionTemplate,
  ScheduleJob, InspectionTask, HealthScoreData, BizChainListItem, BizChainDetail,
  BizChainSavePayload, BizChainStatusOut, BizHostItem, BizHostTrigger, BizIcon,
  ZabbixProblem, ZabbixResolvedProblem, ZabbixProblemGroup, ZabbixProblemAIResponse, ProblemSummaryItem,
  ProblemSummaryResponse, ProblemSummaryFollowupResponse, PatrolIssue,
  InspectionDetailOut,
  MCPServer, MCPServerPayload, MCPTestResult,
} from './types'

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

/** 主机与主机组 API */
export const hostAPI = {
  getGroups: () =>
    http.get<unknown, HostGroup[]>('/templates/host-groups'),

  getHosts: (groupIds?: string) =>
    http.get<unknown, Host[]>('/templates/hosts', { params: { group_ids: groupIds } }),

  suggestKeys: (hostGroupIds: string, checkType: string, search: string = '') =>
    http.get<unknown, { items: { key_?: string; name?: string; itemid?: string; hostid?: string; units?: string }[] }>('/templates/suggest-keys', {
      params: { host_group_ids: hostGroupIds, check_type: checkType, search },
    }),

  previewMatch: (checkType: string, itemKey: string, hostId: number, hostGroupIds: string) =>
    http.get<unknown, { mode: string; host_id: number; host_name: string; items: { instance?: string; key_?: string; name?: string; lastvalue?: string | number; normalized_value?: string | number; units?: string }[] }>(
      '/templates/preview-match', {
        params: { check_type: checkType, item_key: itemKey, host_id: hostId, host_group_ids: hostGroupIds },
      }),
}

/** 巡检模板 API */
export const templateAPI = {
  list: () =>
    http.get<unknown, InspectionTemplate[]>('/templates'),

  get: (id: number) =>
    http.get<unknown, InspectionTemplate>(`/templates/${id}`),

  create: (data: Record<string, unknown>) =>
    http.post<unknown, InspectionTemplate>('/templates', data),

  update: (id: number, data: Record<string, unknown>) =>
    http.put<unknown, InspectionTemplate>(`/templates/${id}`, data),

  delete: (id: number) =>
    http.delete<unknown, { message?: string }>(`/templates/${id}`),

  copy: (id: number) =>
    http.post<unknown, InspectionTemplate>(`/templates/${id}/copy`),
}

/** 巡检执行 API */
export const inspectionAPI = {
  run: (templateId: number) =>
    // 巡检执行为长任务，超时与 Plans.vue runJob 对齐（10 分钟），两处调用方同受益
    http.post<unknown, InspectionTask>(`/inspections/run/${templateId}`, null, { timeout: 600000 }),

  /** 巡检预览：trigger_type=test，不进入报告/分析聚合 */
  runPreview: (templateId: number) =>
    http.post<unknown, InspectionTask>(`/inspections/run/${templateId}`, null, { params: { test: true }, timeout: 600000 }),

  sendPreview: (taskId: number, data: { channel: 'email' | 'wechat' | 'dingtalk'; to_addr?: string }) =>
    http.post<unknown, { success: boolean; message: string }>(`/inspections/tasks/${taskId}/test-send`, data),

  listTasks: (params?: { template_id?: number; schedule_job_id?: number; status?: string; trigger_type?: string; template_name?: string; start_date?: string; end_date?: string; scope?: string; include_test?: boolean; limit?: number; offset?: number }) =>
    http.get<unknown, InspectionTask[] | { items?: InspectionTask[] }>('/inspections/tasks', { params })
      .then((r) => (Array.isArray(r) ? r : r?.items ?? [])),

  listTasksByRange: (start: string, end: string) =>
    http.get<unknown, InspectionTask[]>('/inspections/tasks/by-range', { params: { start, end } }),

  getTaskDetail: (taskId: number) =>
    http.get<unknown, InspectionDetailOut>(`/inspections/tasks/${taskId}`),

  getTaskSummary: (taskId: number) =>
    http.get<unknown, unknown>(`/inspections/tasks/${taskId}/summary`),
}

/** 调度任务 API */
export const scheduleAPI = {
  list: (enabled?: boolean) =>
    http.get<unknown, ScheduleJob[]>('/scheduler', { params: { enabled } }),

  get: (id: number) =>
    http.get<unknown, ScheduleJob>(`/scheduler/${id}`),

  create: (data: Partial<ScheduleJob>) =>
    http.post<unknown, ScheduleJob>('/scheduler', data),

  update: (id: number, data: Partial<ScheduleJob>) =>
    http.put<unknown, ScheduleJob>(`/scheduler/${id}`, data),

  delete: (id: number) =>
    http.delete<unknown, { ok?: boolean }>(`/scheduler/${id}`),
}

/** 报告 API */
export const reportAPI = {
  getHealthScore: (days?: number) =>
    http.get<unknown, HealthScoreData>('/reports/health-score', { params: { days } }),

  exportReport: (taskId: number, fmt: 'html' | 'json' = 'html') =>
    http.get<unknown, unknown>(`/reports/export/${taskId}`, { params: { fmt } }),

  getZabbixProblems: (hostGroupIds?: string[], limit: number = 100) =>
    http.get<unknown, { items?: ZabbixProblem[] }>('/reports/zabbix-problems', {
      params: {
        host_group_ids: hostGroupIds && hostGroupIds.length ? hostGroupIds.join(',') : undefined,
        limit,
      },
    }),
  getZabbixResolvedProblems: (hostGroupIds?: string[], days: number = 7, limit: number = 500) =>
    http.get<unknown, { items?: ZabbixResolvedProblem[]; total?: number; days?: number }>('/reports/zabbix-resolved-problems', {
      params: {
        host_group_ids: hostGroupIds && hostGroupIds.length ? hostGroupIds.join(',') : undefined,
        days,
        limit,
      },
    }),
  getZabbixProblemGroups: () =>
    http.get<unknown, { items?: ZabbixProblemGroup[] }>('/reports/zabbix-problem-groups'),

  analyzeZabbixProblem: (payload: { name: string; severity_label: string; hosts: { name: string; host?: string; hostid?: string }[]; count?: number }) =>
    http.post<unknown, ZabbixProblemAIResponse>('/reports/zabbix-problems/ai-analyze', payload),
  summarizeProblems: (payload: { problems: ProblemSummaryItem[] }) =>
    http.post<unknown, ProblemSummaryResponse>('/reports/problems/ai-summary', payload),
  followupSummary: (form: FormData) =>
    http.post<unknown, ProblemSummaryFollowupResponse>('/reports/problems/ai-summary/followup', form, {
      timeout: 120000,
      silent: true,
    }),
}

/** MCP 服务配置 API（设置页维护；敏感 headers/env 由后端脱敏返回） */
export const mcpAPI = {
  list: () =>
    http.get<unknown, MCPServer[]>('/settings/mcp-servers')
      .then((r) => (Array.isArray(r) ? r : [])),

  create: (data: MCPServerPayload) =>
    http.post<unknown, MCPServer>('/settings/mcp-servers', data),

  update: (id: number, data: MCPServerPayload) =>
    http.put<unknown, MCPServer>(`/settings/mcp-servers/${id}`, data),

  remove: (id: number) =>
    http.delete<unknown, { ok: boolean }>(`/settings/mcp-servers/${id}`),

  /** 测试未保存表单或携带 id 复用已保存密钥 */
  test: (data: MCPServerPayload & { id?: number }) =>
    http.post<unknown, MCPTestResult>('/settings/mcp-servers/test', data, { timeout: 360000, silent: true }),

  testSaved: (id: number) =>
    http.post<unknown, MCPTestResult>(`/settings/mcp-servers/${id}/test`, null, { timeout: 360000, silent: true }),
}

/** Zabbix 当前问题面板：噪音规则（用户可配置，持久化到 SystemSetting） */
export const noiseRuleAPI = {
  get: () =>
    http.get<unknown, { rules?: string[] }>('/settings/noise-rules'),
  put: (rules: string[]) =>
    http.put<unknown, { rules?: string[] }>('/settings/noise-rules', { rules }),
}

/** 业务链 API（P1 业务视图：链列表 + 画布整体保存 + 状态轻量刷新） */
export const bizAPI = {
  list: () =>
    http.get<unknown, BizChainListItem[]>('/business/chains'),

  create: (data: { name: string; description?: string; critical?: boolean; sort_order?: number }) =>
    http.post<unknown, BizChainDetail>('/business/chains', data),

  get: (id: number) =>
    http.get<unknown, BizChainDetail>(`/business/chains/${id}`),

  save: (id: number, data: BizChainSavePayload) =>
    http.put<unknown, BizChainDetail>(`/business/chains/${id}`, data),

  delete: (id: number) =>
    http.delete<unknown, { ok: boolean }>(`/business/chains/${id}`),

  status: (id: number, silent = false) =>
    http.get<unknown, BizChainStatusOut>(`/business/chains/${id}/status`, { silent }),

  hostItems: (hostId: number) =>
    http.get<unknown, BizHostItem[]>('/business/host-items', { params: { host_id: hostId } }),

  hostTriggers: (hostId: number) =>
    http.get<unknown, BizHostTrigger[]>('/business/host-triggers', { params: { host_id: hostId } }),

  icons: () =>
    http.get<unknown, BizIcon[]>('/business/icons'),

  uploadIcon: (file: File, name = '') => {
    const fd = new FormData()
    fd.append('file', file)
    if (name) fd.append('name', name)
    return http.post<unknown, BizIcon>('/business/icons', fd)
  },

  deleteIcon: (id: number) =>
    http.delete<unknown, { ok: boolean }>(`/business/icons/${id}`),
}
