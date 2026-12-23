<!-- 综合/计划报告详情页：报告正文（与导出 HTML 同源）+ 投递状态 -->
<template>
  <div class="page-container" v-loading="loading">
    <template v-if="digest">
      <PageHeader :title="digest.plan_id ? `计划报告 · ${planTitle}` : `综合巡检${periodLabel}`" :desc="headDesc">
        <template #actions>
          <el-button size="small" @click="$router.push('/reports')"><el-icon><ArrowLeft /></el-icon>返回列表</el-button>
          <el-button v-if="canExportDetail" size="small" @click="exportDetailExcel">导出明细 Excel</el-button>
          <el-button v-if="digest.report_html" size="small" @click="exportPDF">导出 PDF</el-button>
          <el-button size="small" @click="exportJSON">导出 JSON</el-button>
          <el-button size="small" type="primary" @click="exportHTML">导出 HTML</el-button>
        </template>
      </PageHeader>

      <el-alert v-if="digest.status === 'send_failed'" class="send-alert" type="error"
        :closable="false" show-icon title="报告发送失败">
        <span class="send-alert-desc">
          <span>报告已生成并保存，但通知渠道均未送达；请检查通知配置后重试发送，系统也会在下次定时触发时自动补发。</span>
          <el-button v-if="canRetrySend" size="small" type="danger" plain :loading="resending" @click="retrySend">重试发送</el-button>
        </span>
      </el-alert>

      <section v-if="digest.send_attempts?.length" class="attempt-panel" aria-label="推送尝试记录">
        <div class="attempt-head">
          <span class="attempt-title">推送尝试记录</span>
          <span class="attempt-sub">共 {{ digest.send_attempts.length }} 次 · 自动重试最多 3 次</span>
        </div>
        <div v-for="a in digest.send_attempts" :key="a.attempt" class="attempt-row">
          <span class="attempt-no">#{{ a.attempt }}</span>
          <span class="attempt-at">{{ formatFull(a.at) }}</span>
          <span v-if="a.sent?.length" class="attempt-ok">成功：{{ a.sent.join('、') }}</span>
          <span v-if="a.failed?.length" class="attempt-fail">失败：{{ a.failed.join('；') }}</span>
          <span v-if="!a.sent?.length && !a.failed?.length" class="attempt-fail">无渠道可发送</span>
        </div>
      </section>

      <!-- 报告正文：结构化详情由后端 HTML 渲染器统一产出，Web 与导出/邮件完全同源 -->
      <section v-if="reportSrcDoc" class="report-document" aria-label="报告正文">
        <div class="report-document-bar">
          <span class="report-document-title">报告正文</span>
          <span class="report-document-hint">与导出 HTML 一致</span>
        </div>
        <iframe ref="reportFrame" class="report-frame" :srcdoc="reportSrcDoc"
          sandbox="allow-same-origin" title="巡检报告正文" @load="onFrameLoad" />
      </section>

      <!-- 存量无 report_html 的旧报告：保留原生降级详情 -->
      <div v-else class="detail-grid">
        <div class="detail-main">
          <div class="kpi-row">
            <div class="kpi-card">
              <div class="kpi-num" :style="{ color: scoreColor(digest.overall_avg_score) }">{{ digest.overall_avg_score ?? '—' }}</div>
              <div class="kpi-label">综合均分</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-num" :style="{ color: digest.total_issues ? 'var(--c-danger)' : 'var(--c-ok)' }">{{ digest.total_issues || 0 }}</div>
              <div class="kpi-label">问题总数</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-num">{{ digest.total_hosts || 0 }}</div>
              <div class="kpi-label">覆盖主机</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-num">{{ coverCount }}</div>
              <div class="kpi-label">{{ coverLabel }}</div>
            </div>
          </div>

          <div v-if="isGlobalDigest && trendEntries.length" class="panel section">
            <div class="panel-title-row">
              <h3 class="panel-title">逐日趋势</h3>
              <span class="panel-note">{{ trendEntries.length }} 个有数据日 · 日期/均分/问题</span>
            </div>
            <el-table :data="trendEntries" stripe style="width:100%">
              <el-table-column label="日期" min-width="120">
                <template #default="{ row }"><span class="mono">{{ row.date }}</span></template>
              </el-table-column>
              <el-table-column label="均分" width="110" align="center">
                <template #default="{ row }">
                  <span :style="{ color: scoreColor(row.avg_score), fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.avg_score ?? '—' }}</span>
                </template>
              </el-table-column>
              <el-table-column label="问题数" width="110" align="center">
                <template #default="{ row }">
                  <span :style="{ color: row.total_issues ? 'var(--c-warning-text)' : 'var(--c-ok)', fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.total_issues || 0 }}</span>
                </template>
              </el-table-column>
            </el-table>
          </div>

          <CategoryAnalysis :category-json="digest.category_json" variant="panel" />

          <el-collapse class="panel section" v-if="digest.children?.length">
            <el-collapse-item title="各巡检计划统计明细（历史子报告）">
              <el-table :data="digest.children" stripe style="width:100%">
                <el-table-column prop="name" label="巡检计划" min-width="160">
                  <template #default="{ row }"><span style="font-weight: 400">{{ row.name }}</span></template>
                </el-table-column>
                <el-table-column label="评分" width="80" align="center">
                  <template #default="{ row }">
                    <span :style="{ color: scoreColor(row.avg_score), fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.avg_score ?? '—' }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="主机" width="70" align="center"><template #default="{ row }"><span class="mono">{{ row.total_hosts || 0 }}</span></template></el-table-column>
                <el-table-column label="问题" width="70" align="center">
                  <template #default="{ row }"><span :style="{ color: row.total_issues ? 'var(--c-warning-text)' : 'var(--c-ok)', fontWeight: 600 }">{{ row.total_issues || 0 }}</span></template>
                </el-table-column>
                <el-table-column label="单次报告" width="80">
                  <template #default="{ row }">
                    <el-button v-if="row.has_html" link size="small" type="primary" @click="openSubReport(row)">查看 →</el-button>
                  </template>
                </el-table-column>
              </el-table>
            </el-collapse-item>
          </el-collapse>
          <div v-else-if="isGlobalDigest && !trendEntries.length" class="empty-note">
            该报告由逐日直聚生成：窗口内暂无逐日巡检数据。
          </div>
        </div>

        <aside class="detail-side">
          <div class="ai-card">
            <div class="ai-card-head">
              <span class="ai-badge">AI</span>
              <span style="font-weight: 600;font-size:16px;line-height:24px">整体结论</span>
            </div>
            <div class="ai-card-body" v-html="sanitizeHtml(digest.ai_overview || fallbackText)" />
          </div>
        </aside>
      </div>
    </template>
    <el-empty v-else-if="!loading" description="报告不存在" />
  </div>
