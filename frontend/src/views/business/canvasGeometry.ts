import type {
  BizAnnotation,
  BizAnnotationAlign,
  BizAnnotationColor,
  BizAnnotationType,
  BizEdgeEndpoint,
  BizEdgeSide,
  BizNode,
  BizSeverity,
} from '@/api/types'

export const NODE_W = 160
export const NODE_H = 64
export const NODE_MIN_W = 80
export const NODE_MIN_H = 48
export const NODE_MAX_W = 600
export const NODE_MAX_H = 320
export const NODE_ICON_X = 10
export const EDGE_ENDPOINT_OPTIONS: { value: BizEdgeEndpoint; label: string }[] = [
  { value: 'hollow-circle', label: '空心圆点' },
  { value: 'solid-circle', label: '实心圆点' },
  { value: 'arrow', label: '箭头' },
  { value: 'none', label: '无' },
]
export const ANNOTATION_PAD = 10
export const ANNOTATION_MAX_W = 1200
export const ANNOTATION_MAX_H = 800
export const ANNOTATION_COLORS: { key: BizAnnotationColor; label: string; color: string; soft: string }[] = [
  { key: 'blue', label: '蓝色', color: 'var(--c-blue)', soft: 'var(--c-blue-soft)' },
  { key: 'amber', label: '黄色', color: 'var(--c-warning)', soft: 'var(--c-warn-soft)' },
  { key: 'green', label: '绿色', color: 'var(--c-ok)', soft: 'var(--c-ok-soft)' },
  { key: 'gray', label: '灰色', color: 'var(--c-text-muted)', soft: 'var(--c-soft-bg)' },
  { key: 'red', label: '红色', color: 'var(--c-danger)', soft: 'var(--c-danger-soft)' },
  { key: 'purple', label: '紫色', color: 'var(--c-purple)', soft: 'var(--c-purple-soft)' },
]
const ANNOTATION_COLOR_MAP = new Map(ANNOTATION_COLORS.map(c => [c.key, c]))
const ANNOTATION_TYPE_LABELS: Record<BizAnnotationType, string> = {
  note: '注释框', frame: '分组框', text: '文本标签', divider: '分隔线',
}
export const ANNOTATION_DEFAULTS: Record<BizAnnotationType, { width: number; height: number; title: string; text: string }> = {
  note: { width: 240, height: 130, title: '注释', text: '' },
  frame: { width: 360, height: 240, title: '分组标题', text: '' },
  text: { width: 200, height: 40, title: '', text: '文本标签' },
  divider: { width: 240, height: 16, title: '', text: '' },
}
export const ANNOTATION_MIN_DIM: Record<BizAnnotationType, { width: number; height: number }> = {
  note: { width: 120, height: 60 },
  frame: { width: 160, height: 80 },
  text: { width: 60, height: 24 },
  divider: { width: 40, height: 12 },
}
export const RESIZE_CORNERS = [
  { key: 'nw', fx: 0, fy: 0, cursor: 'nwse-resize' },
  { key: 'ne', fx: 1, fy: 0, cursor: 'nesw-resize' },
  { key: 'sw', fx: 0, fy: 1, cursor: 'nesw-resize' },
  { key: 'se', fx: 1, fy: 1, cursor: 'nwse-resize' },
] as const
export type ResizeCorner = typeof RESIZE_CORNERS[number]['key']

