import { reactive, watch } from 'vue'

// 会话级 AI 建议缓存
// 挂在模块作用域（非组件实例），组件卸载/路由切换重挂后仍保留，
// 实现「切走再回来不重算」（直到整页刷新才清空）。
// key = Zabbix 问题名（聚合后按 problem name 分组，同一问题名共享一份 AI 分析）
export interface AiSuggestion {
  suggestion: string
  detail: {
    summary: string
    risk_level: string
    key_findings?: string[]
    recommendations?: string[]
  } | null
  // 缓存写入时间戳（ms）。P5 新增：用于 TTL 过期判定；
  // 旧会话（P4 及之前）无此字段时 isStale 视为陈旧，触发重新分析，行为自洽。
  ts?: number
}
export const zabbixAiCache = reactive<Record<string, AiSuggestion>>({})

// 风险等级中文映射 —— 单一真相源（前后端契约，P4 约定，勿改）。
// 与后端 backend/app/services/report_service.py 的 RISK_LEVEL_LABELS 必须同名、同值：
//   low→低 / medium→中 / high→高 / critical→严重
// 未知或缺失 level 一律回退 '中'。修改映射值时前后端须同步，否则面板与报告渲染分叉。
export const RISK_LEVEL_LABELS = { low: '低', medium: '中', high: '高', critical: '严重' } as const

/**
 * 将 AI 风险等级映射为中文标签。
 * @param level 风险等级字符串（low|medium|high|critical），可缺省。
 * @returns 中文标签；level 为空或未知时回退 '中'。
 */
export function riskLabel(level?: string): string {
  const m = RISK_LEVEL_LABELS as Record<string, string>
  return (level && m[level]) || '中'
}

// ───────────────────────────────────────────────────────────
// P5：AI 缓存策略可配置（纯前端，无后端改动）
// 默认行为完全等价于 P4：autoTrigger=false / ttlMinutes=10 / persist=false
// （手动点击才分析、无自动调用、切走回来看会话缓存——persist=false 时内存单例仍在）。
// ───────────────────────────────────────────────────────────

/** AI 缓存策略配置。 */
export interface AiCacheConfig {
  /** 缓存有效期（分钟），默认 10，对齐后端 report_service.py 的 FRESHNESS_THRESHOLD_MINUTES=10 */
  ttlMinutes: number
  /** 进入视图/打开抽屉时是否自动触发 AI 分析（仅当过期时），默认 false 维持原手动行为 */
  autoTrigger: boolean
  /** 是否写入 sessionStorage 跨整页刷新保留，默认 false（仅会话内存） */
  persist: boolean
}

export const aiCacheConfig = reactive<AiCacheConfig>({
  ttlMinutes: 10,
  autoTrigger: false,
  persist: false,
})

/**
 * 判断某条缓存是否已过期（超 TTL 或缺失时间戳）。
 * @param key Zabbix 问题名（聚合后按 name 分组）
 * @returns 无缓存 / 无时间戳 / 已超期 → true（视为需要重新分析）；否则 false。
 */
export function isStale(key: string): boolean {
  const e = zabbixAiCache[key]
  if (!e || typeof e.ts !== 'number') return true
  const ttl = (aiCacheConfig.ttlMinutes || 10) * 60_000
  return Date.now() - e.ts > ttl
}

/**
 * 将指定缓存条目标记为「当前时刻刚刚写入」，刷新其 ts（用于已存在条目的续期场景）。
 */
export function markFresh(key: string): void {
  if (zabbixAiCache[key]) zabbixAiCache[key].ts = Date.now()
}

// sessionStorage 持久化：persist 关闭时清掉；开启时存 cache+config
const CACHE_KEY = 'zabbix-ai-cache'
const CONFIG_KEY = 'zabbix-ai-config'

function savePersisted() {
  if (typeof sessionStorage === 'undefined') return
  if (!aiCacheConfig.persist) {
    sessionStorage.removeItem(CACHE_KEY)
    sessionStorage.removeItem(CONFIG_KEY)
    return
  }
  try {
    sessionStorage.setItem(CACHE_KEY, JSON.stringify(zabbixAiCache))
    sessionStorage.setItem(
      CONFIG_KEY,
      JSON.stringify({
        ttlMinutes: aiCacheConfig.ttlMinutes,
        autoTrigger: aiCacheConfig.autoTrigger,
        persist: aiCacheConfig.persist,
      }),
    )
  } catch (_) {
    /* 忽略序列化/配额错误 */
  }
}

function loadPersisted() {
  if (typeof sessionStorage === 'undefined') return
  try {
    const c = sessionStorage.getItem(CONFIG_KEY)
    if (c) {
      const o = JSON.parse(c)
      aiCacheConfig.ttlMinutes = o.ttlMinutes ?? 10
      aiCacheConfig.autoTrigger = !!o.autoTrigger
      aiCacheConfig.persist = !!o.persist
    }
    const d = sessionStorage.getItem(CACHE_KEY)
    if (d) Object.assign(zabbixAiCache, JSON.parse(d) as Record<string, AiSuggestion>)
  } catch (_) {
    /* 忽略损坏数据 */
  }
}

// 模块顶层初始化：SSR/无 sessionStorage 环境安全跳过；浏览器中按配置持久化。
// 注意：loadPersisted 在 watch 注册前执行，其 Object.assign 不会触发后续 watch，无回环。
if (typeof sessionStorage !== 'undefined') loadPersisted()
if (typeof window !== 'undefined') {
  watch(
    () => [aiCacheConfig.persist, aiCacheConfig.ttlMinutes, aiCacheConfig.autoTrigger],
    () => savePersisted(),
  )
  watch(zabbixAiCache, () => savePersisted(), { deep: true })
}
