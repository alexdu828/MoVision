/** 评分颜色 · 统一真相源
 *
 * 替代散落在 Dashboard / Reports / TaskDetail / Schedules / DigestReport
 * 中的 5+ 份 scoreColor / scoreBarColor 重复函数。
 *
 * 分级口径对齐设计基线：正常 ≥80 / 告警 60–79 / 严重 <60（Figma 参考线）。
 */

export function useScoreColor() {
  /** 评分 → 颜色值（用于 :style="{ color }" 或 bar 背景色） */
  function scoreColor(v: number | null | undefined): string {
    if (v == null || isNaN(Number(v))) return 'var(--c-text-muted)'
    const n = Number(v)
    if (n >= 80) return 'var(--c-ok)'
    if (n >= 60) return 'var(--c-warning)'
    return 'var(--c-danger)'
  }

  /** 评分 → 健康等级文本 */
  function scoreLevel(v: number | null | undefined): string {
    if (v == null) return '暂无数据'
    const n = Number(v)
    if (n >= 80) return '健康'
    if (n >= 60) return '告警'
    return '严重'
  }

  return { scoreColor, scoreLevel }
}