/** 内置预设图标（24x24 线性 SVG，节点存 preset:<key>） */
export const ICON_PRESETS: { key: string; label: string; paths: string[] }[] = [
  { key: 'server', label: '服务器', paths: ['M4 5h16v6H4z', 'M4 13h16v6H4z', 'M8 8h.01', 'M8 16h.01'] },
  { key: 'database', label: '数据库', paths: ['M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z', 'M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6', 'M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6'] },
  { key: 'cache', label: '缓存', paths: ['M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z', 'M4 7.5l8 4.5 8-4.5', 'M12 12v9'] },
  { key: 'web', label: 'Web', paths: ['M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z', 'M3 12h18', 'M12 3c2.5 2.5 4 5.6 4 9s-1.5 6.5-4 9c-2.5-2.5-4-5.6-4-9s1.5-6.5 4-9z'] },
  { key: 'api', label: 'API', paths: ['M8 4L3 12l5 8', 'M16 4l5 8-5 8', 'M13.5 5l-3 14'] },
  { key: 'queue', label: '队列', paths: ['M4 5h4v4H4z', 'M10 5h4v4h-4z', 'M16 5h4v4h-4z', 'M4 15h4v4H4z', 'M10 15h4v4h-4z', 'M16 15h4v4h-4z', 'M8 7h2', 'M14 7h2', 'M6 9v6', 'M12 9v6', 'M18 9v6'] },
  { key: 'storage', label: '存储', paths: ['M3 6h18v5H3z', 'M3 13h18v5H3z', 'M6 8.5h.01', 'M6 15.5h.01', 'M12 8.5h5', 'M12 15.5h5'] },
  { key: 'network', label: '网络', paths: ['M12 3a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z', 'M5 16a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z', 'M19 16a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z', 'M12 8v4', 'M12 12L6.5 16', 'M12 12l5.5 4'] },
  { key: 'monitor', label: '监控', paths: ['M3 12h4l2-6 4 12 2-6h6'] },
  { key: 'auth', label: '认证', paths: ['M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3z', 'M9 12l2 2 4-4'] },
  { key: 'worker', label: '任务', paths: ['M5 8h14v11H5z', 'M9 8V6a3 3 0 0 1 6 0v2', 'M9 12h6', 'M9 15h4'] },
  { key: 'cloud', label: '云', paths: ['M7 18h10a4 4 0 0 0 .5-8 6 6 0 0 0-11.5 1.5A3.5 3.5 0 0 0 7 18z'] },
  { key: 'gateway', label: '网关', paths: ['M4 7h16v10H4z', 'M8 12h8', 'M12 9v6'] },
  { key: 'alert', label: '告警', paths: ['M12 4l9 16H3L12 4z', 'M12 10v4', 'M12 17h.01'] },
]
export const ICON_PRESET_MAP = new Map(ICON_PRESETS.map(p => [p.key, p]))
export const GRID = 20
export const MIN_SCALE = 0.25
export const MAX_SCALE = 2.5
export const DRAWER_MAX_W = 420
export const EDGE_ANIMATION_LIMIT = 200
export const HISTORY_LIMIT = 50
export const MINIMAP_W = 180
export const MINIMAP_H = 110

/** 四边连接点：手柄位置（节点局部坐标）与外法线（曲线控制点/箭头朝向用） */
export const SIDES = ['top', 'right', 'bottom', 'left'] as const
export type Side = BizEdgeSide
export const SIDE_N: Record<Side, [number, number]> = { top: [0, -1], right: [1, 0], bottom: [0, 1], left: [-1, 0] }

export function nodeW(n: BizNode) { return n.width || NODE_W }
export function nodeH(n: BizNode) { return n.height || NODE_H }
export function nodeNameY(n: BizNode) { return Math.max(20, Math.round(nodeH(n) / 2 - 7)) }
export function nodeSubY(n: BizNode) { return nodeNameY(n) + 21 }
export function nodeIconY(n: BizNode) { return Math.max(6, nodeNameY(n) - 15) }
export function nodeDotY(n: BizNode) { return n.icon ? nodeIconY(n) + 2 : nodeNameY(n) - 4 }
export function portLocal(n: BizNode, sd: Side) {
  const w = nodeW(n)
  const h = nodeH(n)
  if (sd === 'top') return { x: w / 2, y: 0 }
  if (sd === 'right') return { x: w, y: h / 2 }
  if (sd === 'bottom') return { x: w / 2, y: h }
  return { x: 0, y: h / 2 }
}
export function portPoint(n: BizNode, sd: Side) {
  const p = portLocal(n, sd)
  return { x: n.pos_x + p.x, y: n.pos_y + p.y }
}
export function isSide(v: unknown): v is Side {
  return v === 'top' || v === 'right' || v === 'bottom' || v === 'left'
}
/** 未显式指定边时的自动选边：取中心偏移主导轴（兼容存量边，随节点拖动自适应） */
export function autoSides(s: BizNode, t: BizNode): [Side, Side] {
  const dx = (t.pos_x + nodeW(t) / 2) - (s.pos_x + nodeW(s) / 2)
  const dy = (t.pos_y + nodeH(t) / 2) - (s.pos_y + nodeH(s) / 2)
  if (Math.abs(dx) >= Math.abs(dy)) return dx >= 0 ? ['right', 'left'] : ['left', 'right']
  return dy >= 0 ? ['bottom', 'top'] : ['top', 'bottom']
}

