/** MCP 服务配置与噪音规则 API */
import http from './http'
import type { MCPServer, MCPServerPayload, MCPTestResult } from './types'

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
