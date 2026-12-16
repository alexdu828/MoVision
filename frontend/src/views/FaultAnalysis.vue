<template>
  <div class="page-container faults-page">
    <PageHeader title="故障分析" desc="集中归集巡检报告发现的异常问题与 Zabbix 当前活跃告警：统一来源、级别与主机视图，展开可查看处理建议、事件记录并执行 AI 分析。">
      <template #actions>
        <el-button size="small" :loading="loading" @click="loadAll"><el-icon><Refresh /></el-icon>刷新</el-button>
      </template>
    </PageHeader>

    <div class="stat-strip">
      <div class="stat-strip-item">
        <div class="stat-strip-value">{{ unifiedAll.length }}</div>
        <div class="stat-strip-label">问题合计</div>
      </div>
      <div class="stat-strip-item">
        <div class="stat-strip-value">{{ patrolRows.length }}</div>
        <div class="stat-strip-label">巡检报告问题</div>
      </div>
      <div class="stat-strip-item">
        <div class="stat-strip-value">{{ zabbixRows.length }}</div>
        <div class="stat-strip-label">Zabbix 活跃问题</div>
      </div>
      <div class="stat-strip-item">
        <div class="stat-strip-value" :class="{ 'is-danger': highRiskCount > 0 }">{{ highRiskCount }}</div>
        <div class="stat-strip-label">严重 / 高风险</div>
      </div>
      <div class="stat-strip-aside">
        <span class="strip-note">巡检问题统计近 7 天 · Zabbix 为实时活跃告警</span>
      </div>
    </div>

    <el-alert v-if="loadErrors.length" type="warning" :closable="false" show-icon class="source-warn"
      :title="loadErrors.join('；')" />

    <div class="panel-card">
      <div class="panel-card-head">
        <div class="panel-card-title">
          <h2>问题清单</h2>
          <span>{{ filteredRows.length }} 条</span>
        </div>
        <div class="panel-card-tools">
          <el-input v-model="keyword" size="small" clearable placeholder="搜索问题、主机或指标" style="width:220px">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-select v-model="levelFilter" size="small" style="width:132px">
            <el-option label="全部级别" value="all" />
            <el-option label="严重" value="crit" />
            <el-option label="错误 / 较高" value="high" />
            <el-option label="警告" value="warn" />
            <el-option label="信息" value="info" />
          </el-select>
          <div class="seg-group">
            <button type="button" class="seg-btn" :class="{ 'is-active': sourceFilter === 'all' }" @click="sourceFilter = 'all'">全部 <small>{{ unifiedAll.length }}</small></button>
            <button type="button" class="seg-btn" :class="{ 'is-active': sourceFilter === 'patrol' }" @click="sourceFilter = 'patrol'">巡检报告 <small>{{ patrolRows.length }}</small></button>
            <button type="button" class="seg-btn" :class="{ 'is-active': sourceFilter === 'zabbix' }" @click="sourceFilter = 'zabbix'">Zabbix <small>{{ zabbixRows.length }}</small></button>
          </div>
          <el-switch v-model="showNoise" size="small" inline-prompt active-text="显示噪音" inactive-text="折叠噪音" />
        </div>
      </div>

      <el-table ref="tableRef" :data="filteredRows" v-loading="loading" style="width:100%" row-key="key" empty-text="当前没有问题，系统运行良好">
        <el-table-column type="expand" width="44">
          <template #default="{ row }">
            <div class="issue-detail">
              <template v-if="row.source === 'patrol'">
                <div class="detail-grid">
                  <div><span class="detail-label">巡检模板</span><span>{{ row.raw.task_name || '—' }}</span></div>
                  <div><span class="detail-label">主机 / 指标</span><span>{{ row.raw.host_name }} · {{ row.raw.check_name }}</span></div>
                  <div><span class="detail-label">当前值</span><span class="mono">{{ row.raw.current_value }}</span></div>
                  <div><span class="detail-label">发生时间</span><span>{{ row.raw.triggered_at || '—' }}</span></div>
                  <div><span class="detail-label">持续时长</span><span>{{ row.raw.duration_hours != null ? row.raw.duration_hours + ' 小时' : '—' }}</span></div>
                  <div><span class="detail-label">当前状态</span><span>{{ row.raw.is_resolved ? '已恢复' : '未恢复' }}</span></div>
                </div>
                <div class="detail-suggest">
                  <span v-if="row.raw.suggestion_source === 'ai'" class="ai-badge">AI</span>
                  <span class="detail-label">处理建议</span>
                  <span>{{ row.raw.ai_suggestion || row.raw.suggestion || '暂无建议' }}</span>
                </div>
                <div class="detail-actions">
                  <el-button size="small" type="primary" plain @click="goTask(row.raw.task_id)">
                    <el-icon><Document /></el-icon>查看巡检报告
                  </el-button>
                </div>
              </template>

              <template v-else>
                <div class="detail-grid">
                  <div><span class="detail-label">影响主机</span><span>{{ row.hostsText }}</span></div>
                  <div><span class="detail-label">首次发生</span><span>{{ formatTs(row.raw.firstClock) }}</span></div>
                  <div><span class="detail-label">最近发生</span><span>{{ formatTs(row.raw.lastClock) }}</span></div>
                  <div><span class="detail-label">确认情况</span><span>{{ row.raw.acknowledgedCount }}/{{ row.raw.count }} 已确认</span></div>
                </div>
                <div class="detail-events">
                  <div class="detail-label">事件记录</div>
                  <div v-for="ev in row.raw.events" :key="ev.eventid" class="detail-event">
                    <span class="mono">{{ formatTs(ev.clock) }}</span>
                    <span :class="ev.acknowledged ? 'ev-ack' : 'ev-unack'">{{ ev.acknowledged ? '已确认' : '未确认' }}</span>
                    <span class="ev-id">event #{{ ev.eventid }}</span>
                  </div>
                </div>
                <div class="detail-suggest">
                  <template v-if="zabbixAiCache[row.raw.name]">
                    <span v-if="!zabbixAiCache[row.raw.name].error" class="ai-badge">AI</span>
                    <AiSuggestionCard :suggestion="zabbixAiCache[row.raw.name].suggestion"
                      :detail="zabbixAiCache[row.raw.name].detail" variant="card" />
                    <div v-if="!aiCacheConfig.autoTrigger && isStale(row.raw.name)" class="ai-stale-hint">已过期 · 点击「重新分析」刷新</div>
                  </template>
                  <span v-else class="muted">尚未进行 AI 分析，点击下方按钮按需分析</span>
                </div>
                <div class="detail-actions">
                  <el-button size="small" type="primary" plain :loading="aiLoading[row.raw.name]" @click="runZabbixAi(row.raw)">
                    <el-icon><MagicStick /></el-icon>{{ zabbixAiCache[row.raw.name] ? '重新分析' : 'AI 分析' }}
                  </el-button>
                </div>
              </template>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="106">
          <template #default="{ row }">
            <el-tag size="small" :type="row.source === 'patrol' ? 'primary' : 'warning'">{{ row.source === 'patrol' ? '巡检报告' : 'Zabbix' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="级别" width="100">
          <template #default="{ row }"><span class="sev-chip" :class="'sev-' + row.level">{{ row.levelLabel }}</span></template>
        </el-table-column>
        <el-table-column label="问题描述" min-width="320">
          <template #default="{ row }">
            <div class="issue-title">
              {{ row.title }}
              <span v-if="row.source === 'zabbix' && row.raw.count >= 3" class="mini-badge">高频</span>
              <span v-if="row.source === 'zabbix' && row.raw.noise" class="mini-badge noise">噪音</span>
            </div>
            <div class="issue-sub">{{ row.subtitle }}</div>
          </template>
        </el-table-column>
        <el-table-column label="主机 / 对象" min-width="190">
          <template #default="{ row }">
            <template v-if="row.source === 'patrol'">{{ row.raw.host_name || '—' }}</template>
            <template v-else>
              <span v-for="(h, i) in row.raw.hosts.slice(0, 2)" :key="h.hostid || i" class="host-pill">{{ h.name }}</span>
              <el-tooltip v-if="row.raw.hosts.length > 2" :content="row.raw.hosts.slice(2).map((h: any) => h.name).join('、')" placement="top">
                <span class="host-pill more">+{{ row.raw.hosts.length - 2 }}</span>
              </el-tooltip>
              <span v-if="!row.raw.hosts.length" class="muted">—</span>
            </template>
          </template>
        </el-table-column>
        <el-table-column label="数值 / 次数" width="146">
          <template #default="{ row }">
            <template v-if="row.source === 'patrol'">
              <div class="cell-strong">{{ row.raw.current_value }}</div>
              <div class="cell-sub">近 7 天出现 {{ row.raw.alert_count }} 次</div>
            </template>
            <template v-else>
              <div class="cell-strong">×{{ row.raw.count }}</div>
              <div class="cell-sub">已确认 {{ row.raw.acknowledgedCount }}/{{ row.raw.count }}</div>
            </template>
          </template>
        </el-table-column>
        <el-table-column label="发生时间" width="150">
          <template #default="{ row }"><span class="mono muted">{{ row.timeText }}</span></template>
        </el-table-column>
        <el-table-column label="操作" width="116">
          <template #default="{ row }">
            <el-button v-if="row.source === 'patrol'" size="small" link type="primary" @click="goTask(row.raw.task_id)">查看报告</el-button>
            <el-button v-else size="small" link type="primary" :loading="aiLoading[row.raw.name]" @click="analyzeRow(row)">AI 分析</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- Zabbix 当前问题明细：主机组筛选、噪音规则配置、批量 AI 分析与汇总 -->
    <div class="zbx-section">
      <div class="zbx-section-head">
        <h2 class="zbx-section-title">Zabbix 当前问题明细</h2>
        <span class="zbx-section-sub">按问题名聚合 · 支持主机组筛选、噪音规则配置、AI 批量分析与汇总</span>
      </div>
      <ZabbixProblemsPanel />
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { Refresh, Search, MagicStick, Document } from '@element-plus/icons-vue'
import { reportAPI, noiseRuleAPI } from '@/api'
import { zabbixAiCache, aiCacheConfig, isStale } from '@/store/zabbixAiCache'
import AiSuggestionCard from '@/components/AiSuggestionCard.vue'
import ZabbixProblemsPanel from '@/components/ZabbixProblemsPanel.vue'
import { useTimeFormat } from '@/composables/useTimeFormat'

const router = useRouter()
const { formatTs } = useTimeFormat()

const loading = ref(false)
const loadErrors = ref<string[]>([])

const patrolIssues = ref<any[]>([])
const zabbixProblems = ref<any[]>([])

// ─── 噪音规则（与 Reports「Zabbix 当前问题」面板同源同口径）───
const NOISE_RULES_DEFAULT = ['虚拟机未运行', 'VMware Tools 未运行']
const noiseRules = ref<string[]>([])
function isNoise(name: string) {
  const rules = noiseRules.value.length ? noiseRules.value : NOISE_RULES_DEFAULT
  return rules.some((p) => (name || '').includes(p))
}

// ─── Zabbix 按问题名聚合 ───
const zabbixGroups = computed(() => {
  const groups: Record<string, any> = {}
  for (const p of zabbixProblems.value) {
    const key = p.name
    if (!groups[key]) groups[key] = {
      name: p.name, severity: Number(p.severity), severity_label: p.severity_label,
      count: 0, hosts: new Map(), events: [], firstClock: p.clock, lastClock: p.clock, acknowledgedCount: 0,
    }
    const g = groups[key]
    g.count += 1
    for (const h of (p.hosts || [])) { if (h && h.name) g.hosts.set(h.hostid, { hostid: h.hostid, name: h.name }) }
    g.events.push({ eventid: String(p.eventid), clock: p.clock, acknowledged: !!p.acknowledged })
    if (p.clock < g.firstClock) g.firstClock = p.clock
    if (p.clock > g.lastClock) g.lastClock = p.clock
    if (p.acknowledged) g.acknowledgedCount += 1
  }
  return Object.values(groups).map((g: any) => ({
    name: g.name, severity: g.severity, severity_label: g.severity_label, count: g.count,
    hosts: Array.from(g.hosts.values()),
    events: g.events.sort((a: any, b: any) => a.clock - b.clock),
    firstClock: g.firstClock, lastClock: g.lastClock, acknowledgedCount: g.acknowledgedCount,
    noise: isNoise(g.name),
  }))
})

// ─── 统一归一化 ───
interface UnifiedRow {
  key: string
  source: 'patrol' | 'zabbix'
  level: 'crit' | 'high' | 'warn' | 'info'
  levelLabel: string
  title: string
  subtitle: string
  timeText: string
  hostsText: string
  searchText: string
  raw: any
}

const patrolLevel = (sev: string): UnifiedRow['level'] =>
  sev === 'critical' ? 'crit' : sev === 'error' ? 'high' : 'warn'
const zabbixLevel = (sev: number): UnifiedRow['level'] =>
  sev >= 4 ? 'crit' : sev === 3 ? 'high' : sev === 2 ? 'warn' : 'info'
const LEVEL_RANK: Record<string, number> = { crit: 0, high: 1, warn: 2, info: 3 }

const unifiedAll = computed<UnifiedRow[]>(() => {
  const rows: UnifiedRow[] = []
  for (const i of patrolIssues.value) {
    rows.push({
      key: `patrol-${i.id}`,
      source: 'patrol',
      level: patrolLevel(i.severity),
      levelLabel: i.severity_label || '警告',
      title: i.description,
      subtitle: `巡检模板：${i.task_name || '—'}`,
      timeText: i.triggered_at || '—',
      hostsText: i.host_name || '',
      searchText: [i.description, i.host_name, i.check_name, i.task_name, i.suggestion, i.ai_suggestion].filter(Boolean).join(' ').toLowerCase(),
      raw: i,
    })
  }
  for (const g of zabbixGroups.value as any[]) {
    const hostsText = (g.hosts || []).map((h: any) => h.name).join('、')
    rows.push({
      key: `zabbix-${g.name}`,
      source: 'zabbix',
      level: zabbixLevel(g.severity),
      levelLabel: g.severity_label || '未知',
      title: g.name,
      subtitle: `Zabbix 告警 · 影响主机 ${g.hosts.length} 台`,
      timeText: formatTs(g.lastClock),
      hostsText,
      searchText: [g.name, g.severity_label, hostsText].filter(Boolean).join(' ').toLowerCase(),
      raw: { ...g },
    })
  }
  return rows.sort((a, b) => {
    const r = (LEVEL_RANK[a.level] ?? 9) - (LEVEL_RANK[b.level] ?? 9)
    if (r !== 0) return r
    const c = (b.raw.count ?? b.raw.alert_count ?? 0) - (a.raw.count ?? a.raw.alert_count ?? 0)
    if (c !== 0) return c
    return String(b.timeText).localeCompare(String(a.timeText))
  })
})

const patrolRows = computed(() => unifiedAll.value.filter((r) => r.source === 'patrol'))
const zabbixRows = computed(() => unifiedAll.value.filter((r) => r.source === 'zabbix'))
const highRiskCount = computed(() => unifiedAll.value.filter((r) => r.level === 'crit' || r.level === 'high').length)

// ─── 筛选 ───
const keyword = ref('')
const sourceFilter = ref<'all' | 'patrol' | 'zabbix'>('all')
const levelFilter = ref<'all' | UnifiedRow['level']>('all')
const showNoise = ref(false)

const filteredRows = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return unifiedAll.value.filter((r) => {
    if (!showNoise.value && r.source === 'zabbix' && r.raw.noise) return false
    if (sourceFilter.value !== 'all' && r.source !== sourceFilter.value) return false
    if (levelFilter.value !== 'all' && r.level !== levelFilter.value) return false
    if (q && !r.searchText.includes(q)) return false
    return true
  })
})