export const PRIORITY_TEXT: Record<number, string> = {
  0: '未分类', 1: '信息', 2: '警告', 3: '一般严重', 4: '严重', 5: '灾难',
}
export function priorityLabel(p: number) { return PRIORITY_TEXT[p] || '未分类' }
export function priorityTagType(p: number): 'info' | 'warning' | 'danger' {
  if (p >= 4) return 'danger'
  if (p >= 2) return 'warning'
  return 'info'
}
export const SEV_TEXT: Record<BizSeverity, string> = {
  healthy: '健康', warning: '告警', error: '错误', critical: '严重', unknown: '未知',
}

export function sevText(s: BizSeverity) { return SEV_TEXT[s] || s }
export function sevColor(s: BizSeverity) {
  if (s === 'healthy') return 'var(--c-ok)'
  if (s === 'warning') return 'var(--c-warning)'
  if (s === 'error' || s === 'critical') return 'var(--c-danger)'
  return 'var(--c-text-muted)'
}
/* 文字变体：节点分数文本在 --c-card 底上需 AA（指示点/描边保持亮语义色，OD「黄只用于指示件」） */
export function sevTextColor(s: BizSeverity) {
  if (s === 'healthy') return 'var(--c-ok-deep)'
  if (s === 'warning') return 'var(--c-warning-text)'
  if (s === 'error' || s === 'critical') return 'var(--c-danger)'
  return 'var(--c-text-muted)'
}

/** 文本显示宽度：ASCII 按 1、中文/全角按 2，用于按实际宽度截断节点文本 */
export function charUnits(ch: string) {
  const cp = ch.codePointAt(0) || 0
  return cp > 0xff ? 2 : 1
}
export function textUnits(s: string) {
  let n = 0
  for (const ch of s) n += charUnits(ch)
  return n
}
export function fitWidth(s: string, maxUnits: number) {
  if (maxUnits <= 0) return ''
  if (textUnits(s) <= maxUnits) return s
  let units = 0
  let out = ''
  const limit = maxUnits - charUnits('…')
  for (const ch of s) {
    const w = charUnits(ch)
    if (units + w > limit) break
    units += w
    out += ch
  }
  return out + '…'
}

export function wrapUnits(text: string, maxUnits: number, maxLines: number) {
  const source = (text || '').split(/\r?\n/)
  const lines: string[] = []
  for (const para of source) {
    if (!para) { lines.push(''); continue }
    let line = ''
    let units = 0
    for (const ch of para) {
      const w = charUnits(ch)
      if (units + w > maxUnits && line) {
        lines.push(line)
        line = ''
        units = 0
      }
      line += ch
      units += w
    }
    if (line) lines.push(line)
  }
  if (lines.length <= maxLines) return lines
  const out = lines.slice(0, maxLines)
  const last = out[maxLines - 1] || ''
  out[maxLines - 1] = fitWidth(last + '…', maxUnits)
  return out
}

