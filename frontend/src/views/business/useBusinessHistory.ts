import { computed, ref, watch, type Ref } from 'vue'
import type { BizAnnotation, BizChainDetail, BizEdge, BizNode, BizNodeState } from '@/api/types'
import { HISTORY_LIMIT } from './canvasGeometry'

export interface CanvasSnapshot {
  nodes: BizNode[]
  edges: BizEdge[]
  annotations: BizAnnotation[]
  rootIds: number[]
  name: string
  description: string
  critical: boolean
  sort_order: number
}

type HistoryOptions = {
  mode: Ref<'list' | 'canvas'>
  detail: Ref<BizChainDetail | null>
  nodes: Ref<BizNode[]>
  edges: Ref<BizEdge[]>
  annotations: Ref<BizAnnotation[]>
  rootIds: Ref<number[]>
  selectedNodes: Ref<number[]>
  selectedEdges: Ref<number[]>
  selectedAnnotationId: Ref<number | null>
  chainSelected: Ref<boolean>
  dirty: Ref<boolean>
  cloneNode: (n: BizNode) => BizNode
  cloneEdge: (e: BizEdge) => BizEdge
  cloneAnnotation: (a: BizAnnotation) => BizAnnotation
  isInteracting: () => boolean
  isServerNodeId: (id: number) => boolean
  isServerEdgeId: (id: number) => boolean
  nextTempId: () => number
}