</template>
<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import http from '@/api/http'
import { previewWithAuth, downloadWithAuth } from '@/utils/download'
import { sanitizeHtml } from '@/utils/sanitize'
import { useScoreColor } from '@/composables/useScoreColor'
import { useTimeFormat } from '@/composables/useTimeFormat'
import { useAuthStore } from '@/store/auth'
import CategoryAnalysis from '@/components/CategoryAnalysis.vue'
import PageHeader from '@/components/PageHeader.vue'
import type { CategoryStat } from '@/components/CategoryAnalysis.vue'

interface DigestChild {
  id: number
  name: string
  date?: string
  avg_score?: number
  total_hosts?: number
  total_issues?: number
  has_html?: boolean
}
interface DigestDetail {
  id: number
  period_type: string
  plan_id: number
  plan_name?: string
  target_type?: string
  object_count?: number
  created_at: string
  date_start?: string
  date_end?: string
  status?: string
  report_html?: string
  notify_snapshot?: unknown[] | null
  trend_json?: unknown
  category_json?: Record<string, CategoryStat> | null
  ai_overview?: string
  children?: DigestChild[]
  overall_avg_score?: number | null
  total_hosts?: number
  total_reports?: number
  total_issues?: number
  send_attempts?: SendAttempt[]
}
interface TrendEntry { date: string; avg_score?: number; total_issues?: number }
interface SendAttempt {
  attempt: number
  at?: string
  sent?: string[]
  failed?: string[]
}
interface ResendResult {
  success?: boolean
  status?: string
  sent?: string[]
  failed?: string[]
  message?: string
}

