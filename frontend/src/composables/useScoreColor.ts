/** 评分颜色 · 统一真相源
 *
 * 替代散落在 Dashboard / Reports / TaskDetail / Schedules / DigestReport
 * 中的 5+ 份 scoreColor / scoreBarColor 重复函数。
 *
 * 分级口径：正常 ≥80 / 告警 60–79 / 严重 <60；阈值与标签由后端配置下发。
 */

import { ref } from 'vue'

type ScoreLabels = { ok: string; warn: string; err: string }
const DEFAULT_LABELS: ScoreLabels = { ok: '正常', warn: '告警', err: '严重' }
const OK_THRESHOLD = ref(80)
const WARN_THRESHOLD = ref(60)
const SCORE_LABELS = ref<ScoreLabels>({ ...DEFAULT_LABELS })

/** 启动时由 /settings/score-thresholds 注入；失败保持默认 80/60 */
export function setScoreThresholds(ok: number, warn: number, labels?: Partial<ScoreLabels>) {
  if (Number.isFinite(ok) && Number.isFinite(warn) && ok > warn && warn >= 0) {
    OK_THRESHOLD.value = ok
    WARN_THRESHOLD.value = warn
  }
  if (labels) {
    SCORE_LABELS.value = {
      ok: labels.ok || DEFAULT_LABELS.ok,
      warn: labels.warn || DEFAULT_LABELS.warn,
      err: labels.err || DEFAULT_LABELS.err,
    }
  }
}

/** 当前生效阈值与标签（供图表参考线/说明文案复用，避免与着色口径不一致） */
export function getScoreThresholds() {
  return { ok: OK_THRESHOLD.value, warn: WARN_THRESHOLD.value, labels: SCORE_LABELS.value }
}

export function scoreBand(v: number | null | undefined): 'ok' | 'warn' | 'err' | 'none' {
  if (v == null || isNaN(Number(v))) return 'none'
  const n = Number(v)
  if (n >= OK_THRESHOLD.value) return 'ok'
  if (n >= WARN_THRESHOLD.value) return 'warn'
  return 'err'
}

export function useScoreColor() {
  /** 评分 → 颜色值（用于 :style="{ color }" 或 bar 背景色） */
  function scoreColor(v: number | null | undefined): string {
    const b = scoreBand(v)
    if (b === 'none') return 'var(--c-text-muted)'
    if (b === 'ok') return 'var(--c-ok)'
    if (b === 'warn') return 'var(--c-warning-text)'
    return 'var(--c-danger)'
  }

  /** 评分 → 图表用十六进制色（与 scoreColor 同分级，Carbon support 色值） */
  function scoreHex(v: number | null | undefined): string {
    const b = scoreBand(v)
    if (b === 'none') return 'var(--c-text-muted)'
    if (b === 'ok') return '#24A148'
    if (b === 'warn') return '#F1C21B'
    return '#DA1E28'
  }

  /** 评分 → KPI 卡片语义 class（kpi-ok/kpi-warn/kpi-err/kpi-muted） */
  function scoreCls(v: number | null | undefined): string {
    const b = scoreBand(v)
    if (b === 'none') return 'kpi-muted'
    if (b === 'ok') return 'kpi-ok'
    if (b === 'warn') return 'kpi-warn'
    return 'kpi-err'
  }

  /** 评分 → 等级文本。labels 可覆盖各档文案（如 Dashboard KPI 用「暂无」） */
  function scoreLevel(v: number | null | undefined, labels?: { ok?: string; warn?: string; err?: string; none?: string }): string {
    const b = scoreBand(v)
    if (b === 'none') return labels?.none ?? '暂无数据'
    if (b === 'ok') return labels?.ok ?? SCORE_LABELS.value.ok
    if (b === 'warn') return labels?.warn ?? SCORE_LABELS.value.warn
    return labels?.err ?? SCORE_LABELS.value.err
  }

  return { scoreColor, scoreLevel, scoreHex, scoreCls, scoreBand }
}
