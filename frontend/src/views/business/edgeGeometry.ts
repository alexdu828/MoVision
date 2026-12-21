import type { BizEdge, BizEdgeShape, BizNode } from '@/api/types'
import { SIDE_N, autoSides, isSide, portPoint, type Side } from './canvasGeometry'

/** 边端点坐标与端口外法线 */
export type EdgeGeometry = {
  sx: number; sy: number; tx: number; ty: number
  x1: number; y1: number; x2: number; y2: number
  nx1: number; ny1: number; nx2: number; ny2: number
}
export type EdgePathPoint = { x: number; y: number }

export function effectiveSides(e: BizEdge, s: BizNode, t: BizNode): [Side, Side] {
  const dx = t.pos_x - s.pos_x
  const dy = t.pos_y - s.pos_y
  const [aS, aT] = autoSides(s, t)
  const pick = (stored: string | null | undefined, auto: Side, sign: 1 | -1): Side => {
    if (!isSide(stored)) return auto
    const [nx, ny] = SIDE_N[stored]
    return (nx * dx + ny * dy) * sign > 0 ? stored : auto
  }
  return [pick(e.source_side, aS, 1), pick(e.target_side, aT, -1)]
}

export function edgeGeometry(e: BizEdge, s: BizNode, t: BizNode): EdgeGeometry {
  const [ss, ts] = effectiveSides(e, s, t)
  const p1 = portPoint(s, ss)
  const p2 = portPoint(t, ts)
  const [tnx, tny] = SIDE_N[ts]
  return {
    sx: p1.x, sy: p1.y, tx: p2.x, ty: p2.y,
    x1: p1.x, y1: p1.y, nx1: SIDE_N[ss][0], ny1: SIDE_N[ss][1],
    x2: p2.x + tnx * 2, y2: p2.y + tny * 2, nx2: tnx, ny2: tny,
  }
}

/** 自然曲线：切线交汇点作圆滑转角；平行端口按距离/间距收敛手柄，近距节点不过冲打结 */
export function edgeCurvePath(ep: EdgeGeometry) {
  const dx = ep.x2 - ep.x1
  const dy = ep.y2 - ep.y1
  const dist = Math.hypot(dx, dy) || 1
  const base = Math.min(120, dist * 0.35)
  let h1 = base
  let h2 = base
  const det = ep.nx1 * (-ep.ny2) - ep.ny1 * (-ep.nx2)
  if (Math.abs(det) > 1e-6) {
    const t = (dx * (-ep.ny2) - dy * (-ep.nx2)) / det
    const s = (ep.nx1 * dy - ep.ny1 * dx) / det
    if (t > 0 && s > 0) {
      h1 = Math.min(120, t * 2 / 3)
      h2 = Math.min(120, s * 2 / 3)
    }
  } else if (ep.nx1 * ep.nx2 + ep.ny1 * ep.ny2 < -0.5) {
    const sep1 = dx * ep.nx1 + dy * ep.ny1
    const sep2 = -dx * ep.nx2 - dy * ep.ny2
    h1 = Math.max(0, Math.min(base, sep1 * 0.5))
    h2 = Math.max(0, Math.min(base, sep2 * 0.5))
  }
  const c1 = { x: ep.x1 + ep.nx1 * h1, y: ep.y1 + ep.ny1 * h1 }
  const c2 = { x: ep.x2 + ep.nx2 * h2, y: ep.y2 + ep.ny2 * h2 }
  return `M ${edgePathPoint({ x: ep.x1, y: ep.y1 })} C ${edgePathPoint(c1)}, ${edgePathPoint(c2)}, ${edgePathPoint({ x: ep.x2, y: ep.y2 })}`
}

export function edgePathPoint(p: EdgePathPoint) {
  return `${Math.round(p.x * 100) / 100} ${Math.round(p.y * 100) / 100}`
}

export function dedupePathPoints(points: EdgePathPoint[]) {
  const out: EdgePathPoint[] = []
  for (const p of points) {
    const last = out[out.length - 1]
    if (!last || Math.abs(last.x - p.x) > 0.01 || Math.abs(last.y - p.y) > 0.01) out.push(p)
  }
  return out
}

/** 合并正交折线中同向共线的中间点；反向折返必须保留，避免路径穿回端口 */
export function simplifyOrthoPoints(points: EdgePathPoint[]) {
  const out: EdgePathPoint[] = []
  for (const p of dedupePathPoints(points)) {
    while (out.length >= 2) {
      const a = out[out.length - 2]
      const b = out[out.length - 1]
      const cross = (b.x - a.x) * (p.y - b.y) - (b.y - a.y) * (p.x - b.x)
      const dot = (b.x - a.x) * (p.x - b.x) + (b.y - a.y) * (p.y - b.y)
      if (Math.abs(cross) < 0.01 && dot >= 0) out.pop()
      else break
    }
    out.push(p)
  }
  return out
}