const route = useRoute()
const digestId = Number(route.params.id)
const { scoreColor } = useScoreColor()
const { formatFull, formatRange } = useTimeFormat()
const authStore = useAuthStore()
const loading = ref(false)
const digest = ref<DigestDetail | null>(null)
const resending = ref(false)
const reportFrame = ref<HTMLIFrameElement | null>(null)
let resizeTimer: number | undefined

// 报告正文独立文档需携带本地 IBM Plex 字体，避免 iframe 回退系统字体破坏 Carbon 字排
const REPORT_FONTS = `<link rel="stylesheet" href="/fonts/misans/misans.css"><style>
@font-face{font-family:'IBM Plex Sans';font-style:normal;font-weight:400;font-display:swap;src:url('/fonts/ibm-plex/ibm-plex-sans-400-latin.woff2') format('woff2');}
@font-face{font-family:'IBM Plex Sans';font-style:normal;font-weight:500;font-display:swap;src:url('/fonts/ibm-plex/ibm-plex-sans-500-latin.woff2') format('woff2');}
@font-face{font-family:'IBM Plex Sans';font-style:normal;font-weight:600;font-display:swap;src:url('/fonts/ibm-plex/ibm-plex-sans-600-latin.woff2') format('woff2');}
@font-face{font-family:'IBM Plex Mono';font-style:normal;font-weight:400;font-display:swap;src:url('/fonts/ibm-plex/ibm-plex-mono-400-latin.woff2') format('woff2');}

.attempt-panel { margin-bottom:16px; background:var(--c-card); border:1px solid var(--c-border); padding:12px 16px; }
.attempt-head { display:flex; align-items:baseline; gap:10px; margin-bottom:8px; }
.attempt-title { font-size:14px; font-weight:600; color:var(--c-heading); }
.attempt-sub { font-size:12px; color:var(--c-text-muted); }
.attempt-row { display:flex; align-items:baseline; gap:12px; flex-wrap:wrap; padding:6px 0; border-top:1px solid var(--c-border); font-size:12px; }
.attempt-no { font-family:'IBM Plex Mono',monospace; font-weight:600; color:var(--c-text); }
.attempt-at { font-family:'IBM Plex Mono',monospace; color:var(--c-text-muted); }
.attempt-ok { color:var(--c-ok-deep); }
.attempt-fail { color:var(--c-danger); }
</style>`

const reportSrcDoc = computed(() => {
  const html = digest.value?.report_html || ''
  if (!html) return ''
  return html.includes('</head>') ? html.replace('</head>', `${REPORT_FONTS}</head>`) : REPORT_FONTS + html
})

const periodLabel = computed(() => ({ daily: '日报', weekly: '周报', monthly: '月报' } as Record<string, string>)[digest.value?.period_type || ''] || '')

// 计划报告（v1.5.0 双轨）：优先用生成时快照的计划名，缺失时再查现存计划
const planName = ref('')
const planTitle = computed(() =>
  digest.value?.plan_name || planName.value || (digest.value?.plan_id ? '历史计划' : ''))
const headDesc = computed(() => {
  const d = digest.value
  if (!d) return ''
  const parts = [`统计周期 ${formatRange(d, true)}`, `生成 ${formatFull(d.created_at)}`]
  if (!d.plan_id) parts.push('口径：窗口逐日直聚，含手动巡检')
  return parts.join(' · ')
})

// v1.9.0 全局周/月报：plan_id=0/缺失；trend_json 为逐日直聚序列（字段 date/avg_score/...）
const isGlobalDigest = computed(() => !digest.value?.plan_id)
const isChainDigest = computed(() => digest.value?.target_type === 'chain')
const canExportDetail = computed(() => {
  const d = digest.value
  if (!d?.plan_id) return false
  const rows = d.trend_json as unknown
  return Array.isArray(rows) ? rows.length > 0 : !!rows
})
const canRetrySend = computed(() =>
  !!digest.value?.plan_id
  && digest.value.status === 'send_failed'
  && ['admin', 'operator'].includes(authStore.userRole))
