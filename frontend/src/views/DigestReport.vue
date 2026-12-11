<!-- 综合报告详情页（Phase 2：分类分析 + AI 结论） -->
<template>
  <div class="page-container" v-loading="loading">
    <template v-if="digest">
      <!-- ─── 页头：标题 + 元信息 + 操作 ─── -->
      <div class="detail-head">
        <div class="detail-head-main">
          <div class="detail-head-line">
            <el-button @click="$router.push('/reports')">← 返回列表</el-button>
            <h2 class="detail-title">{{ digest.plan_id ? `计划报告 · ${planTitle}` : `综合巡检${periodLabel}` }}</h2>
          </div>
          <p class="detail-meta">
            统计周期 <b>{{ formatRange(digest) }}</b>
            <span class="meta-sep">·</span>生成 {{ formatTime(digest.created_at) }}
            <span v-if="isGlobalDigest" class="meta-sep">·</span><span v-if="isGlobalDigest" class="meta-note">口径：窗口逐日直聚，含手动巡检</span>
          </p>
        </div>
        <el-button type="primary" size="small" @click="exportHTML">导出 HTML</el-button>
      </div>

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
              <div class="kpi-num">{{ digest.total_reports || 0 }}</div>
              <div class="kpi-label">{{ digest.plan_id ? '覆盖模板' : '统计天数' }}</div>
            </div>
          </div>

          <!-- 逐日趋势（全局周/月报主视图，紧跟 KPI） -->
          <div v-if="isGlobalDigest && trendEntries.length" class="panel section">
            <div class="panel-title-row">
              <h3 class="panel-title">逐日趋势</h3>
              <span class="panel-note">{{ trendEntries.length }} 个有数据日 · 日期/均分/问题</span>
            </div>
            <el-table :data="trendEntries" size="small" stripe style="width:100%">
              <el-table-column label="日期" min-width="120">
                <template #default="{ row }"><span class="mono">{{ row.date }}</span></template>
              </el-table-column>
              <el-table-column label="均分" width="110" align="center">
                <template #default="{ row }">
                  <span :style="{ color: scoreColor(row.avg_score), fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }">{{ row.avg_score ?? '—' }}</span>
                </template>
              </el-table-column>
              <el-table-column label="问题数" width="110" align="center">
                <template #default="{ row }">
                  <span :style="{ color: row.total_issues ? 'var(--c-warning)' : 'var(--c-ok)', fontWeight: 600, fontFamily: 'JetBrains Mono, monospace' }">{{ row.total_issues || 0 }}</span>
                </template>
              </el-table-column>
            </el-table>
          </div>

          <!-- 分类分析（行内展开） -->
          <div v-if="Object.keys(activeCategories).length" class="panel section">
            <div class="panel-title-row">
              <h3 class="panel-title">分类分析</h3>
              <span class="panel-note">点击维度行展开详情</span>
            </div>
            <div class="category-list">
              <div v-for="(cat, key) in activeCategories" :key="key" class="category-row"
                :class="{ 'is-open': expandedCatKey === String(key) }"
                :aria-expanded="expandedCatKey === String(key) ? 'true' : 'false'"
                @click="toggleCat(String(key))">
                <div class="cr-top">
                  <span class="cat-icon">{{ catIcons[String(key)] || '📊' }}</span>
                  <span class="cat-name">{{ cat.label }}</span>
                  <span class="cr-spacer"></span>
                  <span class="cat-score" :style="{ color: scoreColor(cat.score) }">{{ cat.score }}<em>分</em></span>
                  <span class="cat-status" :class="statusClass(cat.score)">{{ statusText(cat.score) }}</span>
                  <span class="cat-arrow">▸</span>
                </div>
                <div class="cr-bar" v-if="(cat.healthy + cat.warning + cat.error + cat.critical) > 0">
                  <div class="cr-bar-seg seg-ok" :style="{ flexGrow: cat.healthy || 0 }"></div>
                  <div class="cr-bar-seg seg-warn" :style="{ flexGrow: cat.warning || 0 }"></div>
                  <div class="cr-bar-seg seg-err" :style="{ flexGrow: cat.error || 0 }"></div>
                  <div class="cr-bar-seg seg-crit" :style="{ flexGrow: cat.critical || 0 }"></div>
                </div>
                <div class="cr-counts">
                  <span class="cr-count"><i class="cr-dot c-ok"></i>{{ cat.healthy }} 健康</span>
                  <span class="cr-count"><i class="cr-dot c-warn"></i>{{ cat.warning }} 告警</span>
                  <span class="cr-count"><i class="cr-dot c-err"></i>{{ cat.error }} 错误</span>
                  <span class="cr-count"><i class="cr-dot c-crit"></i>{{ cat.critical }} 严重</span>
                </div>
              </div>
            </div>
            <div v-if="catDetail" class="cat-detail">
              <div class="ds-head">
                <span class="ds-score" :style="{ color: scoreColor(catDetail.score) }">{{ catDetail.score }}<em>分</em></span>
                <span class="ds-label">{{ catDetail.label }}</span>
                <span class="ds-spacer"></span>
                <span class="ds-pill p-ok">{{ catDetail.healthy }} 健康</span>
                <span class="ds-pill p-warn">{{ catDetail.warning }} 告警</span>
                <span class="ds-pill p-err">{{ catDetail.error }} 错误</span>
                <span class="ds-pill p-crit">{{ catDetail.critical }} 严重</span>
              </div>
              <div v-if="catDetail.host_stats?.length" style="margin-top:14px">
                <h4 style="font-size:13px;font-weight:700;margin-bottom:8px">关注主机</h4>
                <div v-for="h in catDetail.host_stats" :key="h.host" class="drawer-host-row">
                  <span style="font-weight:600;font-size:12px">{{ h.host }}</span>
                  <span :style="{ color: scoreColor(h.score), fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', marginLeft: 'auto' }">{{ h.score }}</span>
                  <div v-if="h.issues?.length" style="font-size:11px;color:var(--c-text-sub);margin-top:2px">
                    <span v-for="(iss, i) in h.issues.slice(0, 3)" :key="i" style="display:block">{{ iss }}</span>
                  </div>
                </div>
              </div>
              <div v-if="catDetail.top_issues?.length" style="margin-top:14px">
                <h4 style="font-size:13px;font-weight:700;margin-bottom:8px">突出问题</h4>
                <div v-for="iss in catDetail.top_issues" :key="iss.host + iss.check" class="drawer-issue-row">
                  <span :class="'di-sev di-' + iss.severity" />
                  <span style="font-weight:500">{{ iss.host }}</span>
                  <span style="color:var(--c-text-sub)">{{ iss.check }}</span>
                  <span style="font-family:'JetBrains Mono',monospace;margin-left:auto">{{ iss.value }}{{ iss.unit }}</span>
                </div>
              </div>
            </div>
          </div>

          <!-- 历史子报告（存量周/月报 v1.9.0 前子项） -->
          <el-collapse class="panel section" v-if="digest.children?.length">
            <el-collapse-item title="各巡检计划统计明细（历史子报告）">
              <el-table :data="digest.children" size="small" stripe style="width:100%">
                <el-table-column prop="name" label="巡检计划" min-width="160">
                  <template #default="{ row }"><span style="font-weight:500">{{ row.name }}</span></template>
                </el-table-column>
                <el-table-column label="评分" width="80" align="center">
                  <template #default="{ row }">
                    <span :style="{ color: scoreColor(row.avg_score), fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }">{{ row.avg_score ?? '—' }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="主机" width="70" align="center"><template #default="{ row }"><span class="mono">{{ row.total_hosts || 0 }}</span></template></el-table-column>
                <el-table-column label="问题" width="70" align="center">
                  <template #default="{ row }"><span :style="{ color: row.total_issues ? 'var(--c-warning)' : 'var(--c-ok)', fontWeight: 600 }">{{ row.total_issues || 0 }}</span></template>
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
              <span style="font-weight:700;font-size:13px">整体结论</span>
            </div>
            <div class="ai-card-body" v-html="digest.ai_overview || fallbackText" />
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
// v1.9.2：分类详情行内展开（单开手风琴，替代原右侧抽屉）
const expandedCatKey = ref<string | null>(null)
function toggleCat(key: string) {
  expandedCatKey.value = expandedCatKey.value === key ? null : key
}
const catDetail = computed(() =>
  expandedCatKey.value && activeCategories.value[expandedCatKey.value]
    ? activeCategories.value[expandedCatKey.value]
    : null)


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

/* v1.9.2 分类行内展开 */
.cat-detail { margin:-2px 0 10px; padding:14px; background:var(--c-soft-bg); border:1px solid var(--c-border); border-radius:10px; }
.cat-row.is-open, .category-row.is-open { border-color:var(--c-blue); background:var(--c-blue-soft) }
.cat-row .cat-arrow, .category-row .cat-arrow { transition:transform 0.15s ease; display:inline-block }
.cat-row.is-open .cat-arrow, .category-row.is-open .cat-arrow { transform:rotate(90deg) }



/* v1.9.3 详情页重排：两栏 + 卡片化面板 */
.detail-head { display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:16px }
.detail-head-main { min-width:0 }
.detail-head-line { display:flex;align-items:center;gap:12px }
.detail-title { margin:0;font-family:'Outfit','Inter',sans-serif;font-size:19px;font-weight:700;letter-spacing:-0.01em;color:var(--c-heading) }
.detail-meta { margin:6px 0 0;font-size:12px;color:var(--c-text-muted);display:flex;align-items:center;gap:6px;flex-wrap:wrap }
.meta-sep { color:var(--c-border); }
.detail-grid { display:grid;grid-template-columns:minmax(0,1fr) 360px;gap:16px;align-items:start }
.detail-main { min-width:0 }
.detail-side { position:sticky;top:16px; }
.panel { background:var(--c-card);border:1px solid var(--c-border);border-radius:12px;padding:14px 16px }
.panel-title-row { display:flex;align-items:baseline;gap:8px;margin-bottom:12px }
.panel-title { margin:0;font-size:14px;font-weight:700;color:var(--c-heading) }
.panel-note { font-size:11px;color:var(--c-text-muted) }
.ai-card { background:var(--c-card);border:1px solid var(--c-border);border-radius:12px;padding:14px 16px;box-shadow:0 2px 10px rgba(0,0,0,0.03) }
.ai-card-head { display:flex;align-items:center;gap:6px;margin-bottom:10px }
.ai-card-body { font-size:12.5px;line-height:1.8;color:var(--c-text-sub) }
.kpi-row { display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px }
.kpi-card { text-align:center;padding:14px 10px;background:var(--c-card);border:1px solid var(--c-border);border-radius:12px;box-shadow:0 1px 4px rgba(0,0,0,0.02) }
.section { margin-bottom:16px }
.empty-note { font-size:12px;color:var(--c-text-muted);text-align:center;padding:20px;background:var(--c-soft-bg);border:1px dashed var(--c-border);border-radius:10px }
@media (max-width: 1180px) {
  .detail-grid { grid-template-columns:1fr; }
  .detail-side { position:static; order:-1; }   /* 窄屏 AI 结论回到内容上方 */
  .detail-side .ai-card { margin-bottom:16px; }
}
@media (max-width: 640px) { .kpi-row { grid-template-columns:repeat(2,1fr); } }


/* v1.9.3 分类分析：两段式行排版 + 行式详情头，杜绝单行拥挤 */
.category-row, .cat-row { display:block; gap:0; padding:11px 14px; }
.cat-name { min-width:0; font-size:13.5px; color:var(--c-heading); white-space:nowrap; }
.cat-score { min-width:0; font-size:16px; font-weight:800; }
.cat-score em { font-style:normal; font-size:11px; color:var(--c-text-muted); margin-left:1px; }
.cr-top { display:flex; align-items:center; gap:10px; }
.cr-spacer { flex:1; }
.cat-status { flex-shrink:0; }
.cat-arrow { flex-shrink:0; }
.cr-bar { display:flex; gap:2px; height:6px; border-radius:3px; overflow:hidden; background:var(--c-tag-bg); margin:10px 0 7px; }
.cr-bar-seg { height:100%; min-width:0; }
.seg-ok { background:var(--c-ok); } .seg-warn { background:var(--c-warning); }
.seg-err { background:var(--c-danger); } .seg-crit { background:var(--c-danger); }
.cr-counts { display:flex; gap:14px; flex-wrap:wrap; font-size:11px; color:var(--c-text-sub); font-family:'JetBrains Mono',monospace; }
.cr-count { display:inline-flex; align-items:center; gap:5px; }
.cr-dot { width:7px; height:7px; border-radius:50%; display:inline-block; }
.c-ok{background:var(--c-ok)} .c-warn{background:var(--c-warning)} .c-err{background:var(--c-danger)} .c-crit{background:var(--c-danger)}
.ds-head { display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:11px 14px; background:var(--c-soft-bg); border:1px solid var(--c-border); border-radius:10px; }
.ds-score { font-size:24px; font-weight:900; font-family:'JetBrains Mono',monospace; line-height:1.1; }
.ds-score em { font-style:normal; font-size:11px; color:var(--c-text-muted); }
.ds-label { font-size:13px; font-weight:600; color:var(--c-text-sub); }
.ds-spacer { flex:1; }
.ds-pill { font-size:11px; font-weight:600; padding:2px 9px; border-radius:999px; border:1px solid transparent; white-space:nowrap; font-family:'JetBrains Mono',monospace; }
.p-ok{color:var(--c-ok);background:var(--c-ok-soft)} .p-warn{color:var(--c-warning);background:var(--c-warn-soft)}
.p-err{color:var(--c-danger);background:var(--c-danger-soft)} .p-crit{color:var(--c-danger);background:var(--c-danger-soft)}
/* 明细行：主机行 flex（分数贴右）+ 问题行省略号防挤 */
.cat-detail .drawer-host-row { display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; padding:9px 0; }
.cat-detail .drawer-host-row > div { flex-basis:100%; padding-left:0; }
.cat-detail .drawer-issue-row > span:nth-child(2) { white-space:nowrap; }
.cat-detail .drawer-issue-row > span:nth-child(3) { flex:1; min-width:140px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.cat-detail .drawer-issue-row > span:last-child { white-space:nowrap; }
@media (max-width:640px){ .cr-counts { gap:10px; } }

</style>
