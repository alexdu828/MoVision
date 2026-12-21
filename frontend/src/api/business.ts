/** 业务链 API（P1 业务视图：链列表 + 画布整体保存 + 状态轻量刷新） */
import http from './http'
import type {
  BizChainDetail,
  BizChainListItem,
  BizChainSavePayload,
  BizChainStatusOut,
  BizHostItem,
  BizHostTrigger,
  BizIcon,
} from './types'

export const bizAPI = {
  list: () =>
    http.get<unknown, BizChainListItem[]>('/business/chains'),

  create: (data: { name: string; description?: string; critical?: boolean; sort_order?: number }) =>
    http.post<unknown, BizChainDetail>('/business/chains', data),

  get: (id: number, withStatus = true) =>
    http.get<unknown, BizChainDetail>(`/business/chains/${id}`, {
      params: withStatus ? undefined : { with_status: false },
    }),

  save: (id: number, data: BizChainSavePayload, withStatus = true) =>
    http.put<unknown, BizChainDetail>(`/business/chains/${id}`, data, {
      params: withStatus ? undefined : { with_status: false },
    }),

  delete: (id: number) =>
    http.delete<unknown, { ok: boolean }>(`/business/chains/${id}`),

  status: (id: number, silent = false, force = false) =>
    http.get<unknown, BizChainStatusOut>(`/business/chains/${id}/status`, {
      silent,
      params: force ? { force: true } : undefined,
    }),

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
