/** 报告 API */
import http from './http'
import type {
  ArtifactRef,
  HealthScoreData,
  ProblemSummaryFollowupResponse,
  ProblemSummaryItem,
  ProblemSummaryResponse,
  ZabbixProblem,
  ZabbixProblemAIResponse,
  ZabbixProblemGroup,
  ZabbixResolvedProblem,
} from './types'

export interface NavBadges {
  active_problems: number | null
  failed_reports: number
}

export const reportAPI = {
  getNavBadges: () =>
    http.get<unknown, NavBadges>('/reports/nav-badges', { silent: true }),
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
  summarizeProblems: (payload: { problems: ProblemSummaryItem[]; continue_from?: string; scope?: string; formats?: string[] }) =>
    http.post<unknown, ProblemSummaryResponse>('/reports/problems/ai-summary', payload),
  followupSummary: (form: FormData) =>
    http.post<unknown, ProblemSummaryFollowupResponse>('/reports/problems/ai-summary/followup', form, {
      timeout: 120000,
      silent: true,
    }),
  listArtifacts: (params?: { analysis_id?: string; conversation_id?: string; limit?: number }) =>
    http.get<unknown, { items: ArtifactRef[]; total: number }>('/reports/artifacts', { params, silent: true }),
  previewArtifact: (id: string) =>
    http.get<unknown, { artifact: ArtifactRef; html: string; preview_type?: string; preview?: unknown }>(
      `/reports/artifacts/${encodeURIComponent(id)}/preview`, { silent: true }),
  cleanupArtifacts: () =>
    http.post<unknown, { expired: number; files_removed: number }>('/reports/artifacts/cleanup'),
}
