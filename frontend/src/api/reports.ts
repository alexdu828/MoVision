/** 报告 API */
import http from './http'
import type {
  HealthScoreData,
  ProblemSummaryFollowupResponse,
  ProblemSummaryItem,
  ProblemSummaryResponse,
  ZabbixProblem,
  ZabbixProblemAIResponse,
  ZabbixProblemGroup,
  ZabbixResolvedProblem,
} from './types'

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
  summarizeProblems: (payload: { problems: ProblemSummaryItem[]; continue_from?: string }) =>
    http.post<unknown, ProblemSummaryResponse>('/reports/problems/ai-summary', payload),
  followupSummary: (form: FormData) =>
    http.post<unknown, ProblemSummaryFollowupResponse>('/reports/problems/ai-summary/followup', form, {
      timeout: 120000,
      silent: true,
    }),
}
