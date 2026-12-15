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
    if (n >= 60) return 'var(--c-warning-text)'
    return 'var(--c-danger)'
  }

  /** 评分 → 图表用十六进制色（与 scoreColor 同分级，Carbon support 色值） */
  function scoreHex(v: number | null | undefined): string {
    if (v == null || isNaN(Number(v))) return 'var(--c-text-muted)'
    const n = Number(v)
    if (n >= 80) return '#24A148'
    if (n >= 60) return '#F1C21B'
    return '#DA1E28'
  }

  /** 评分 → KPI 卡片语义 class（kpi-ok/kpi-warn/kpi-err/kpi-muted） */
  function scoreCls(v: number | null | undefined): string {
    if (v == null || isNaN(Number(v))) return 'kpi-muted'
    const n = Number(v)
    if (n >= 80) return 'kpi-ok'
    if (n >= 60) return 'kpi-warn'
    return 'kpi-err'
  }

  /** 评分 → 健康等级文本。labels 可覆盖各档文案（如 Dashboard KPI 用「正常/暂无」） */
  function scoreLevel(v: number | null | undefined, labels?: { ok?: string; warn?: string; err?: string; none?: string }): string {
    if (v == null) return labels?.none ?? '暂无数据'
    const n = Number(v)
    if (n >= 80) return labels?.ok ?? '健康'
    if (n >= 60) return labels?.warn ?? '告警'
    return labels?.err ?? '严重'
  }

  return { scoreColor, scoreLevel, scoreHex, scoreCls }
}