const coverCount = computed(() => {
  const d = digest.value
  if (!d) return 0
  return isChainDigest.value ? (d.object_count ?? 0) : (d.total_reports || 0)
})
const coverLabel = computed(() => {
  if (!digest.value?.plan_id) return '统计天数'
  return isChainDigest.value ? '覆盖节点' : '覆盖模板'
})
const trendEntries = computed(() => {
  const t = digest.value?.trend_json
  return Array.isArray(t)
    ? (t as unknown[]).filter((r): r is TrendEntry => typeof r === 'object' && r !== null && typeof (r as TrendEntry).date === 'string')
    : []
})

const fallbackText = '<p style="color:var(--c-text-muted)">AI 分析暂不可用，以下为静态汇总数据。请查看各分类维度了解详情。</p>'

function syncFrameHeight() {
  const el = reportFrame.value
  const doc = el?.contentDocument
  if (!el || !doc) return
  const height = Math.max(doc.documentElement?.scrollHeight || 0, doc.body?.scrollHeight || 0)
  if (height > 0) el.style.height = `${height}px`
  doc.fonts?.ready.then(() => {
    const h = Math.max(doc.documentElement?.scrollHeight || 0, doc.body?.scrollHeight || 0)
    if (h > 0) el.style.height = `${h}px`
  }).catch(() => {})
}
function onFrameLoad() {
  syncFrameHeight()
  window.setTimeout(syncFrameHeight, 120)
}
function onWindowResize() {
  if (resizeTimer) window.clearTimeout(resizeTimer)
  resizeTimer = window.setTimeout(syncFrameHeight, 80)
}

// 导出改用 downloadWithAuth：尊重后端 Content-Disposition 文件名（window.open(blob) 会丢文件名）
function exportHTML() {
  downloadWithAuth(`/digests/${digestId}/export`, localStorage.getItem('patrol_token') || '', `综合巡检报告_${digestId}.html`)
}
function exportPDF() {
  downloadWithAuth(`/digests/${digestId}/export-pdf`, localStorage.getItem('patrol_token') || '', `综合巡检报告_${digestId}.pdf`)
}
function exportDetailExcel() {
  downloadWithAuth(`/digests/${digestId}/export-detail`, localStorage.getItem('patrol_token') || '', `任务报告明细_${digestId}.xlsx`)
}
function exportJSON() {
  downloadWithAuth(`/digests/${digestId}/export-json`, localStorage.getItem('patrol_token') || '', `综合巡检报告_${digestId}.json`)
}
function openSubReport(row: DigestChild) {
  previewWithAuth(`/digests/${digestId}/attachment/${row.id}?inline=1`, localStorage.getItem('patrol_token') || '')
}
async function retrySend() {
  if (!digest.value || resending.value) return
  resending.value = true
  try {
    const res = await http.post<unknown, ResendResult>(`/digests/${digestId}/resend`)
    if (res?.success) {
      digest.value.status = res.status || 'success'
      if (res.failed?.length) ElMessage.warning(`已送达部分渠道，其余失败：${res.failed.join('；')}`)
      else ElMessage.success('重试发送成功')
    } else {
      ElMessage.error(res?.message || '重试发送失败')
    }
  } catch { /* 拦截器已统一提示 */ }
  finally { resending.value = false }
}

onMounted(async () => {
  window.addEventListener('resize', onWindowResize)
  loading.value = true
  try {
    digest.value = await http.get<unknown, DigestDetail>(`/digests/${digestId}`)
    if (digest.value?.plan_id && !digest.value.plan_name) {
      try {
        const plan = await http.get<unknown, { name?: string }>(`/report-plans/${digest.value.plan_id}`)
        planName.value = plan.name || ''
      }
      catch { /* 计划已删除且无名称快照时显示「历史计划」 */ }
    }
  } finally { loading.value = false }
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', onWindowResize)
  if (resizeTimer) window.clearTimeout(resizeTimer)
})
</script>

