import { ref } from 'vue'
import { bizAPI } from '@/api/business'
import type { BizHostItem, BizHostTrigger, BizNode, BizNodeTrigger } from '@/api/types'

export function triggerSignatureOf(t: { description?: string; item_keys?: string[]; signature?: string }) {
  if (t.signature) return t.signature
  const keys = Array.from(new Set((t.item_keys || []).map(k => String(k || '').trim()).filter(Boolean))).sort()
  return JSON.stringify([String(t.description || '').trim(), keys])
}

export function useBusinessHostCatalog(options: { isGroupNode: (n: BizNode) => boolean }) {
  const hostItemsCache = ref<Record<number, BizHostItem[]>>({})
  const hostItemsLoading = ref<Record<number, boolean>>({})
  const hostItemsError = ref<Record<number, string>>({})
  const hostTriggersCache = ref<Record<number, BizHostTrigger[]>>({})
  const hostTriggersLoading = ref<Record<number, boolean>>({})
  const hostTriggersError = ref<Record<number, string>>({})

  async function loadHostItems(hostId: number | null) {
    if (hostId == null || hostItemsCache.value[hostId] || hostItemsLoading.value[hostId]) return
    hostItemsError.value[hostId] = ''
    hostItemsLoading.value[hostId] = true
    try {
      hostItemsCache.value[hostId] = (await bizAPI.hostItems(hostId)) || []
    } catch {
      hostItemsError.value[hostId] = '监控项清单加载失败'
    } finally { hostItemsLoading.value[hostId] = false }
  }

  async function loadHostTriggers(hostId: number | null) {
    if (hostId == null || hostTriggersCache.value[hostId] || hostTriggersLoading.value[hostId]) return
    hostTriggersError.value[hostId] = ''
    hostTriggersLoading.value[hostId] = true
    try {
      hostTriggersCache.value[hostId] = (await bizAPI.hostTriggers(hostId)) || []
    } catch {
      hostTriggersError.value[hostId] = '触发器清单加载失败'
    } finally { hostTriggersLoading.value[hostId] = false }
  }

  function loadHostCatalog(hostId: number | null) {
    if (hostId == null) return
    void loadHostItems(hostId)
    void loadHostTriggers(hostId)
  }

  function retryHostItems(hostId: number | null) { void loadHostItems(hostId) }
  function retryHostTriggers(hostId: number | null) { void loadHostTriggers(hostId) }
  function hostItemsLoadingFor(hostId: number | null) { return hostId != null && !!hostItemsLoading.value[hostId] }
  function hostTriggersLoadingFor(hostId: number | null) { return hostId != null && !!hostTriggersLoading.value[hostId] }
  function hostItemsErrorFor(hostId: number | null) { return hostId != null ? (hostItemsError.value[hostId] || '') : '' }
  function hostTriggersErrorFor(hostId: number | null) { return hostId != null ? (hostTriggersError.value[hostId] || '') : '' }

  function hostItemList(hostId: number | null): BizHostItem[] {
    return hostId != null ? (hostItemsCache.value[hostId] || []) : []
  }

  function hostTriggerList(hostId: number | null): BizHostTrigger[] {
    return hostId != null ? (hostTriggersCache.value[hostId] || []) : []
  }

  function hostItemOptions(n: BizNode): BizHostItem[] {
    const out = hostItemList(n.host_id).map(it => ({ ...it }))
    for (const m of n.metrics || []) {
      if (!out.some(x => x.key_ === m.key_)) {
        out.push({ itemid: m.itemid, key_: m.key_, name: m.name || m.key_, units: m.unit || '', lastvalue: '' })
      }
    }
    return out
  }

  function triggerOptionKey(n: BizNode, t: BizNodeTrigger) {
    return options.isGroupNode(n) ? triggerSignatureOf(t) : t.triggerid
  }

  function selectedTriggerKeys(n: BizNode) {
    return (n.triggers || []).map(t => triggerOptionKey(n, t))
  }

  function hostTriggerOptions(n: BizNode): (BizNodeTrigger & { value?: string })[] {
    const out: (BizNodeTrigger & { value?: string })[] = []
    const seen = new Set<string>()
    const add = (t: BizNodeTrigger & { value?: string }) => {
      const key = triggerOptionKey(n, t)
      if (seen.has(key)) return
      seen.add(key)
      out.push(t)
    }
    for (const t of hostTriggerList(n.host_id)) {
      add({
        triggerid: t.triggerid,
        description: t.description,
        priority: t.priority,
        itemids: [...(t.itemids || [])],
        item_keys: [...(t.item_keys || [])],
        signature: triggerSignatureOf(t),
        value: t.value,
      })
    }
    for (const t of n.triggers || []) {
      add({
        ...t,
        itemids: [...(t.itemids || [])],
        item_keys: [...(t.item_keys || [])],
        signature: triggerSignatureOf(t),
      })
    }
    return out
  }

  return {
    hostItemsCache, hostItemsLoading, hostItemsError,
    hostTriggersCache, hostTriggersLoading, hostTriggersError,
    loadHostItems, loadHostTriggers, loadHostCatalog,
    retryHostItems, retryHostTriggers,
    hostItemsLoadingFor, hostTriggersLoadingFor, hostItemsErrorFor, hostTriggersErrorFor,
    hostItemList, hostTriggerList,
    triggerSignatureOf, triggerOptionKey, selectedTriggerKeys,
    hostItemOptions, hostTriggerOptions,
  }
}