// ─── Zabbix AI 分析 ───
const aiLoading = ref<Record<string, boolean>>({})
function cacheAiSuccess(id: string, r: any) {
  zabbixAiCache[id] = { suggestion: (r && r.suggestion) || 'AI 未返回有效建议', detail: (r && r.detail) || null, ts: Date.now() }
}
function cacheAiError(id: string, e: any) {
  const detail = e && e.response && e.response.data && e.response.data.detail
  zabbixAiCache[id] = { suggestion: (typeof detail === 'string' && detail) ? detail : 'AI 分析失败，请检查系统设置中的 AI 模型配置', detail: null, ts: Date.now(), error: true }
}
async function runZabbixAi(g: any) {
  const id = g.name
  if (aiLoading.value[id]) return
  aiLoading.value[id] = true
  try {
    const r: any = await reportAPI.analyzeZabbixProblem({
      name: g.name, severity_label: g.severity_label, hosts: g.hosts || [], count: g.count || 1,
    })
    cacheAiSuccess(id, r)
  } catch (e: any) { cacheAiError(id, e) }
  finally { aiLoading.value[id] = false }
}

const tableRef = ref<any>()
function analyzeRow(row: UnifiedRow) {
  tableRef.value?.toggleRowExpansion(row, true)
  runZabbixAi(row.raw)
}

