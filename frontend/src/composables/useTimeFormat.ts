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

  return { formatShort, formatFull, formatHM, formatTs }
}
