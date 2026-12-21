/** 主机与主机组 API */
import http from './http'
import type { Host, HostGroup } from './types'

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