function goTask(taskId: number) {
  if (taskId) router.push(`/tasks/${taskId}`)
}

async function loadAll() {
  loading.value = true
  loadErrors.value = []
  const [patrolRes, zabbixRes, noiseRes] = await Promise.allSettled([
    httpGetRecentIssues(),
    reportAPI.getZabbixProblems(undefined, 100),
    noiseRuleAPI.get(),
  ])
  if (patrolRes.status === 'fulfilled') {
    patrolIssues.value = Array.isArray(patrolRes.value) ? patrolRes.value : ((patrolRes.value as any)?.items ?? [])
  } else {
    patrolIssues.value = []
    loadErrors.value.push('巡检报告问题加载失败，请稍后重试')
  }
  if (zabbixRes.status === 'fulfilled') {
    const data: any = zabbixRes.value
    zabbixProblems.value = data?.items || []
  } else {
    zabbixProblems.value = []
    const detail = (zabbixRes.reason as any)?.response?.data?.detail
    loadErrors.value.push(`Zabbix 当前问题加载失败${detail ? '：' + detail : ''}`)
  }
  if (noiseRes.status === 'fulfilled') {
    const r: any = noiseRes.value
    if (Array.isArray(r?.rules)) noiseRules.value = r.rules
  }
  loading.value = false
}

