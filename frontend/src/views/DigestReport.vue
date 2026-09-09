<!-- 综合报告详情页（Phase 2：分类分析 + AI 结论） -->
<template>
  <div class="page-container" v-loading="loading">
    <template v-if="digest">
      <!-- ─── 工具栏 ─── -->
      <div style="display:flex;align-items:center;gap:12px;margin-bottom:16px">
        <el-button @click="$router.push('/reports')">← 返回列表</el-button>
        <h2 style="font-weight:700;font-size:16px;margin:0">{{ digest.plan_id ? `计划报告 · ${planTitle}` : `综合巡检${periodLabel}` }}</h2>
        <span class="mono" style="color:var(--c-text-muted)">{{ formatRange(digest) }} · {{ formatTime(digest.created_at) }}</span>
        <el-button type="primary" size="small" @click="exportHTML" style="margin-left:auto">导出 HTML</el-button>
      </div>

      <!-- ─── AI 整体结论（置顶） ─── -->
      <div class="ai-conclusion">
        <div class="ai-conclusion-head">
          <span class="ai-badge">AI</span>
          <span style="font-weight:700;font-size:14px">整体结论</span>
        </div>
        <div class="ai-conclusion-body" v-html="digest.ai_overview || fallbackText" />
      </div>

      <!-- ─── KPI 卡片 ─── -->
      <div class="kpi-row">
        <div class="kpi-card">
          <div class="kpi-num" :style="{ color: scoreColor(digest.overall_avg_score) }">{{ digest.overall_avg_score ?? '—' }}</div>
          <div class="kpi-label">综合评分</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-num" :style="{ color: digest.total_issues ? 'var(--c-danger)' : 'var(--c-ok)' }">{{ digest.total_issues || 0 }}</div>
          <div class="kpi-label">问题总数</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-num">{{ activeCategoryCount }}</div>
          <div class="kpi-label">覆盖维度</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-num">{{ digest.total_hosts || 0 }}</div>
          <div class="kpi-label">主机总数</div>
        </div>
      </div>

      <!-- ─── 分类分析（Phase 2: category_json 存在时渲染） ─── -->
      <div v-if="Object.keys(activeCategories).length" class="section">
        <h3 class="section-title">分类分析 <span style="font-size:11px;font-weight:400;color:var(--c-text-muted)">点击展开详情</span></h3>
        <div class="category-list">
          <div v-for="(cat, key) in activeCategories" :key="key" class="category-row" @click="openCategoryDrawer(String(key), cat)">
            <span class="cat-icon">{{ catIcons[String(key)] || '📊' }}</span>
            <span class="cat-name">{{ cat.label }}</span>
            <span class="cat-score" :style="{ color: scoreColor(cat.score) }">{{ cat.score }}分</span>
            <span class="cat-status" :class="statusClass(cat.score)">{{ statusText(cat.score) }}</span>
            <div class="cat-bar"><div class="cat-bar-fill" :style="{ width: cat.score + '%', background: scoreColor(cat.score) }" /></div>
            <span class="cat-stats">
              {{ cat.healthy }}健康 / {{ cat.warning }}告警 /
              <span :style="{ color: cat.error ? 'var(--c-danger)' : '' }">{{ cat.error }}错误</span> /
              <span :style="{ color: cat.critical ? 'var(--c-danger)' : '' }">{{ cat.critical }}严重</span>
            </span>
            <span class="cat-arrow">▸</span>
          </div>
        </div>
      </div>

      <!-- ─── 各巡检计划统计（折叠） ─── -->
      <el-collapse class="section" v-if="digest.children?.length">
        <el-collapse-item title="各巡检计划统计明细">
          <el-table :data="digest.children" size="small" stripe style="width:100%">
            <el-table-column prop="name" label="巡检计划" min-width="160">
              <template #default="{ row }"><span style="font-weight:500">{{ row.name }}</span></template>
            </el-table-column>
            <el-table-column label="评分" width="80" align="center">
              <template #default="{ row }">
                <span :style="{ color: scoreColor(row.avg_score), fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }">{{ row.avg_score ?? '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="环比" width="80" align="center">
              <template #default="{ row }">
                <span v-if="row.score_delta != null" :style="{ color: row.score_delta > 0 ? 'var(--c-ok)' : row.score_delta < 0 ? 'var(--c-danger)' : '#999', fontWeight: 600, fontFamily: 'JetBrains Mono, monospace', fontSize: '12px' }">
                  {{ row.score_delta > 0 ? '+' : '' }}{{ row.score_delta }}
                </span>
                <span v-else style="color:#ccc">—</span>
              </template>
            </el-table-column>
            <el-table-column label="主机" width="70" align="center"><template #default="{ row }"><span class="mono">{{ row.total_hosts || 0 }}</span></template></el-table-column>
            <el-table-column label="问题" width="70" align="center"><template #default="{ row }"><span :style="{ color: row.total_issues ? 'var(--c-warning)' : 'var(--c-ok)', fontWeight: 600 }">{{ row.total_issues || 0 }}</span></template></el-table-column>
            <el-table-column label="已恢复" width="70" align="center"><template #default="{ row }"><span class="mono" style="color:var(--c-ok)">{{ row.recovered_count || 0 }}</span></template></el-table-column>
            <el-table-column label="单次报告" width="80">
              <template #default="{ row }">
                <el-button v-if="row.has_html" link size="small" type="primary" @click="openSubReport(row)">查看 →</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-collapse-item>
      </el-collapse>

      <!-- ─── 逐日趋势（v1.9.0 全局周/月报：trend_json 逐日直聚；无子报告落库） ─── -->
      <div v-if="isGlobalDigest && trendEntries.length" class="section">
        <h3 class="section-title">
          逐日趋势 <span style="font-size:11px;font-weight:400;color:var(--c-text-muted)">窗口内逐日统计（{{ trendEntries.length }} 个有数据日）</span>
        </h3>
        <el-table :data="trendEntries" size="small" stripe style="width:100%">
          <el-table-column label="日期" min-width="120">
            <template #default="{ row }"><span class="mono">{{ row.date }}</span></template>
          </el-table-column>
          <el-table-column label="均分" width="100" align="center">
            <template #default="{ row }">
              <span :style="{ color: scoreColor(row.avg_score), fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }">{{ row.avg_score ?? '—' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="问题数" width="100" align="center">
            <template #default="{ row }">
              <span :style="{ color: row.total_issues ? 'var(--c-warning)' : 'var(--c-ok)', fontWeight: 600, fontFamily: 'JetBrains Mono, monospace' }">{{ row.total_issues || 0 }}</span>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <div v-else-if="isGlobalDigest && !digest.children?.length" class="section empty-note">
        该报告由逐日直聚生成：统计窗口内暂无逐日巡检数据，且不含历史子报告明细。
      </div>
    </template>
    <el-empty v-else-if="!loading" description="报告不存在" />

    <!-- ─── 分类详情抽屉 ─── -->
    <el-drawer v-model="catDrawerVisible" :title="catDrawerTitle" size="480px" direction="rtl" append-to-body>
      <template v-if="catDrawerData">
        <div class="drawer-summary">
          <div class="drawer-score" :style="{ color: scoreColor(catDrawerData.score) }">{{ catDrawerData.score }}</div>
          <div class="drawer-label">{{ catDrawerData.label }}</div>
          <div class="drawer-sev-bar">
            <span style="color:var(--c-ok)">{{ catDrawerData.healthy }} 健康</span>
            <span style="color:var(--c-warning)">{{ catDrawerData.warning }} 告警</span>
            <span style="color:var(--c-danger)">{{ catDrawerData.error }} 错误</span>
            <span style="color:var(--c-danger)">{{ catDrawerData.critical }} 严重</span>
          </div>
        </div>
        <!-- 关注主机 -->
        <div v-if="catDrawerData.host_stats?.length" style="margin-top:16px">
          <h4 style="font-size:13px;font-weight:700;margin-bottom:8px;color:var(--c-heading)">关注主机</h4>
          <div v-for="h in catDrawerData.host_stats" :key="h.host" class="drawer-host-row">
            <div style="display:flex;justify-content:space-between;align-items:center">
              <span style="font-weight:600;font-size:12px">{{ h.host }}</span>
              <span :style="{ color: scoreColor(h.score), fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }">{{ h.score }}</span>
            </div>
            <div v-if="h.issues?.length" style="font-size:11px;color:var(--c-text-sub);margin-top:4px">
              <span v-for="(iss, i) in h.issues.slice(0, 3)" :key="i" style="display:block;padding:1px 0">{{ iss }}</span>
            </div>
          </div>
        </div>
        <!-- 突出问题 -->
        <div v-if="catDrawerData.top_issues?.length" style="margin-top:16px">
          <h4 style="font-size:13px;font-weight:700;margin-bottom:8px;color:var(--c-heading)">突出问题</h4>
          <div v-for="iss in catDrawerData.top_issues" :key="iss.host + iss.check" class="drawer-issue-row">
            <span :class="'di-sev di-' + iss.severity" />
            <span style="font-weight:500;min-width:80px">{{ iss.host }}</span>
            <span style="color:var(--c-text-sub);flex:1">{{ iss.check }}</span>
            <span style="font-family:'JetBrains Mono',monospace;font-size:12px">{{ iss.value }}{{ iss.unit }}</span>
            <el-tag v-if="iss.has_anomaly" size="small" type="danger" effect="plain" style="margin-left:4px">趋势异常</el-tag>
          </div>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import http from '@/api/http'
import { previewWithAuth, downloadWithAuth } from '@/utils/download'
import { useScoreColor } from '@/composables/useScoreColor'
import { useTimeFormat } from '@/composables/useTimeFormat'

const route = useRoute()
const digestId = Number(route.params.id)
const { scoreColor } = useScoreColor()
const { formatShort, formatFull } = useTimeFormat()
const loading = ref(false)
const digest = ref<any>(null)

const catIcons: Record<string, string> = { infra: '⚡', service: '🔧', capacity: '💾', compute: '⚡', storage: '💾', network: '🌐', custom: '📊' }

const periodLabel = computed(() => ({ daily: '日报', weekly: '周报', monthly: '月报' }[digest.value?.period_type] || ''))

// 计划报告（v1.5.0 双轨）：解析所属计划名作标题
const planName = ref('')
const planTitle = computed(() => planName.value || `计划#${digest.value?.plan_id ?? ''}`)

const activeCategories = computed(() => {
  const cj = digest.value?.category_json
  if (!cj) return {}
  return Object.fromEntries(Object.entries(cj).filter(([_, v]: any) => v.total_checks > 0))
})
const activeCategoryCount = computed(() => Object.keys(activeCategories.value).length)

// v1.9.0 全局周/月报：plan_id=0/缺失；trend_json 为逐日直聚序列（字段 date/avg_score/...）
const isGlobalDigest = computed(() => !digest.value?.plan_id)
const trendEntries = computed(() => {
  const t: any = digest.value?.trend_json
  return Array.isArray(t) ? t.filter((r: any) => r && typeof r.date === 'string') : []
})

const fallbackText = '<p style="color:#999">AI 分析暂不可用，以下为静态汇总数据。请查看各分类维度了解详情。</p>'

function formatRange(d: any) {
  if (!d?.date_start || !d?.date_end) return '—'
  const s = new Date(d.date_start), e = new Date(d.date_end)
  if (d.period_type === 'daily') return formatShort(d.date_end)
  return `${formatShort(d.date_start)} ~ ${formatShort(new Date(e.getTime() - 86400000).toISOString())}`
}
function formatTime(t: string) { return formatFull(t) }

function statusClass(s: number) { return s >= 80 ? 'st-ok' : s >= 60 ? 'st-warn' : 'st-crit' }
function statusText(s: number) { return s >= 80 ? '健康' : s >= 60 ? '告警' : '严重' }

// 导出改用 downloadWithAuth：尊重后端 Content-Disposition 文件名（window.open(blob) 会丢文件名）
function exportHTML() {
  downloadWithAuth(`/digests/${digestId}/export`, localStorage.getItem('patrol_token') || '', `综合巡检报告_${digestId}.html`)
}
function openSubReport(row: any) {
  previewWithAuth(`/digests/${digestId}/attachment/${row.id}?inline=1`, localStorage.getItem('patrol_token') || '')
}

// ─── 分类抽屉 ───
const catDrawerVisible = ref(false)
const catDrawerTitle = ref('')
const catDrawerData = ref<any>(null)
function openCategoryDrawer(key: string, cat: any) {
  catDrawerTitle.value = `${catIcons[key] || '📊'} ${cat.label} · 分类详情`
  catDrawerData.value = cat; catDrawerVisible.value = true
}

onMounted(async () => {
  loading.value = true
  try {
    digest.value = await http.get(`/digests/${digestId}`)
    if (digest.value?.plan_id) {
      try { planName.value = (await http.get(`/report-plans/${digest.value.plan_id}`) as any).name }
      catch { /* 计划已删除时回落 #id */ }
    }
  } finally { loading.value = false }
})
</script>

<style scoped>
.ai-conclusion { background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius:10px;padding:16px 20px;margin-bottom:16px }
.ai-conclusion-head { display:flex;align-items:center;gap:6px;margin-bottom:10px }
.ai-conclusion-body { font-size:13px;line-height:1.8;color:var(--c-text-sub) }
.ai-badge { display:inline-block;padding:1px 6px;border-radius:3px;font-size:9px;font-weight:700;background:#000;color:#fff;letter-spacing:0.5px }

.kpi-row { display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px }
.kpi-card { text-align:center;padding:16px 12px;background:var(--c-card);border:1px solid var(--c-border);border-radius:10px }
.kpi-num { font-size:28px;font-weight:900;font-family:'JetBrains Mono',monospace;line-height:1.2 }
.kpi-label { font-size:11px;color:var(--c-text-muted);margin-top:4px;text-transform:uppercase;letter-spacing:0.5px }

.section { margin-top:16px }
.section-title { font-size:14px;font-weight:700;color:var(--c-heading);margin-bottom:12px;display:flex;align-items:center;gap:8px }
.mono { font-family:'JetBrains Mono',monospace;font-size:12px;color:var(--c-text-sub) }
.empty-note { font-size:12px;color:var(--c-text-muted);text-align:center;padding:24px;background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius:10px }

.category-list { display:flex;flex-direction:column;gap:6px }
.category-row { display:flex;align-items:center;gap:8px;padding:10px 14px;border:1px solid var(--c-border);border-radius:8px;cursor:pointer;transition:all 0.15s }
.category-row:hover { border-color:var(--c-blue);background:var(--c-blue-soft) }
.cat-icon { font-size:18px;flex-shrink:0 }
.cat-name { font-weight:600;font-size:13px;min-width:70px }
.cat-score { font-weight:700;font-family:'JetBrains Mono',monospace;font-size:14px;min-width:45px }
.cat-status { font-size:10px;font-weight:600;padding:2px 8px;border-radius:9999px;border:1px solid transparent;white-space:nowrap }
.st-ok { background:var(--c-ok-soft);color:var(--c-ok) }
.st-warn { background:var(--c-warn-soft);color:var(--c-warning) }
.st-err { background:var(--c-danger-soft);color:var(--c-danger) }
.st-crit { background:var(--c-danger-soft);color:var(--c-danger) }
.cat-bar { flex:1;height:4px;background:var(--c-tag-bg);border-radius:2px;overflow:hidden;min-width:80px }
.cat-bar-fill { height:100%;border-radius:2px;transition:width 0.3s }
.cat-stats { font-size:10px;color:var(--c-text-sub);white-space:nowrap;font-family:'JetBrains Mono',monospace }
.cat-arrow { color:var(--c-text-muted);font-size:14px;flex-shrink:0 }

.drawer-summary { text-align:center;padding:20px;background:var(--c-soft-bg);border-radius:10px;border:1px solid var(--c-border) }
.drawer-score { font-size:42px;font-weight:900;font-family:'JetBrains Mono',monospace }
.drawer-label { font-size:13px;color:var(--c-text-sub);margin-top:4px }
.drawer-sev-bar { display:flex;justify-content:center;gap:16px;margin-top:10px;font-size:12px;font-weight:600 }
.drawer-host-row { padding:10px 0;border-bottom:1px solid var(--c-border) }
.drawer-host-row:last-child { border-bottom:none }
.drawer-issue-row { display:flex;align-items:center;gap:6px;padding:8px 0;font-size:12px;border-bottom:1px solid var(--c-border) }
.drawer-issue-row:last-child { border-bottom:none }
.di-sev { display:inline-block;width:8px;height:8px;border-radius:50%;flex-shrink:0 }
.di-warning { background:var(--c-warning) }
.di-error { background:var(--c-danger) }
.di-critical { background:var(--c-danger) }

@media (max-width:768px) { .kpi-row { grid-template-columns:repeat(2,1fr) } }
</style>
