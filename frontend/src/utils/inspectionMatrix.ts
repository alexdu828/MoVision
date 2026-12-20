import type { CheckItem, InspectionResult } from '@/api/types'

export type SeverityKey = 'healthy' | 'warning' | 'error' | 'critical' | 'unknown'

export const SEVERITY_KEYS: SeverityKey[] = ['healthy', 'warning', 'error', 'critical', 'unknown']
export const SEVERITY_RANK: Record<SeverityKey, number> = {
  healthy: 0,
  unknown: 1,
  warning: 2,
  error: 3,
  critical: 4,
}
const SEVERITY_SCORE: Record<SeverityKey, number> = {
  healthy: 100,
  warning: 60,
  error: 30,
  critical: 0,
  unknown: 50,
}
const SEVERITY_SET = new Set<string>(SEVERITY_KEYS)

export interface MatrixMetric {
  key: string
  label: string
}

export interface MatrixGroup {
  name: string
  multi: boolean
  metrics: MatrixMetric[]
}

export interface MatrixHost {
  key: string
  name: string
  ip: string
  score: number
  counts: Record<SeverityKey, number>
  cells: Record<string, Record<string, InspectionResult[]>>
}

export interface InspectionMatrix {
  groups: MatrixGroup[]
  hosts: MatrixHost[]
}

export function normalizeSeverity(value: string | null | undefined): SeverityKey {
  const sev = String(value || '').toLowerCase()
  return SEVERITY_SET.has(sev) ? (sev as SeverityKey) : 'unknown'
}

export function worstSeverity(results: InspectionResult[]): SeverityKey {
  let worst: SeverityKey = 'healthy'
  for (const r of results) {
    const sev = normalizeSeverity(r.severity)
    if (SEVERITY_RANK[sev] > SEVERITY_RANK[worst]) worst = sev
  }
  return worst
}

export function formatResultValue(result: InspectionResult): string {
  const value = String(result.current_value ?? '').trim()
  if (!value) return '—'
  const unit = String(result.unit ?? '').trim()
  return unit && !value.endsWith(unit) ? `${value}${unit}` : value
}

function naturalCompare(a: string, b: string): number {
  return a.localeCompare(b, 'zh-CN', { numeric: true, sensitivity: 'base' })
    || a.localeCompare(b, 'zh-CN', { numeric: true })
}

function compareMetricKey(a: string, b: string): number {
  if (a === b) return 0
  if (!a) return 1
  if (!b) return -1
  return naturalCompare(a, b)
}

/**
 * 解析检查项 base 与实例 key：
 * - 优先匹配模板检查项名称（结果 check_name 可能为 "名称 · 实例"）；
 * - instance 字段优先，缺失时取 " · " 后缀；
 * - 独立检查项各自成组，只有同一检查项下出现多个实例时才展开二级列。
 */
function resolveBaseInstance(
  result: InspectionResult,
  configuredNames: string[],
): [string, string] {
  const rawName = String(result.check_name ?? '').trim() || '未命名检查项'
  const explicit = String(result.instance ?? '').trim()
  for (const name of configuredNames) {
    if (rawName === name) return [name, explicit]
    const prefix = `${name} · `
    if (rawName.startsWith(prefix)) {
      return [name, explicit || rawName.slice(prefix.length).trim()]
    }
  }
  if (explicit && rawName.endsWith(` · ${explicit}`)) {
    const base = rawName.slice(0, -(explicit.length + 3)).trim()
    return [base || rawName, explicit]
  }
  const sep = rawName.indexOf(' · ')
  if (sep >= 0) {
    return [rawName.slice(0, sep).trim() || rawName, explicit || rawName.slice(sep + 3).trim()]
  }
  return [rawName, explicit]
}

export function buildInspectionMatrix(
  results: InspectionResult[],
  checks?: CheckItem[] | null,
): InspectionMatrix {
  const configuredChecks: { name: string; order: number }[] = []
  const seen = new Set<string>()
  for (const check of checks || []) {
    const name = String(check?.name ?? '').trim()
    if (!name || check.enabled === false || seen.has(name)) continue
    seen.add(name)
    configuredChecks.push({ name, order: configuredChecks.length })
  }
  const configuredNames = configuredChecks.map((c) => c.name).sort((a, b) => b.length - a.length)

  interface GroupBucket {
    name: string
    order: number
    metricKeys: Set<string>
  }
  const groupsMap = new Map<string, GroupBucket>()
  for (const item of configuredChecks) {
    groupsMap.set(item.name, { name: item.name, order: item.order, metricKeys: new Set() })
  }
  const unknownOrderBase = groupsMap.size

  const hostsMap = new Map<string, MatrixHost>()
  for (const result of results) {
    const [base, metricKey] = resolveBaseInstance(result, configuredNames)
    let group = groupsMap.get(base)
    if (!group) {
      group = { name: base, order: unknownOrderBase + groupsMap.size, metricKeys: new Set() }
      groupsMap.set(base, group)
    }
    group.metricKeys.add(metricKey)

    const hostKey = result.host_id != null ? String(result.host_id) : (result.host_name || '未知设备')
    let host = hostsMap.get(hostKey)
    if (!host) {
      host = {
        key: hostKey,
        name: result.host_name || '未知设备',
        ip: result.host_ip || '',
        score: 0,
        counts: { healthy: 0, warning: 0, error: 0, critical: 0, unknown: 0 },
        cells: {},
      }
      hostsMap.set(hostKey, host)
    }
    if (!host.ip && result.host_ip) host.ip = result.host_ip
    host.counts[normalizeSeverity(result.severity)] += 1

    const groupCells = (host.cells[base] ||= {})
    const cellResults = (groupCells[metricKey] ||= [])
    cellResults.push(result)
  }

  const groups: MatrixGroup[] = Array.from(groupsMap.values())
    .sort((a, b) => a.order - b.order || naturalCompare(a.name, b.name))
    .map((g) => {
      const keys = Array.from(g.metricKeys)
      if (!keys.length) keys.push('')
      keys.sort(compareMetricKey)
      const multi = keys.length > 1
      return {
        name: g.name,
        multi,
        metrics: keys.map((key) => ({
          key,
          label: key || (multi ? '未匹配' : ''),
        })),
      }
    })

  const hosts = Array.from(hostsMap.values())
  for (const host of hosts) {
    const total = SEVERITY_KEYS.reduce((sum, key) => sum + host.counts[key], 0)
    if (!total) {
      host.score = 0
      continue
    }
    const scoreSum = SEVERITY_KEYS.reduce(
      (sum, key) => sum + host.counts[key] * SEVERITY_SCORE[key],
      0,
    )
    host.score = Math.round((scoreSum / total) * 10) / 10
  }
  hosts.sort((a, b) =>
    naturalCompare(a.name.toLowerCase(), b.name.toLowerCase())
    || naturalCompare(a.name, b.name)
    || naturalCompare(a.key, b.key),
  )

  return { groups, hosts }
}