async function httpGetRecentIssues() {
  const { default: http } = await import('@/api/http')
  return http.get<any, any[]>('/reports/recent-issues', { params: { limit: 100 } })
}

onMounted(loadAll)
</script>

<style scoped>
.faults-page { max-width: none; }
.stat-strip-value.is-danger { color: var(--c-danger); }
.strip-note { font-size: 12px; color: var(--c-text-muted); }
.source-warn { margin-bottom: 14px; }
.zbx-section { margin-top: 20px; }
.zbx-section-head { display: flex; align-items: baseline; gap: 10px; margin-bottom: 10px; }
.zbx-section-title {
  margin: 0; font-family: 'IBM Plex Sans', 'MiSans', -apple-system, 'PingFang SC', 'Microsoft YaHei', sans-serif;
  font-size: 15px; font-weight: 500; line-height: 22px; color: var(--c-heading);
}
.zbx-section-sub { font-size: 12px; color: var(--c-text-muted); }
.mono { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 12px; }
.muted { color: var(--c-text-muted); }
.issue-title { font-weight: 500; color: var(--c-heading); line-height: 20px; word-break: break-word; }
.issue-sub { margin-top: 2px; font-size: 12px; color: var(--c-text-muted); line-height: 18px; }
.mini-badge {
  display: inline-block; margin-left: 6px; padding: 0 6px; height: 18px; line-height: 18px;
  border-radius: 4px; font-size: 11px; font-weight: 500; vertical-align: middle;
  background: var(--c-warn-soft); color: var(--c-warning-text);
}
.mini-badge.noise { background: var(--c-tag-bg); color: var(--c-text-muted); }
.sev-chip {
  display: inline-flex; align-items: center; height: 22px; padding: 0 8px;
  border-radius: 4px; font-size: 12px; font-weight: 500; white-space: nowrap;
}
.sev-crit { background: var(--c-danger-soft); color: var(--c-danger); }
.sev-high { background: var(--sev-high-bg); color: var(--sev-high-fg); }
.sev-warn { background: var(--c-warn-soft); color: var(--c-warning-text); }
.sev-info { background: var(--c-tag-bg); color: var(--c-text-sub); }
.host-pill {
  display: inline-block; margin: 0 4px 2px 0; padding: 0 7px; height: 22px; line-height: 22px;
  border-radius: 4px; font-size: 12px; background: var(--c-tag-bg); color: var(--c-text-sub);
  max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; vertical-align: middle;
}
.host-pill.more { background: var(--c-blue-soft); color: var(--c-blue-deep); cursor: default; }
.cell-strong { font-weight: 600; font-size: 13px; color: var(--c-heading); line-height: 20px; }
.cell-sub { font-size: 12px; color: var(--c-text-muted); line-height: 18px; margin-top: 2px; }

