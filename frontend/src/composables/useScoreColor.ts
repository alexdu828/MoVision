/** 评分颜色 · 统一真相源
 *
 * 替代散落在 Dashboard / Reports / TaskDetail / Schedules / DigestReport
 * 中的 5+ 份 scoreColor / scoreBarColor 重复函数。
 */

export function useScoreColor() {
  /** 评分 → 颜色值（用于 :style="{ color }" 或 bar 背景色） */
  function scoreColor(v: number | null | undefined): string {
    if (v == null || isNaN(Number(v))) return 'var(--c-text-muted)'
    const n = Number(v)
    if (n >= 90) return '#16a34a'
    if (n >= 70) return '#d97706'
    if (n >= 60) return '#f56c6c'
    return '#dc2626'
  }

  /** 评分 → 健康等级文本 */
  function scoreLevel(v: number | null | undefined): string {
    if (v == null) return '暂无数据'
    const n = Number(v)
    if (n >= 90) return '健康'
    if (n >= 70) return '亚健康'
    if (n >= 60) return '告警'
    return '严重'
  }

  return { scoreColor, scoreLevel }
}