/** 画布快照历史：防抖提交、撤销/重做与快照恢复 */
export function useBusinessHistory(options: HistoryOptions) {
  const {
    mode, detail, nodes, edges, annotations, rootIds,
    selectedNodes, selectedEdges, selectedAnnotationId, chainSelected,
    dirty, cloneNode, cloneEdge, cloneAnnotation, isInteracting,
    isServerNodeId, isServerEdgeId, nextTempId,
  } = options

  const history = ref<CanvasSnapshot[]>([])
  const historyIndex = ref(0)
  const canUndo = computed(() => historyIndex.value > 0)
  const canRedo = computed(() => historyIndex.value < history.value.length - 1)
  let historyTimer: ReturnType<typeof setTimeout> | null = null
  let lastHistoryKey = ''
  let lastHistoryAt = 0
  /** 节点被删除后快照里已没有实时状态，按节点 ID 缓存最近一次真实状态以便撤销恢复 */
  const statesById = new Map<number, BizNodeState>()

  function emptyState(): BizNodeState {
    return {
      base: 'unknown', final: 'unknown', blame_path: [], score: null,
      group_host_count: null, group_abnormal_hosts: [], group_unknown_hosts: [],
    }
  }

  function cloneState(st: BizNodeState): BizNodeState {
    return {
      ...st,
      blame_path: [...(st.blame_path || [])],
      group_abnormal_hosts: [...(st.group_abnormal_hosts || [])],
      group_unknown_hosts: [...(st.group_unknown_hosts || [])],
    }
  }

  function rememberLiveStates() {
    for (const n of nodes.value) {
      if (n.state) statesById.set(n.id, n.state)
    }
  }

  function takeSnapshot(): CanvasSnapshot {
    rememberLiveStates()
    return {
      // 实时状态不进入历史/脏判断，避免状态刷新产生无意义的撤销步骤
      nodes: nodes.value.map(n => ({ ...cloneNode(n), state: emptyState() })),
      edges: edges.value.map(cloneEdge),
      annotations: annotations.value.map(cloneAnnotation),
      rootIds: [...rootIds.value],
      name: detail.value?.name ?? '',
      description: detail.value?.description ?? '',
      critical: detail.value?.critical ?? false,
      sort_order: detail.value?.sort_order ?? 0,
    }
  }

  function resetHistoryEmpty() {
    if (historyTimer) { clearTimeout(historyTimer); historyTimer = null }
    statesById.clear()
    history.value = []
    historyIndex.value = 0
    lastHistoryKey = ''
    lastHistoryAt = 0
  }

  function resetHistory() {
    if (historyTimer) { clearTimeout(historyTimer); historyTimer = null }
    statesById.clear()
    history.value = [takeSnapshot()]
    historyIndex.value = 0
    lastHistoryKey = ''
    lastHistoryAt = 0
  }

  function commitHistory(key = '') {
    if (mode.value !== 'canvas' || !detail.value) return
    if (historyTimer) { clearTimeout(historyTimer); historyTimer = null }
    const snap = takeSnapshot()
    const serialized = JSON.stringify(snap)
    const top = history.value[historyIndex.value]
    if (top && JSON.stringify(top) === serialized) return
    const now = Date.now()
    if (key && key === lastHistoryKey && now - lastHistoryAt < 800 && historyIndex.value === history.value.length - 1) {
      history.value[historyIndex.value] = snap
      lastHistoryAt = now
      return
    }
    const next = history.value.slice(0, historyIndex.value + 1)
    next.push(snap)
    if (next.length > HISTORY_LIMIT) next.shift()
    history.value = next
    historyIndex.value = next.length - 1
    lastHistoryKey = key
    lastHistoryAt = now
  }

  function scheduleHistoryCommit(key = 'edit') {
    if (mode.value !== 'canvas' || !detail.value) return
    if (historyTimer) clearTimeout(historyTimer)
    historyTimer = setTimeout(() => {
      historyTimer = null
      commitHistory(key)
    }, 350)
  }

  function flushPendingHistory() {
    if (!historyTimer) return
    clearTimeout(historyTimer)
    historyTimer = null
    commitHistory()
  }

  function applySnapshot(snap: CanvasSnapshot) {
    rememberLiveStates()
    const liveStates = new Map(nodes.value.map(n => [n.id, n.state]))
    const nodeIdMap = new Map<number, number>()
    nodes.value = snap.nodes.map(n => {
      const cloned = cloneNode(n)
      // 历史快照里的正数 ID 若已不在当前服务端定义中（已删除/失效），恢复时改发临时 ID 重新创建
      if (cloned.id > 0 && !isServerNodeId(cloned.id)) {
        const temp = nextTempId()
        nodeIdMap.set(cloned.id, temp)
        cloned.id = temp
      }
      const live = liveStates.get(n.id) ?? statesById.get(n.id)
      if (live) {
        cloned.state = cloneState(live)
        statesById.set(cloned.id, cloned.state)
      }
      return cloned
    })
    const edgeIdMap = new Map<number, number>()
    edges.value = snap.edges.map(e => {
      const cloned = cloneEdge(e)
      if (cloned.id > 0 && !isServerEdgeId(cloned.id)) {
        const temp = nextTempId()
        edgeIdMap.set(cloned.id, temp)
        cloned.id = temp
      }
      cloned.source_id = nodeIdMap.get(cloned.source_id) ?? cloned.source_id
      cloned.target_id = nodeIdMap.get(cloned.target_id) ?? cloned.target_id
      return cloned
    })
    annotations.value = snap.annotations.map(cloneAnnotation)
    rootIds.value = snap.rootIds.map(id => nodeIdMap.get(id) ?? id)
    if (detail.value) {
      detail.value.name = snap.name
      detail.value.description = snap.description
      detail.value.critical = snap.critical
      detail.value.sort_order = snap.sort_order
    }
    selectedNodes.value = selectedNodes.value
      .map(id => nodeIdMap.get(id) ?? id)
      .filter(id => nodes.value.some(n => n.id === id))
    selectedEdges.value = selectedEdges.value
      .map(id => edgeIdMap.get(id) ?? id)
      .filter(id => edges.value.some(e => e.id === id))
    selectedAnnotationId.value = selectedAnnotationId.value != null && annotations.value.some(a => a.id === selectedAnnotationId.value)
      ? selectedAnnotationId.value : null
    chainSelected.value = chainSelected.value && !!detail.value
    dirty.value = true
  }

  /** 保存响应会把临时 ID 替换为服务端 ID，历史快照同步改号以保留撤销/重做能力 */
  function remapIds(nodeMap: Map<number, number>, edgeMap: Map<number, number>, annotationMap: Map<number, number>) {
    if (!nodeMap.size && !edgeMap.size && !annotationMap.size) return
    history.value = history.value.map(snap => ({
      ...snap,
      nodes: snap.nodes.map(n => ({ ...n, id: nodeMap.get(n.id) ?? n.id })),
      edges: snap.edges.map(e => ({
        ...e,
        id: edgeMap.get(e.id) ?? e.id,
        source_id: nodeMap.get(e.source_id) ?? e.source_id,
        target_id: nodeMap.get(e.target_id) ?? e.target_id,
      })),
      annotations: snap.annotations.map(a => ({ ...a, id: annotationMap.get(a.id) ?? a.id })),
      rootIds: snap.rootIds.map(id => nodeMap.get(id) ?? id),
    }))
    for (const [oldId, newId] of nodeMap) {
      if (oldId === newId) continue
      const state = statesById.get(oldId)
      if (state) {
        statesById.set(newId, state)
        statesById.delete(oldId)
      }
    }
  }

  function undo() {
    if (mode.value !== 'canvas' || !detail.value) return
    flushPendingHistory()
    if (!canUndo.value) return
    historyIndex.value--
    lastHistoryKey = ''
    applySnapshot(history.value[historyIndex.value])
  }

  function redo() {
    if (mode.value !== 'canvas' || !detail.value) return
    if (!canRedo.value) return
    historyIndex.value++
    lastHistoryKey = ''
    applySnapshot(history.value[historyIndex.value])
  }

  /** 抽屉内属性编辑与零散变更：防抖记录，连续输入合并为一步撤销 */
  watch(
    [nodes, edges, annotations, rootIds, () => detail.value?.name, () => detail.value?.description, () => detail.value?.critical, () => detail.value?.sort_order],
    () => {
      if (mode.value !== 'canvas' || !detail.value) return
      rememberLiveStates()
      if (isInteracting()) return
      scheduleHistoryCommit('edit')
    },
    { deep: true },
  )

  return {
    canUndo,
    canRedo,
    resetHistoryEmpty,
    resetHistory,
    commitHistory,
    scheduleHistoryCommit,
    flushPendingHistory,
    remapIds,
    undo,
    redo,
  }
}
