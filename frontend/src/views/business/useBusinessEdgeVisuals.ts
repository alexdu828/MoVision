import { computed, type Ref } from 'vue'
import type { BizEdge, BizChainStatus, BizEdgeEndpoint } from '@/api/types'
import type { EdgeGeometry } from './edgeGeometry'
import { EDGE_ANIMATION_LIMIT } from './canvasGeometry'

export type EdgeEndpointSide = 'source' | 'target'

type EdgeVisualOptions = {
  edges: Ref<BizEdge[]>
  chainStatus: Ref<BizChainStatus>
  edgeEndpoints: (e: BizEdge) => EdgeGeometry | null
  isEdgeSelected: (e: BizEdge) => boolean
  nodeName: (id: number) => string
}

const RAINBOW_STOPS = [
  { offset: '0%', color: 'var(--c-blue)' },
  { offset: '25%', color: 'var(--c-purple)' },
  { offset: '50%', color: 'var(--c-danger)' },
  { offset: '75%', color: 'var(--c-warning)' },
  { offset: '100%', color: 'var(--c-ok)' },
]

const EDGE_ENDPOINT_SIDES: readonly EdgeEndpointSide[] = ['source', 'target']
const EDGE_ENDPOINT_KINDS: readonly BizEdgeEndpoint[] = ['hollow-circle', 'solid-circle', 'arrow', 'none']

