<template>
  <!-- 行内变体：仅渲染 suggestion 文本 + （有 detail 时）风险小徽标。对应原面板行内 AI 单元格。 -->
  <template v-if="variant === 'inline'">
    <span>{{ suggestion }}</span>
    <span
      v-if="detail"
      class="risk-badge"
      :class="'risk-' + detail.risk_level"
    >{{ riskLabel(detail.risk_level) }}</span>
  </template>

  <!-- 卡片变体：完整结构化卡片（结论 + 风险徽标 + 关键发现 + 处置建议 + 仅文本建议）。对应原汇总抽屉。 -->
  <div v-else class="ai-structured">
    <div class="ai-summary-line">
      <span class="ai-summary-label">结论</span>{{ suggestion }}
    </div>
    <span
      v-if="detail"
      class="risk-badge"
      :class="'risk-' + detail.risk_level"
    >{{ riskLabel(detail.risk_level) }}</span>
    <div
      v-if="detail && detail.key_findings && detail.key_findings.length"
      class="ai-sub"
    >
      <span class="ai-sub-label">关键发现</span>
      <ul class="ai-sub-list">
        <li v-for="(f, i) in detail.key_findings" :key="i">{{ f }}</li>
      </ul>
    </div>
    <div
      v-if="detail && detail.recommendations && detail.recommendations.length"
      class="ai-sub"
    >
      <span class="ai-sub-label">处置建议</span>
      <ul class="ai-sub-list">
        <li v-for="(r, i) in detail.recommendations" :key="i">{{ r }}</li>
      </ul>
    </div>
    <div v-if="!detail" class="ai-plain-note">（仅文本建议）</div>
  </div>
</template>

<script setup lang="ts">
/**
 * AiSuggestionCard —— Zabbix 当前问题 AI 建议的统一渲染组件。
 *
 * 将原先散落在 Reports.vue 行内单元格与汇总抽屉里的两份几乎相同的
 * `.ai-structured` 渲染逻辑收敛为单一组件，实现 DRY，并与报告侧
 * backend/app/services/report_service.py 的 `.ai-structured` 渲染段保持
 * class 名 / 风险映射契约一致（见下方样式与 zabbixAiCache 中的 RISK_LEVEL_LABELS）。
 *
 * Props 契约：
 *  - suggestion: string（必填）—— AI 文本建议（结论/一句话建议）。
 *  - detail:     AiSuggestion['detail'] | null（默认 null）—— 结构化详情，为 null 时仅显示文本建议。
 *  - variant:    'inline' | 'card'（默认 'card'）
 *      · 'inline'：行内短展示，仅 suggestion 文本 + 风险小徽标（若有 detail）。
 *      · 'card' ：完整结构化卡片（结论 + 风险徽标 + 关键发现 + 处置建议 + 仅文本建议）。
 *
 * 注意：左侧紫色「AI」徽标（.ai-badge）由父组件渲染并复用 Reports.vue 中的定义，
 *       本组件只接管 suggestion 文本、风险徽标与结构化卡片内容，不重复定义 .ai-badge。
 */
import { AiSuggestion, riskLabel } from '@/store/zabbixAiCache'

const props = withDefaults(
  defineProps<{
    suggestion: string
    detail?: AiSuggestion['detail'] | null
    variant?: 'inline' | 'card'
  }>(),
  {
    detail: null,
    variant: 'card',
  },
)
</script>

<style scoped>
/* 以下样式从 Reports.vue 原 scoped 块迁移而来，与报告侧 report_service.py 的 CSS 完全一致。
   风险等级中文映射与 class 名是前后端契约，请勿单独改动其中一端。 */

.ai-structured { display:inline-block; vertical-align:top; max-width:100%; }
.ai-summary-label, .ai-sub-label { font-weight:600; color:var(--c-purple); margin-right:4px; }
.risk-badge { display:inline-block; height:22px; line-height:22px; padding:0 8px; border-radius: 0; font-size:12px; font-weight: 400; margin-left:6px; vertical-align:middle; }
.risk-low { background:var(--c-ok-soft); color:var(--c-ok); }
.risk-medium { background:var(--c-warn-soft); color:var(--c-text); }
.risk-high { background:var(--c-high-soft); color:var(--c-high); }
.risk-critical { background:var(--c-danger-soft); color:var(--c-danger); }
.ai-sub { margin-top:2px; font-size:12px; color:var(--c-text-sub); }
.ai-sub-list { display:inline; margin:0; padding-left:14px; }
.ai-sub-list li { margin:0; }
.ai-plain-note { margin-top:2px; font-size:12px; color:var(--c-text-muted); }
</style>
