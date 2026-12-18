<!-- 综合报告详情页（Phase 2：分类分析 + AI 结论） -->
<template>
  <div class="page-container" v-loading="loading">
    <template v-if="digest">
      <!-- ─── 页头：标题 + 元信息 + 操作（与巡检计划页同构） ─── -->
      <PageHeader :title="digest.plan_id ? `计划报告 · ${planTitle}` : `综合巡检${periodLabel}`" :desc="headDesc">
        <template #actions>
          <el-button size="small" @click="$router.push('/reports')"><el-icon><ArrowLeft /></el-icon>返回列表</el-button>
          <el-button size="small" type="primary" @click="exportHTML">导出 HTML</el-button>
        </template>
      </PageHeader>

      <!-- ─── 两栏：主内容 + 右侧 AI 结论（大屏 sticky） ─── -->
      <div class="detail-grid">
        <div class="detail-main">
          <!-- KPI 概览（标签按轨道语义化） -->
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

          <!-- 逐日趋势（全局周/月报主视图，紧跟 KPI） -->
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

          <!-- 分类分析（行内展开） -->
          <CategoryAnalysis :category-json="digest.category_json" variant="panel" />

          <!-- 历史子报告（存量周/月报 v1.9.0 前子项） -->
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

        <!-- 右侧：AI 整体结论（sticky） -->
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
import { ref, computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import http from '@/api/http'
import { previewWithAuth, downloadWithAuth } from '@/utils/download'
import { sanitizeHtml } from '@/utils/sanitize'
import { useScoreColor } from '@/composables/useScoreColor'
import { useTimeFormat } from '@/composables/useTimeFormat'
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
  trend_json?: unknown
  category_json?: Record<string, CategoryStat> | null
  ai_overview?: string
  children?: DigestChild[]
  overall_avg_score?: number
  total_hosts?: number
  total_reports?: number
  total_issues?: number
}
interface TrendEntry { date: string; avg_score?: number }

const route = useRoute()
const digestId = Number(route.params.id)
const { scoreColor } = useScoreColor()
const { formatFull, formatRange } = useTimeFormat()
const loading = ref(false)
const digest = ref<DigestDetail | null>(null)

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

// 导出改用 downloadWithAuth：尊重后端 Content-Disposition 文件名（window.open(blob) 会丢文件名）
function exportHTML() {
  downloadWithAuth(`/digests/${digestId}/export`, localStorage.getItem('patrol_token') || '', `综合巡检报告_${digestId}.html`)
}
function openSubReport(row: DigestChild) {
  previewWithAuth(`/digests/${digestId}/attachment/${row.id}?inline=1`, localStorage.getItem('patrol_token') || '')
}


onMounted(async () => {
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
</script>

<style scoped>
.kpi-row { display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px }
.kpi-label { font-size:12px;line-height:18px;color:var(--c-text-muted);margin-top:4px;letter-spacing:0.32px }
.kpi-card { text-align:center;padding:16px 12px;background:var(--c-card);border:1px solid var(--c-border);border-radius: 0 }
.kpi-num { font-size:28px;font-weight:600;font-family:'IBM Plex Sans','MiSans',sans-serif;line-height:36px }

.section { margin-top:16px }
.section-title { font-size:16px;line-height:24px;font-weight: 500;color:var(--c-heading);margin-bottom:12px;display:flex;align-items:center;gap:8px }
.mono { font-family:'IBM Plex Mono',monospace;font-size:12px;color:var(--c-text-sub) }
.empty-note { font-size:14px;color:var(--c-text-muted);text-align:center;padding:24px;background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius: 0 }


@media (max-width:768px) { .kpi-row { grid-template-columns:repeat(2,1fr) } }




/* v1.9.3 详情页重排：两栏 + 卡片化面板 */
.detail-grid { display:grid;grid-template-columns:minmax(0,1fr) 360px;gap:16px;align-items:start }
.detail-main { min-width:0 }
.detail-side { position:sticky;top:16px; }
.panel { background:var(--c-card);border:1px solid var(--c-border);border-radius: 0;padding:14px 16px }
.panel-title-row { display:flex;align-items:baseline;gap:8px;margin-bottom:12px }
.panel-title { margin:0;font-size:16px;line-height:24px;font-weight: 500;color:var(--c-heading) }
.panel-note { font-size:12px;color:var(--c-text-muted) }
.ai-card { background:var(--c-card);border:1px solid var(--c-border);border-radius: 0;padding:14px 16px } /* Carbon 扁平：阴影仅浮动层（P2 决策） */
.ai-card-head { display:flex;align-items:center;gap:6px;margin-bottom:10px }
.ai-card-body { font-size:14px;line-height:22px;color:var(--c-text-sub) }
.ai-card-body :deep(h1),.ai-card-body :deep(h2),.ai-card-body :deep(h3),.ai-card-body :deep(h4) { font-weight:600;color:var(--c-heading);margin:12px 0 6px;line-height:1.4 }
.ai-card-body :deep(h1) { font-size:16px } .ai-card-body :deep(h2) { font-size:16px } .ai-card-body :deep(h3),.ai-card-body :deep(h4) { font-size:14px }
.ai-card-body :deep(p) { margin:0 0 8px } .ai-card-body :deep(ul),.ai-card-body :deep(ol) { margin:0 0 8px; padding-left:20px }
.kpi-row { display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px }
.kpi-label { font-size:12px;line-height:18px;color:var(--c-text-muted);margin-top:4px;letter-spacing:0.32px }
.kpi-card { text-align:center;padding:16px 12px 12px;background:var(--c-card);border:1px solid var(--c-border);border-radius: 0 }
.section { margin-bottom:16px }
.empty-note { font-size:14px;color:var(--c-text-muted);text-align:center;padding:20px;background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius: 0 }
@media (max-width: 1180px) {
  .detail-grid { grid-template-columns:1fr; }
  .detail-side { position:static; order:-1; }   /* 窄屏 AI 结论回到内容上方 */
  .detail-side .ai-card { margin-bottom:16px; }
}
@media (max-width: 640px) { .kpi-row { grid-template-columns:repeat(2,1fr); } }



</style>
