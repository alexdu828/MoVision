/** 巡检执行与调度任务 API */
import http from './http'
import type { InspectionDetailOut, InspectionTask, ScheduleJob } from './types'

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