export function annotationMinW(a: BizAnnotation) { return ANNOTATION_MIN_DIM[a.type]?.width || 20 }
export function annotationMinH(a: BizAnnotation) { return ANNOTATION_MIN_DIM[a.type]?.height || 12 }
export function annotationColorMeta(a: BizAnnotation) {
  return ANNOTATION_COLOR_MAP.get(a.color) || ANNOTATION_COLORS[0]
}
export function annotationTypeLabel(type: BizAnnotationType) {
  return ANNOTATION_TYPE_LABELS[type] || '注释组件'
}
export function annotationUnitBox(a: BizAnnotation) {
  return { minW: annotationMinW(a), minH: annotationMinH(a), maxW: ANNOTATION_MAX_W, maxH: ANNOTATION_MAX_H }
}
export function annotationLabel(a: BizAnnotation) {
  const label = annotationTypeLabel(a.type)
  const text = (a.title || a.text || '').trim()
  return text ? `${label}：${text}` : label
}
export function annotationClipPathId(a: BizAnnotation) {
  return `biz-ann-clip-${a.id < 0 ? 'tmp' : 'id'}-${Math.abs(a.id)}`
}
export function annotationClipUrl(a: BizAnnotation) {
  return `url(#${annotationClipPathId(a)})`
}
export function annotationTextUnits(a: BizAnnotation, fontSize: number) {
  const usable = Math.max(20, a.width - ANNOTATION_PAD * 2)
  return Math.max(2, Math.floor(usable / (fontSize * 0.56)))
}
export function annotationTitleLines(a: BizAnnotation) {
  if (!a.title) return []
  const font = a.font_size + 1
  const maxLines = a.type === 'frame' ? 1 : 2
  return wrapUnits(a.title, annotationTextUnits(a, font), maxLines)
}
export function annotationBodyLines(a: BizAnnotation) {
  if (!a.text) return []
  const font = a.font_size
  const titleCount = annotationTitleLines(a).length
  const lineH = Math.round(font * 1.45)
  const usableH = Math.max(lineH, a.height - ANNOTATION_PAD * 2 - (titleCount ? titleCount * lineH + 6 : 0))
  const maxLines = Math.max(1, Math.floor(usableH / lineH))
  return wrapUnits(a.text, annotationTextUnits(a, font), maxLines)
}
export function annotationTitleY(a: BizAnnotation) {
  return ANNOTATION_PAD + a.font_size + 1
}
export function annotationTitleLineHeight(a: BizAnnotation) {
  return Math.round((a.font_size + 1) * 1.45) + 1
}
export function annotationBodyY(a: BizAnnotation) {
  const titles = annotationTitleLines(a).length
  const lineH = Math.round(a.font_size * 1.45)
  return titles
    ? annotationTitleY(a) + titles * annotationTitleLineHeight(a) + 4
    : annotationTitleY(a) + a.font_size - lineH + 2
}
export function annotationLineHeight(a: BizAnnotation) {
  return Math.round(a.font_size * 1.45)
}
export function annotationBodyStartY(a: BizAnnotation) {
  return a.type === 'text' ? ANNOTATION_PAD + a.font_size : annotationBodyY(a)
}
export function annotationTextAnchor(a: BizAnnotation) {
  if (a.type === 'frame') return 'start'
  return a.align === 'center' ? 'middle' : a.align === 'right' ? 'end' : 'start'
}
export function annotationTextX(a: BizAnnotation) {
  if (a.type === 'frame') return ANNOTATION_PAD
  if (a.align === 'center') return a.width / 2
  if (a.align === 'right') return a.width - ANNOTATION_PAD
  return ANNOTATION_PAD
}
/** 通用角点缩放：保持对角点不动，支持网格吸附与 Shift 等比。 */
export function resizeBox(orig: { x: number; y: number; width: number; height: number },
  corner: ResizeCorner, dx: number, dy: number,
  minW: number, minH: number, maxW: number, maxH: number,
  snap: boolean, keepAspect: boolean) {
  const snapValue = (v: number) => snap ? Math.round(v / GRID) * GRID : v
  let left = orig.x
  let top = orig.y
  let right = orig.x + orig.width
  let bottom = orig.y + orig.height
  if (corner.includes('e')) right = snapValue(orig.x + orig.width + dx)
  else left = snapValue(orig.x + dx)
  if (corner.includes('s')) bottom = snapValue(orig.y + orig.height + dy)
  else top = snapValue(orig.y + dy)
  left = Math.max(0, left)
  top = Math.max(0, top)
  let width = Math.max(minW, right - left)
  let height = Math.max(minH, bottom - top)
  if (keepAspect && orig.width > 0 && orig.height > 0) {
    const aspect = orig.width / orig.height
    if (width / height > aspect) height = width / aspect
    else width = height * aspect
  }
  width = Math.min(maxW, width)
  height = Math.min(maxH, height)
  if (corner.includes('w')) left = right - width
  else right = left + width
  if (corner.includes('n')) top = bottom - height
  else bottom = top + height
  if (left < 0) { left = 0; width = Math.min(maxW, right - left) }
  if (top < 0) { top = 0; height = Math.min(maxH, bottom - top) }
  return { x: Math.round(left), y: Math.round(top), width: Math.round(width), height: Math.round(height) }
}