/** 边样式、端点、彩虹渐变与故障路径高亮；输入均为画布状态 ref 或纯查询函数 */
export function useBusinessEdgeVisuals(options: EdgeVisualOptions) {
  const { edges, chainStatus, edgeEndpoints, isEdgeSelected, nodeName } = options

  /** 故障传播路径：chainStatus.blame_path = [短板根节点, ..., 根因节点]，连续节点对对应 source -> target 边 */
  const faultPathEdgeIds = computed(() => {
    const path = chainStatus.value.blame_path || []
    const ids = new Set<number>()
    if (path.length < 2) return ids
    for (const e of edges.value) {
      for (let i = 0; i + 1 < path.length; i++) {
        if (e.source_id === path[i] && e.target_id === path[i + 1]) { ids.add(e.id); break }
      }
    }
    return ids
  })

  function isFaultPathEdge(e: BizEdge) {
    return faultPathEdgeIds.value.has(e.id)
  }

  function edgeTitle(e: BizEdge) {
    const strength = e.strength === 'weak' ? '弱依赖' : '强依赖'
    const fault = isFaultPathEdge(e) ? ' · 故障传播路径' : ''
    return `${nodeName(e.source_id)} → 依赖 → ${nodeName(e.target_id)} · ${strength}${fault}`
  }

  function edgeRainbowGradientId(e: BizEdge) {
    return `biz-edge-rainbow-${e.id < 0 ? `tmp-${Math.abs(e.id)}` : `id-${e.id}`}`
  }

  /** 彩虹边渐变：按端点世界坐标线性铺色，水平/垂直边都不退化 */
  const rainbowEdgeGradients = computed(() =>
    edges.value
      .filter(e => e.style?.rainbow)
      .map(e => {
        const ep = edgeEndpoints(e)
        if (!ep) return null
        let x2 = ep.x2
        let y2 = ep.y2
        if (Math.hypot(x2 - ep.x1, y2 - ep.y1) < 0.01) x2 = ep.x1 + 1
        return { id: edgeRainbowGradientId(e), x1: ep.x1, y1: ep.y1, x2, y2 }
      })
      .filter((g): g is { id: string; x1: number; y1: number; x2: number; y2: number } => g !== null)
  )

  /** 实际虚线模式：选中/故障路径强制实线覆盖 */
  function edgeDashPattern(e: BizEdge) {
    if (isEdgeSelected(e) || isFaultPathEdge(e)) return null
    const dash = e.style?.dash
    if (dash === 'solid') return null
    if (dash === 'dashed') return '6 4'
    if (dash === 'dotted') return '0.1 5'
    if (dash === 'dashdot') return '10 4 2 4'
    return e.strength === 'weak' ? '5 4' : null
  }

  /** 边内联视觉优先级：选中态 > 故障传播路径 > 彩虹/自定义样式 > 语义默认 */
  function edgeVisual(e: BizEdge): Record<string, string> {
    const st = e.style || {}
    const sel = isEdgeSelected(e)
    const fault = isFaultPathEdge(e)
    const weak = e.strength === 'weak'
    let stroke: string
    let width: number
    if (sel) {
      stroke = 'var(--c-blue)'
      width = 2.4
    } else if (fault) {
      stroke = 'var(--c-danger)'
      width = 2.4
    } else {
      stroke = st.rainbow ? `url(#${edgeRainbowGradientId(e)})` : (st.color || (weak ? 'var(--c-text-muted)' : 'var(--c-text-sub)'))
      width = st.width ?? 1.6
    }
    const dash = edgeDashPattern(e)
    const out: Record<string, string> = {
      stroke,
      strokeWidth: String(width),
      // 内联显式写 none：覆盖 .weak class 的 dasharray，保证「实线」与高优先级路径生效
      strokeDasharray: dash ?? 'none',
    }
    if (dash) {
      const period = dash.split(' ').reduce((sum, part) => sum + Number(part), 0)
      out['--edge-dash-period'] = String(period)
    }
    if (st.dash === 'dotted' && !sel && !fault) out.strokeLinecap = 'round'
    return out
  }

  const edgeAnimationEnabled = computed(() => edges.value.length <= EDGE_ANIMATION_LIMIT)

  /** 所有边默认流动，超过 200 条边关闭动画；减少动态偏好由 CSS 隐藏/停用 */
  function showEdgeFlow(_e: BizEdge) {
    return edgeAnimationEnabled.value
  }

  /** 虚线/点线/点划线底边同步行进；选中/故障实线不参与 */
  function showEdgeDashFlow(e: BizEdge) {
    return edgeAnimationEnabled.value && !!edgeDashPattern(e)
  }

  /** 边流动动效：选中蓝、故障红、彩虹白、自定义色跟随；保留弱依赖更慢语义 */
  function edgeFlowStyle(e: BizEdge): Record<string, string> {
    const sel = isEdgeSelected(e)
    const fault = isFaultPathEdge(e) && !sel
    const weak = e.strength === 'weak'
    const st = e.style || {}
    let stroke = 'var(--c-blue)'
    if (fault) stroke = 'var(--c-danger)'
    else if (!sel) {
      if (st.rainbow) stroke = 'rgba(255,255,255,0.9)'
      else if (st.color) stroke = st.color
    }
    const duration = sel ? '1.4s' : fault ? '1.1s' : weak ? '2.6s' : '1.8s'
    return { stroke, animationDuration: duration }
  }

  /** 自定义色箭头 marker：去重索引，与 defs 中 biz-arrow-c{i} 对应；彩虹边不占用自定义色 */
  const customArrowColors = computed(() =>
    [...new Set(edges.value
      .filter(e => !e.style?.rainbow)
      .map(e => e.style?.color)
      .filter((c): c is string => !!c))])

  /** 边端点样式：未配置或非法值回退默认空心圆点（两端一致） */
  function edgeEndpointKind(e: BizEdge, side: EdgeEndpointSide): BizEdgeEndpoint {
    const v = side === 'source' ? e.style?.source_endpoint : e.style?.target_endpoint
    return v && EDGE_ENDPOINT_KINDS.includes(v) ? v : 'hollow-circle'
  }

  function edgeIsCircleEndpoint(e: BizEdge, side: EdgeEndpointSide) {
    const kind = edgeEndpointKind(e, side)
    return kind === 'hollow-circle' || kind === 'solid-circle'
  }

  /** 箭头端点沿用原语义色 marker；空心/实心圆点直接画在路径端点下方 */
  function edgeMarker(e: BizEdge, side: EdgeEndpointSide) {
    return edgeEndpointKind(e, side) === 'arrow' ? edgeArrow(e) : undefined
  }

  function edgeEndpointVisual(e: BizEdge, side: EdgeEndpointSide): Record<string, string> {
    const st = e.style || {}
    const sel = isEdgeSelected(e)
    const fault = isFaultPathEdge(e)
    let color: string
    if (sel) color = 'var(--c-blue)'
    else if (fault) color = 'var(--c-danger)'
    else if (st.rainbow) color = `url(#${edgeRainbowGradientId(e)})`
    else color = st.color || (e.strength === 'weak' ? 'var(--c-text-muted)' : 'var(--c-text-sub)')
    if (edgeEndpointKind(e, side) === 'hollow-circle') {
      return { fill: 'var(--c-canvas-bg)', stroke: color, strokeWidth: sel || fault ? '2' : '1.6' }
    }
    return { fill: color, stroke: 'none' }
  }

  function edgeArrow(e: BizEdge) {
    if (isEdgeSelected(e)) return 'url(#biz-arrow-active)'
    if (isFaultPathEdge(e)) return 'url(#biz-arrow-fault)'
    if (e.style?.rainbow) return 'url(#biz-arrow-rainbow)'
    const c = e.style?.color
    if (c) {
      const i = customArrowColors.value.indexOf(c)
      if (i >= 0) return `url(#biz-arrow-c${i})`
    }
    return e.strength === 'weak' ? 'url(#biz-arrow-weak)' : 'url(#biz-arrow)'
  }

  return {
    faultPathEdgeIds,
    isFaultPathEdge,
    edgeTitle,
    RAINBOW_STOPS,
    edgeRainbowGradientId,
    rainbowEdgeGradients,
    edgeDashPattern,
    edgeVisual,
    edgeAnimationEnabled,
    showEdgeFlow,
    showEdgeDashFlow,
    edgeFlowStyle,
    customArrowColors,
    EDGE_ENDPOINT_SIDES,
    edgeEndpointKind,
    edgeIsCircleEndpoint,
    edgeMarker,
    edgeEndpointVisual,
    edgeArrow,
  }
}
