/** 巡检模板 API */
import http from './http'
import type { InspectionTemplate } from './types'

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