.issue-detail {
  background: var(--c-soft-bg); border: 1px solid var(--c-border); border-radius: 8px;
  padding: 14px 16px; margin: 4px 0;
}
.detail-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 8px 20px;
  font-size: 13px; color: var(--c-text); margin-bottom: 10px;
}
.detail-label {
  display: inline-block; min-width: 64px; margin-right: 8px; font-size: 12px; color: var(--c-text-muted);
}
.detail-suggest { display: flex; align-items: flex-start; flex-wrap: wrap; gap: 6px; font-size: 13px; line-height: 22px; color: var(--c-text-sub); }
.detail-suggest > .detail-label { line-height: 22px; margin-right: 2px; }
.detail-actions { margin-top: 10px; }
.detail-events { margin-bottom: 10px; font-size: 13px; }
.detail-event { display: flex; align-items: center; gap: 12px; padding: 4px 0; border-bottom: 1px dashed var(--c-border); font-size: 12px; }
.detail-event:last-child { border-bottom: none; }
.ev-ack { color: var(--c-ok-deep); font-weight: 600; }
.ev-unack { color: var(--c-danger); font-weight: 600; }
.ev-id { color: var(--c-text-muted); }
.ai-stale-hint { width: 100%; font-size: 12px; color: var(--c-warning-text); }
</style>
