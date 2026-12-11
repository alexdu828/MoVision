/** 时间格式化 · 统一真相源
 *
 * 替代散落在 Dashboard / Reports / Schedules / Settings / TaskDetail
 * 中的 8+ 份 formatTime / formatDate / formatHM 重复函数。
 */

export function useTimeFormat() {
  /** MM-DD HH:mm（短格式，用于列表/表格） */
  function formatShort(t?: string | null): string {
    if (!t) return '—'
    const d = new Date(t)
    if (isNaN(d.getTime())) return '—'
    const p = (n: number) => n.toString().padStart(2, '0')
    return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
  }

  /** YYYY-MM-DD HH:mm:ss（完整格式，用于详情） */
  function formatFull(t?: string | null): string {
    if (!t) return '—'
    const d = new Date(t)
    if (isNaN(d.getTime())) return '—'
    return d.toLocaleString('zh-CN')
  }

  /** HH:mm（仅时分，用于日历/时间线） */
  function formatHM(t?: string | null): string {
    if (!t) return '—'
    const d = new Date(t)
    if (isNaN(d.getTime())) return '—'
    const p = (n: number) => n.toString().padStart(2, '0')
    return `${p(d.getHours())}:${p(d.getMinutes())}`
  }

  /** Unix 时间戳（秒）→ YYYY-MM-DD HH:mm */
  function formatTs(ts?: number): string {
    if (!ts) return ''
    const d = new Date(ts * 1000)
    const p = (n: number) => n.toString().padStart(2, '0')
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
  }

  /** zh-CN 月日时分（toLocaleString，用于 Dashboard/TaskDetail 概要时间） */
  function formatLocale(t?: string | null): string {
    if (!t) return '—'
    return new Date(t).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
  }

  /** MM-DD HH:mm，支持天偏移；空值返回 ''（date_end 排他边界收口用 dayOffset=-1） */
  function formatDate(t?: string | null, dayOffset = 0): string {
    if (!t) return ''
    const d = new Date(t)
    d.setDate(d.getDate() + dayOffset)
    const p = (n: number) => n.toString().padStart(2, '0')
    return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
  }

  /** 报告统计周期（date_end 为排他边界 [start,end)，展示收口到前一天）。
   * withTime=false → MM-DD（列表）；true → MM-DD HH:mm（详情页）。daily 只展示收口日。 */
  function formatRange(row?: { date_start?: string | null; date_end?: string | null; period_type?: string } | null, withTime = false): string {
    if (!row?.date_start || !row?.date_end) return '—'
    const fmt = (t: string) => (withTime ? formatShort(t) : formatShort(t).slice(0, 5))
    const endPrev = new Date(new Date(row.date_end).getTime() - 86400000).toISOString()
    if (row.period_type === 'daily') return fmt(row.date_end)
    return `${fmt(row.date_start)} ~ ${fmt(endPrev)}`
  }

  return { formatShort, formatFull, formatHM, formatTs, formatLocale, formatDate, formatRange }
}