/** 正交路由：先沿源端口外法线出线，最后沿目标端口外法线反向入线 */
export function edgeOrthoPoints(ep: EdgeGeometry) {
  const start: EdgePathPoint = { x: ep.x1, y: ep.y1 }
  const end: EdgePathPoint = { x: ep.x2, y: ep.y2 }
  const dist = Math.hypot(ep.x2 - ep.x1, ep.y2 - ep.y1)
  const stub = Math.min(24, Math.max(10, dist * 0.25))
  const sStub: EdgePathPoint = { x: ep.x1 + ep.nx1 * stub, y: ep.y1 + ep.ny1 * stub }
  const tStub: EdgePathPoint = { x: ep.x2 + ep.nx2 * stub, y: ep.y2 + ep.ny2 * stub }
  const n1Horizontal = Math.abs(ep.nx1) > 0.5
  const n2Horizontal = Math.abs(ep.nx2) > 0.5
  let middle: EdgePathPoint[]
  if (n1Horizontal && n2Horizontal) {
    if (Math.abs(sStub.y - tStub.y) < 0.01) {
      middle = [sStub, tStub]
    } else {
      const midY = (sStub.y + tStub.y) / 2
      middle = [sStub, { x: sStub.x, y: midY }, { x: tStub.x, y: midY }, tStub]
    }
  } else if (!n1Horizontal && !n2Horizontal) {
    if (Math.abs(sStub.x - tStub.x) < 0.01) {
      middle = [sStub, tStub]
    } else {
      const midX = (sStub.x + tStub.x) / 2
      middle = [sStub, { x: midX, y: sStub.y }, { x: midX, y: tStub.y }, tStub]
    }
  } else if (n1Horizontal) {
    middle = [sStub, { x: tStub.x, y: sStub.y }, tStub]
  } else {
    middle = [sStub, { x: sStub.x, y: tStub.y }, tStub]
  }
  return simplifyOrthoPoints([start, ...middle, end])
}

export function edgeOrthoPath(points: EdgePathPoint[]) {
  return points.map((p, i) => `${i === 0 ? 'M' : 'L'} ${edgePathPoint(p)}`).join(' ')
}

/** 圆角正交折线：在直角拐点用二次贝塞尔小圆角过渡 */
export function edgeRoundedPath(points: EdgePathPoint[]) {
  if (points.length < 3) return edgeOrthoPath(points)
  const parts: string[] = [`M ${edgePathPoint(points[0])}`]
  for (let i = 1; i < points.length - 1; i++) {
    const prev = points[i - 1]
    const cur = points[i]
    const next = points[i + 1]
    const dPrev = Math.hypot(cur.x - prev.x, cur.y - prev.y)
    const dNext = Math.hypot(next.x - cur.x, next.y - cur.y)
    const radius = Math.min(12, dPrev / 2, dNext / 2)
    if (radius < 0.5) {
      parts.push(`L ${edgePathPoint(cur)}`)
      continue
    }
    const before = {
      x: cur.x + (prev.x - cur.x) * radius / dPrev,
      y: cur.y + (prev.y - cur.y) * radius / dPrev,
    }
    const after = {
      x: cur.x + (next.x - cur.x) * radius / dNext,
      y: cur.y + (next.y - cur.y) * radius / dNext,
    }
    parts.push(`L ${edgePathPoint(before)}`, `Q ${edgePathPoint(cur)} ${edgePathPoint(after)}`)
  }
  parts.push(`L ${edgePathPoint(points[points.length - 1])}`)
  return parts.join(' ')
}

/** 弧线：优先取两侧端口外法线射线交汇点作二次控制点；平行/交点不可用时按弦法向鼓起 */
export function edgeArcPath(ep: EdgeGeometry) {
  const dx = ep.x2 - ep.x1
  const dy = ep.y2 - ep.y1
  const dist = Math.hypot(dx, dy) || 1
  const det = ep.nx1 * (-ep.ny2) - ep.ny1 * (-ep.nx2)
  let ctrl: EdgePathPoint | null = null
  if (Math.abs(det) > 1e-6) {
    const t = (dx * (-ep.ny2) - dy * (-ep.nx2)) / det
    const s = (ep.nx1 * dy - ep.ny1 * dx) / det
    if (t > 0 && s > 0 && t <= 180 && s <= 180) {
      ctrl = { x: ep.x1 + ep.nx1 * t, y: ep.y1 + ep.ny1 * t }
    }
  }
  if (!ctrl) {
    const bend = Math.min(90, Math.max(20, dist * 0.28))
    const px = -dy / dist
    const py = dx / dist
    const cross = ep.nx1 * ep.ny2 - ep.ny1 * ep.nx2
    const sign = cross < 0 ? -1 : 1
    ctrl = { x: (ep.x1 + ep.x2) / 2 + px * bend * sign, y: (ep.y1 + ep.y2) / 2 + py * bend * sign }
  }
  return `M ${edgePathPoint({ x: ep.x1, y: ep.y1 })} Q ${edgePathPoint(ctrl)} ${edgePathPoint({ x: ep.x2, y: ep.y2 })}`
}

/** 渲染路径：直线/自然曲线/正交折线/圆角折线/弧线，全部由同一 d 驱动底边、流动层与命中区 */
export function edgePathForGeometry(ep: EdgeGeometry, shape?: BizEdgeShape | null) {
  if (shape === 'ortho' || shape === 'rounded') {
    const points = edgeOrthoPoints(ep)
    return shape === 'rounded' ? edgeRoundedPath(points) : edgeOrthoPath(points)
  }
  if (shape === 'arc') return edgeArcPath(ep)
  if (shape === 'curve') return edgeCurvePath(ep)
  return `M ${ep.x1} ${ep.y1} L ${ep.x2} ${ep.y2}`
}