<style scoped>
.send-alert { margin-bottom: 16px; }
.send-alert-desc { display: inline-flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.report-document { border: 1px solid var(--c-border); border-radius: 0; background: var(--c-bg); overflow: hidden; }
.report-document-bar { display: flex; align-items: baseline; gap: 8px; padding: 12px 16px; background: var(--c-card); border-bottom: 1px solid var(--c-border); }
.report-document-title { font-size: 16px; line-height: 24px; font-weight: 500; color: var(--c-heading); }
.report-document-hint { font-size: 12px; color: var(--c-text-muted); }
.report-frame { display: block; width: 100%; min-height: 320px; border: 0; background: var(--c-bg); }

/* 存量报告降级视图 */
.detail-grid { display: grid; grid-template-columns: minmax(0, 1fr) 360px; gap: 16px; align-items: start; }
.detail-main { min-width: 0; }
.detail-side { position: sticky; top: 16px; }
.kpi-row { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 16px; }
.kpi-card { text-align: center; padding: 16px 12px; background: var(--c-card); border: 1px solid var(--c-border); border-radius: 0; }
.kpi-num { font-size: 28px; font-weight: 600; font-family: 'IBM Plex Sans', 'MiSans', sans-serif; line-height: 36px; }
.kpi-label { font-size: 12px; line-height: 18px; color: var(--c-text-muted); margin-top: 4px; letter-spacing: 0.32px; }
.panel { background: var(--c-card); border: 1px solid var(--c-border); border-radius: 0; padding: 14px 16px; }
.section { margin-top: 16px; margin-bottom: 16px; }
.panel-title-row { display: flex; align-items: baseline; gap: 8px; margin-bottom: 12px; }
.panel-title { margin: 0; font-size: 16px; line-height: 24px; font-weight: 500; color: var(--c-heading); }
.panel-note { font-size: 12px; color: var(--c-text-muted); }
.mono { font-family: 'IBM Plex Mono', monospace; font-size: 12px; color: var(--c-text-sub); }
.empty-note { font-size: 14px; color: var(--c-text-muted); text-align: center; padding: 20px; background: var(--c-soft-bg); border: 1px solid var(--c-border); border-radius: 0; }
.ai-card { background: var(--c-card); border: 1px solid var(--c-border); border-radius: 0; padding: 14px 16px; }
.ai-card-head { display: flex; align-items: center; gap: 6px; margin-bottom: 10px; }
.ai-card-body { font-size: 14px; line-height: 22px; color: var(--c-text-sub); }
.ai-card-body :deep(h1), .ai-card-body :deep(h2), .ai-card-body :deep(h3), .ai-card-body :deep(h4) { font-weight: 600; color: var(--c-heading); margin: 12px 0 6px; line-height: 1.4; }
.ai-card-body :deep(h1), .ai-card-body :deep(h2) { font-size: 16px; }
.ai-card-body :deep(h3), .ai-card-body :deep(h4) { font-size: 14px; }
.ai-card-body :deep(p) { margin: 0 0 8px; }
.ai-card-body :deep(ul), .ai-card-body :deep(ol) { margin: 0 0 8px; padding-left: 20px; }
@media (max-width: 1180px) {
  .detail-grid { grid-template-columns: 1fr; }
  .detail-side { position: static; order: -1; }
}
@media (max-width: 768px) { .kpi-row { grid-template-columns: repeat(2, 1fr); } }

.attempt-panel { margin-bottom:16px; background:var(--c-card); border:1px solid var(--c-border); padding:12px 16px; }
.attempt-head { display:flex; align-items:baseline; gap:10px; margin-bottom:8px; }
.attempt-title { font-size:14px; font-weight:600; color:var(--c-heading); }
.attempt-sub { font-size:12px; color:var(--c-text-muted); }
.attempt-row { display:flex; align-items:baseline; gap:12px; flex-wrap:wrap; padding:6px 0; border-top:1px solid var(--c-border); font-size:12px; }
.attempt-no { font-family:'IBM Plex Mono',monospace; font-weight:600; color:var(--c-text); }
.attempt-at { font-family:'IBM Plex Mono',monospace; color:var(--c-text-muted); }
.attempt-ok { color:var(--c-ok-deep); }
.attempt-fail { color:var(--c-danger); }
</style>
