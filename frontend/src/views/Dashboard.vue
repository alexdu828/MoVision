<template>
  <div class="page-container">
    <!-- 页面标题（Figma: h1 + 说明） -->
    <div class="page-head">
      <div>
        <h1 class="page-title">巡检概览</h1>
        <p class="page-sub">Zabbix 智能巡检平台 · 实时数据更新</p>
      </div>
    </div>

    <!-- KPI 指标卡（Figma: 语义色光晕卡片 + Outfit 大数字 + 状态徽章） -->
    <div class="kpi-grid">
      <div class="kpi" :class="kpi1.cls">
        <span class="kpi-glow" />
        <div class="kpi-label">{{ kpi1.label }}</div>
        <div class="kpi-value">{{ kpi1.text }}</div>
        <span class="kpi-badge"><i />{{ kpi1.badge }}</span>
        <div class="kpi-sub">{{ kpi1.sub }}</div>
      </div>
      <div class="kpi" :class="kpi2.cls">
        <span class="kpi-glow" />
        <div class="kpi-label">{{ kpi2.label }}</div>
        <div class="kpi-value">{{ kpi2.text }}</div>
        <span class="kpi-badge"><i />{{ kpi2.badge }}</span>
        <div class="kpi-sub">{{ kpi2.sub }}</div>
      </div>
      <div class="kpi" :class="kpi3.cls">
        <span class="kpi-glow" />
        <div class="kpi-label">{{ kpi3.label }}</div>
        <div class="kpi-value">{{ kpi3.text }}</div>
        <span class="kpi-badge"><i />{{ kpi3.badge }}</span>
        <div class="kpi-sub">{{ kpi3.sub }}</div>
      </div>
      <div class="kpi" :class="kpi4.cls">
        <span class="kpi-glow" />
        <div class="kpi-label">{{ kpi4.label }}</div>
        <div class="kpi-value">{{ kpi4.text }}</div>
        <span class="kpi-badge"><i />{{ kpi4.badge }}</span>
        <div class="kpi-sub">{{ kpi4.sub }}</div>
      </div>
    </div>

    <!-- 图表行：左侧趋势 / 右侧最新巡检 + 今日报告 -->
    <div class="dash-grid">
      <div class="panel">
        <div class="panel-head">
          <div>
            <div class="panel-title">健康度趋势</div>
            <div class="panel-sub">近 7 日综合评分 · 参考线：正常 ≥80 / 告警 ≥60</div>
          </div>
        </div>
        <div class="panel-body">
          <div v-loading="loading" ref="trendChartRef" style="width:100%;height:260px"></div>
          <div class="trend-legend" v-if="scoreData.trend?.length">
            <span class="lg"><i class="lg-line" style="background:#4F6BED" />实际评分</span>
            <span class="lg"><i class="lg-line" style="background:#22D3A5" />健康线 ≥80</span>
            <span class="lg"><i class="lg-line" style="background:#F59E0B" />告警线 ≥60</span>
          </div>
        </div>
      </div>

      <div class="rail">
        <!-- 最新巡检 -->
        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">最新巡检</div>
            <span class="live-chip">实时</span>
          </div>
          <div class="panel-body" v-if="latestTask">
            <div class="kv-row">
              <span class="kv-k">任务名称</span>
              <span class="kv-v">{{ latestTask.template_name }}</span>
            </div>
            <div class="kv-row">
              <span class="kv-k">执行时间</span>
              <span class="kv-v">{{ formatTime(latestTask._time || latestTask.finished_at) }}</span>
            </div>
            <div class="kv-row">
              <span class="kv-k">巡检主机</span>
              <span class="kv-v">{{ latestTask.total_hosts ?? 0 }} 台</span>
            </div>
            <div class="kv-row">
              <span class="kv-k">评分</span>
              <span class="score-pill">
                <i class="sp-bar"><b :style="{ width: (latestTask.overall_score ?? 0) + '%', background: scoreHex(latestTask.overall_score) }" /></i>
                <span class="sp-num" :style="{ color: scoreHex(latestTask.overall_score) }">{{ latestTask.overall_score ?? '—' }}</span>
              </span>
            </div>
            <button class="ghost-btn" @click="openReport(latestTask)">查看完整报告 →</button>
          </div>
          <div class="panel-body empty" v-else>暂无巡检记录</div>
        </div>

        <!-- 今日报告（v1.8.0 双轨总览） -->
        <div class="panel" v-if="overview">
          <div class="panel-head">
            <div class="panel-title">今日报告</div>
            <span class="panel-sub">{{ overview.date }}</span>
          </div>
          <div class="panel-body">
            <div class="mini-stats">
              <div class="mini-stat">
                <b>{{ overview.plans_enabled }}</b>
                <span>启用计划</span>
              </div>
              <div class="mini-stat">
                <b>{{ overview.jobs_enabled }}</b>
                <span>执行任务</span>
              </div>
              <div class="mini-stat">
                <b>{{ overview.expected_today.length }}</b>
                <span>今日应发</span>
              </div>
            </div>
            <div class="ov-lines" v-if="overview.expected_today.length">
              <div v-for="p in overview.expected_today.slice(0, 5)" :key="p.plan_id" class="ov-line">
                <span class="ov-dot" :class="p.sent ? 'ok' : 'pending'">{{ p.sent ? '✓' : '○' }}</span>
                <span class="ov-name" :title="p.name">{{ p.name }}</span>
                <span class="ov-time">{{ p.time }}</span>
              </div>
              <div v-if="overview.expected_today.length > 5" class="ov-more">…共 {{ overview.expected_today.length }} 个计划</div>
            </div>
            <div class="ov-foot">
              计划报告已发 <b>{{ overview.sent_today }}</b>/{{ overview.expected_today.length }}
              <template v-if="overview.global_daily.generated">
                · 全局日报 <span class="ov-dot ok" style="margin:0 2px">✓</span>已生成
                <button class="txt-btn" @click="$router.push('/reports/digest/' + overview.global_daily.digest_id)">查看</button>
              </template>
              <template v-else>· 全局日报 <b>{{ overview.global_daily.time }}</b> 生成</template>
            </div>
            <div class="ov-actions">
              <button class="pill-btn" @click="$router.push('/reports')">报告中心 →</button>
              <button class="pill-btn" @click="$router.push('/plans')">管理计划 →</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 近期巡检任务与全局报告 -->
    <div class="panel table-panel">
      <div class="panel-head">
        <div>
          <div class="panel-title">近期巡检与全局报告</div>
          <div class="panel-sub">巡检结果汇总</div>
        </div>
        <button class="brand-btn" @click="$router.push('/templates')">+ 新建巡检</button>
      </div>
      <el-table :data="recentTasks" stripe style="width: 100%" v-loading="loading">
        <el-table-column prop="template_name" label="任务名称" min-width="160">
          <template #default="{ row }">
            <span class="task-name">{{ row.template_name }}</span>
          </template>
        </el-table-column>
        <el-table-column label="类型" width="90" align="center">
          <template #default="{ row }">
            <span :class="['src-tag', 'src-' + row._type]">{{ { daily: '日报', weekly: '周报', monthly: '月报', manual: '手动' }[row._type] }}</span>
          </template>
        </el-table-column>
        <el-table-column label="巡检时间" width="180">
          <template #default="{ row }">
            <span class="mono-cell">
              {{ row._isPeriodic ? (formatDate(row._time) + ' ~ ' + formatDate(row.date_end)) : formatDate(row._time) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="健康评分" width="150">
          <template #default="{ row }">
            <span class="score-pill">
              <i class="sp-bar"><b :style="{ width: (row.overall_score ?? 0) + '%', background: scoreHex(row.overall_score) }" /></i>
              <span class="sp-num" :style="{ color: scoreHex(row.overall_score) }">{{ row.overall_score ?? '—' }}</span>
            </span>
          </template>
        </el-table-column>
        <el-table-column label="巡检主机" width="90" align="center">
          <template #default="{ row }">
            <span class="mono-cell num">{{ row.total_hosts || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="发现问题" width="90" align="center">
          <template #default="{ row }">
            <span class="mono-cell num" :class="issueCountOf(row) ? 'warn-num' : 'ok-num'">{{ issueCountOf(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="严重问题" width="100" align="center">
          <template #default="{ row }">
            <span v-if="row.critical_count" class="crit-chip">{{ row.critical_count }}</span>
            <span v-else class="dash">—</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="80" fixed="right">
          <template #default="{ row }">
            <el-button link @click="openReport(row)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, nextTick, watch } from 'vue'
import { previewWithAuth } from '@/utils/download'
import { useRouter } from 'vue-router'
import * as echarts from 'echarts'
import { inspectionAPI, reportAPI } from '@/api'
import http from '@/api/http'
import { useTheme } from '@/composables/useTheme'
import type { HealthScoreData } from '@/api/types'

function openReport(row: any) {
  // 综合报告跳详情页，巡检报告打开后端 HTML
  if (row._isPeriodic) router.push(`/reports/digest/${row._id}`)
  else previewWithAuth('/reports/export/' + row._id + '?fmt=html', localStorage.getItem('patrol_token') || '')
}

const router = useRouter()
const { isDark } = useTheme()
const loading = ref(false)
const trendChartRef = ref<HTMLElement>()
const recentTasks = ref<any[]>([])
// 今日报告发送状态（v1.8.0 双轨总览）
const overview = ref<any>(null)
const scoreData = ref<HealthScoreData>({
  overall_score: null, level: '暂无数据',
  healthy_count: 0, warning_count: 0, error_count: 0, critical_count: 0,
  total_checks: 0, total_hosts: 0, latest_task_id: null, latest_time: null, trend: [],
})
// 最新巡检只取巡检任务，不取综合报告
const latestTask = computed(() => recentTasks.value.find((t: any) => !t._isPeriodic) || null)

/* ─── 评分 → Sentinel 语义（正常 ≥80 / 告警 ≥60 / 严重 <60） ─── */
function scoreHex(v: any): string {
  if (v == null || isNaN(Number(v))) return 'var(--c-text-muted)'
  const n = Number(v)
  if (n >= 80) return '#22D3A5'
  if (n >= 60) return '#F59E0B'
  return '#F43F5E'
}
function levelName(n: number | null): string {
  if (n == null) return '暂无'
  if (n >= 80) return '正常'
  if (n >= 60) return '告警'
  return '严重'
}
function levelCls(n: number | null): string {
  if (n == null) return 'kpi-muted'
  if (n >= 80) return 'kpi-ok'
  if (n >= 60) return 'kpi-warn'
  return 'kpi-err'
}

const issueTotal = computed(() => (scoreData.value.warning_count || 0) + (scoreData.value.error_count || 0) + (scoreData.value.critical_count || 0))
const kpi1 = computed(() => ({
  cls: levelCls(scoreData.value.overall_score),
  label: '综合健康度',
  text: scoreData.value.overall_score ?? '—',
  badge: levelName(scoreData.value.overall_score),
  sub: '本次巡检综合评分',
}))
const kpi2 = computed(() => ({
  cls: 'kpi-ok',
  label: '健康项',
  text: String(scoreData.value.healthy_count ?? 0),
  badge: '正常',
  sub: '状态正常主机数量',
}))
const kpi3 = computed(() => ({
  cls: 'kpi-warn',
  label: '告警触发',
  text: String(scoreData.value.warning_count ?? 0),
  badge: '告警',
  sub: '当前活跃告警数量',
}))
const kpi4 = computed(() => ({
  cls: issueTotal.value ? 'kpi-err' : 'kpi-ok',
  label: '发现问题',
  text: String(issueTotal.value),
  badge: issueTotal.value ? '严重' : '正常',
  sub: '需关注的异常指标',
}))

function issueCountOf(row: any): number {
  return (row.warning_count || 0) + (row.error_count || 0) + (row.critical_count || 0) + (row.total_issues || 0) || 0
}

function formatTime(t?: string) {
  if (!t) return '—'
  return new Date(t).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function formatDate(t?: string) {
  if (!t) return ''
  const d = new Date(t)
  return (d.getMonth() + 1).toString().padStart(2, '0') + '-' + d.getDate().toString().padStart(2, '0') + ' ' + d.getHours().toString().padStart(2, '0') + ':' + d.getMinutes().toString().padStart(2, '0')
}

async function loadData() {
  loading.value = true
  try {
    const [score, insp, periodicRaw, ov] = await Promise.all([
      reportAPI.getHealthScore(7),
      inspectionAPI.listTasks({ limit: 12 }),
      http.get('/digests?limit=10'),
      http.get('/digests/overview').catch(() => null),
    ])
    overview.value = ov
    scoreData.value = score
    const periodic = periodicRaw?.items ?? periodicRaw ?? []
    const inspectionRows = (insp || []).map((t: any) => ({
      ...t,
      _type: t.trigger_type ? (t.trigger_type.startsWith('scheduled_') ? t.trigger_type.slice(10) : 'manual') : 'manual',
      _time: t.started_at, _id: t.id, _isPeriodic: false,
    }))
    const periodicRows = (periodic || []).map((t: any) => ({
      template_name: ({ daily: '综合日报', weekly: '综合周报', monthly: '综合月报' }[t.period_type] || t.period_type),
      overall_score: t.overall_avg_score, total_hosts: t.total_hosts,
      warning_count: 0, error_count: 0, critical_count: 0,
      total_issues: t.total_issues || 0,
      _type: t.period_type, _time: t.date_start, _id: t.id, _isPeriodic: true,
      period_type: t.period_type, date_end: t.date_end, created_at: t.created_at,
    }))
    recentTasks.value = [...inspectionRows, ...periodicRows]
      .sort((a: any, b: any) => new Date(b._time || b.created_at || 0).getTime() - new Date(a._time || a.created_at || 0).getTime())
      .slice(0, 12)
  } catch {
    // 错误已在拦截器处理
  } finally {
    loading.value = false
  }
}

let trendChart: any = null
function initTrendChart() {
  if (!trendChartRef.value) return
  if (trendChart) {
    // 主题切换重建时先移除旧的 resize handler 防止泄漏
    const oldHandler = (trendChart as any).__resizeHandler
    if (oldHandler) window.removeEventListener('resize', oldHandler)
    trendChart.dispose()
    trendChart = null
  }
  if (!scoreData.value.trend.length) return
  trendChart = echarts.init(trendChartRef.value)
  const dark = isDark.value
  // Figma 图表配色：主序列 #4F6BED；参考线 80 绿 / 60 琥珀
  const axisColor = dark ? '#4D5E80' : '#94A3B8'
  const gridColor = dark ? 'rgba(139,92,246,0.08)' : 'rgba(15,23,42,0.06)'
  const lineColor = '#4F6BED'
  const areaTop = dark ? 'rgba(79,107,237,0.38)' : 'rgba(79,107,237,0.18)'
  const scores = scoreData.value.trend.map((t: any) => t.score)
  trendChart.setOption({
    tooltip: {
      trigger: 'axis',
      backgroundColor: dark ? 'rgba(10,14,28,0.95)' : 'rgba(255,255,255,0.97)',
      borderColor: dark ? 'rgba(139,92,246,0.35)' : '#E2E8F0',
      borderWidth: 1,
      padding: [10, 14],
      textStyle: { color: dark ? '#E8F0FC' : '#0F172A', fontSize: 12 },
      extraCssText: 'border-radius:12px;box-shadow:0 4px 16px rgba(15,23,42,0.12);backdrop-filter:blur(12px);',
      formatter: (ps: any) => {
        const p = ps[0]
        if (!p) return ''
        const v: number = p.value
        const c = v >= 80 ? '#22D3A5' : v >= 60 ? '#F59E0B' : '#F43F5E'
        const lv = v >= 80 ? '正常' : v >= 60 ? '告警' : '严重'
        const color = dark ? '#7A8AA0' : '#475569'
        return `<div style="font-size:11px;color:${color};margin-bottom:4px">${p.axisValue}</div>` +
          `<div style="font-size:13px;font-weight:600;color:${dark ? '#E8F0FC' : '#0F172A'}">健康度 ` +
          `<b style="color:${c};font-family:'Outfit',sans-serif;font-weight:700">${v} 分</b> · ${lv}</div>`
      },
    },
    grid: { left: 8, right: 16, bottom: 40, top: 16, containLabel: true },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: scoreData.value.trend.map((t: any) => t.date),
      axisLine: { lineStyle: { color: gridColor } },
      axisTick: { show: false },
      axisLabel: {
        rotate: 35,
        hideOverlap: true,
        color: axisColor,
        fontSize: 11,
        // 后端 date 形如 "07-23 11:34"，只留 MM-DD，避免裁切
        formatter: (v: string) => (v && v.length >= 5 ? v.slice(0, 5) : v),
      },
    },
    yAxis: {
      type: 'value',
      min: 0,
      max: 100,
      name: '分',
      nameTextStyle: { color: axisColor, fontSize: 11 },
      axisLabel: { color: axisColor, fontSize: 11 },
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { color: gridColor } },
    },
    series: [{
      type: 'line',
      smooth: true,
      symbol: 'circle',
      symbolSize: 5,
      data: scores,
      lineStyle: { width: 2.5, color: lineColor },
      itemStyle: { color: lineColor, borderColor: dark ? '#080C18' : '#fff', borderWidth: 1.5 },
      areaStyle: {
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: areaTop },
          { offset: 1, color: 'rgba(79,107,237,0)' },
        ]),
      },
      markLine: {
        silent: true,
        symbol: 'none',
        lineStyle: { type: 'dashed', width: 1 },
        data: [
          { yAxis: 80, label: { formatter: '正常 ≥80', position: 'insideEndTop', color: '#22D3A5', fontSize: 11 }, lineStyle: { color: '#22D3A5', opacity: 0.65 } },
          { yAxis: 60, label: { formatter: '告警 ≥60', position: 'insideEndTop', color: '#F59E0B', fontSize: 11 }, lineStyle: { color: '#F59E0B', opacity: 0.55 } },
        ],
      },
    }],
  })
  // 点击趋势数据点下钻到当次巡检任务详情（仅数据点触发，空白区不跳）
  trendChart.on('click', (params: any) => {
    if (params.componentType !== 'series' || params.dataIndex == null) return
    const item = scoreData.value.trend[params.dataIndex]
    if (item?.id != null) router.push(`/tasks/${item.id}`)
  })
  // 记录 resize handler 引用，onUnmounted 中移除
  const onResize = () => trendChart && trendChart.resize()
  window.addEventListener('resize', onResize)
  ;(trendChart as any).__resizeHandler = onResize
}

// 主题切换时重渲染趋势图（销毁重建以套用新的坐标/分隔线配色）
watch(() => isDark.value, () => nextTick(initTrendChart))

onMounted(async () => {
  await loadData()
  nextTick(initTrendChart)
})

onUnmounted(() => {
  if (trendChart) {
    const handler = (trendChart as any).__resizeHandler
    if (handler) window.removeEventListener('resize', handler)
    trendChart.dispose()
    trendChart = null
  }
})
</script>

<style scoped>
.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  margin-bottom: 18px;
}
.page-title {
  font-family: 'Outfit', 'Inter', sans-serif;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--c-heading);
  line-height: 1.2;
}
.page-sub { font-size: 11px; color: var(--c-text-muted); margin-top: 4px; }

/* ─── KPI 指标卡 ─── */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 16px;
  margin-bottom: 16px;
}
.kpi {
  position: relative;
  overflow: hidden;
  border-radius: 18px;
  padding: 18px 20px 14px;
  background: var(--c-card);
  border: 1px solid var(--c-border);
  transition: border-color 0.2s, box-shadow 0.2s;
}
.kpi:hover { border-color: var(--c-active-border); }
.kpi-ok    { background: var(--c-ok-soft);     border-color: var(--c-tag-ok-border, rgba(34,211,165,0.3)); }
.kpi-warn  { background: var(--c-warn-soft);   border-color: var(--c-tag-warning-border, rgba(245,158,11,0.3)); }
.kpi-err   { background: var(--c-danger-soft); border-color: var(--c-tag-danger-border, rgba(244,63,94,0.3)); }
.kpi-muted { background: var(--c-soft-bg);     border-color: var(--c-border); }
[data-theme="dark"] .kpi { background: var(--c-card); }

.kpi-glow {
  position: absolute;
  top: 0; right: 0;
  width: 96px; height: 96px;
  border-radius: 50%;
  filter: blur(44px);
  opacity: 0.22;
  pointer-events: none;
  transform: translate(38%, -38%);
}
.kpi-ok .kpi-glow    { background: var(--c-ok); }
.kpi-warn .kpi-glow  { background: var(--c-warning); }
.kpi-err .kpi-glow   { background: var(--c-danger); }
.kpi-muted .kpi-glow { display: none; }

.kpi-label {
  font-size: 11px;
  color: var(--c-text-muted);
  letter-spacing: 0.05em;
  text-transform: uppercase;
  margin-bottom: 10px;
}
.kpi-value {
  font-family: 'Outfit', sans-serif;
  font-size: 46px;
  font-weight: 800;
  line-height: 1;
  letter-spacing: -0.03em;
}
.kpi-ok .kpi-value    { color: var(--c-ok); }
.kpi-warn .kpi-value  { color: var(--c-warning); }
.kpi-err .kpi-value   { color: var(--c-danger); }
.kpi-muted .kpi-value { color: var(--c-text-muted); }

.kpi-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 12px;
  padding: 3px 10px;
  border-radius: 9999px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  border: 1px solid currentColor;
}
.kpi-ok .kpi-badge    { color: var(--c-ok);     background: color-mix(in srgb, var(--c-ok) 12%, transparent); }
.kpi-warn .kpi-badge  { color: var(--c-warning); background: color-mix(in srgb, var(--c-warning) 12%, transparent); }
.kpi-err .kpi-badge   { color: var(--c-danger);  background: color-mix(in srgb, var(--c-danger) 12%, transparent); }
.kpi-muted .kpi-badge { color: var(--c-text-muted); background: transparent; }
.kpi-badge i {
  width: 5px; height: 5px;
  border-radius: 50%;
  background: currentColor;
}
.kpi-sub {
  margin-top: 8px;
  font-size: 11px;
  color: var(--c-text-muted);
}

/* ─── 图表行 ─── */
.dash-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 336px;
  gap: 16px;
  margin-bottom: 16px;
  align-items: start;
}
.rail {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.panel {
  background: var(--c-card);
  border: 1px solid var(--c-border);
  border-radius: 18px;
  overflow: hidden;
  box-shadow: 0 1px 3px rgba(0,0,0,0.04);
}
[data-theme="dark"] .panel {
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  box-shadow: 0 4px 24px rgba(0,0,0,0.4);
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 16px 20px;
  border-bottom: 1px solid var(--c-border);
}
.panel-title {
  font-family: 'Outfit', 'Inter', sans-serif;
  font-size: 15px;
  font-weight: 600;
  color: var(--c-heading);
}
.panel-sub { font-size: 11px; color: var(--c-text-muted); margin-top: 2px; }
.panel-body { padding: 16px 20px; }
.panel-body.empty { text-align: center; color: var(--c-text-muted); font-size: 13px; padding: 28px; }

.live-chip {
  padding: 3px 10px;
  border-radius: 9999px;
  font-size: 11px;
  font-weight: 600;
  color: var(--c-blue);
  background: var(--c-blue-soft);
  border: 1px solid var(--c-blue-mid);
}

/* 趋势图例 */
.trend-legend {
  display: flex;
  gap: 16px;
  margin-top: 6px;
}
.lg { display: inline-flex; align-items: center; gap: 5px; font-size: 11px; color: var(--c-text-muted); }
.lg-line { width: 18px; height: 2px; border-radius: 1px; display: inline-block; }

/* 最新巡检 KV */
.kv-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 7px 0;
  border-bottom: 1px solid var(--c-border);
}
.kv-k { font-size: 12px; color: var(--c-text-muted); }
.kv-v { font-size: 12px; color: var(--c-text); font-weight: 500; }

.ghost-btn {
  margin-top: 14px;
  width: 100%;
  padding: 9px 0;
  border-radius: 10px;
  cursor: pointer;
  font-family: 'Outfit', 'Inter', sans-serif;
  font-size: 12px;
  font-weight: 600;
  background: var(--c-blue-soft);
  border: 1px solid var(--c-blue-mid);
  color: var(--c-blue);
  transition: all 0.15s;
}
.ghost-btn:hover { box-shadow: 0 0 12px rgba(129,140,248,0.25); }

/* 今日报告 */
.mini-stats {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
  margin-bottom: 12px;
}
.mini-stat {
  text-align: center;
  padding: 10px 6px;
  border-radius: 10px;
  background: var(--c-blue-soft);
  border: 1px solid var(--c-border);
}
.mini-stat b {
  display: block;
  font-family: 'Outfit', sans-serif;
  font-size: 20px;
  font-weight: 700;
  color: var(--c-blue);
  line-height: 1.2;
}
.mini-stat span { font-size: 10px; color: var(--c-text-muted); }
.ov-lines { display: flex; flex-direction: column; gap: 2px; }
.ov-line { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--c-text-sub); }
.ov-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ov-time { font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--c-text-muted); }
.ov-more { font-size: 11px; color: var(--c-text-muted); }
.ov-dot { font-weight: 700; }
.ov-dot.ok { color: var(--c-ok); }
.ov-dot.pending { color: var(--c-warning); }
.ov-foot {
  margin-top: 10px;
  font-size: 12px;
  color: var(--c-text-sub);
  line-height: 1.8;
}
.ov-foot b { color: var(--c-text); }
.txt-btn {
  border: none;
  background: none;
  padding: 0 4px;
  font-size: 12px;
  color: var(--c-blue);
  cursor: pointer;
}
.ov-actions { display: flex; gap: 8px; margin-top: 10px; }
.pill-btn {
  flex: 1;
  padding: 6px 0;
  border-radius: 8px;
  cursor: pointer;
  font-size: 11px;
  font-weight: 500;
  background: var(--c-blue-soft);
  border: 1px solid var(--c-blue-mid);
  color: var(--c-blue);
}

/* ─── 近期巡检表格 ─── */
.table-panel { margin-bottom: 4px; }
.task-name { font-weight: 600; color: var(--c-text); }
.mono-cell {
  font-family: 'JetBrains Mono', monospace;
  font-size: 12px;
  color: var(--c-text-sub);
}
.mono-cell.num { font-weight: 600; color: var(--c-text-secondary); }
.warn-num { color: var(--c-warning); font-weight: 700; }
.ok-num { color: var(--c-ok); font-weight: 700; }
.dash { color: var(--c-ok); font-size: 12px; }

.src-tag {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 9999px;
  font-size: 11px;
  font-weight: 500;
  letter-spacing: 0.03em;
  background: var(--c-blue-soft);
  border: 1px solid var(--c-blue-mid);
  color: var(--c-blue);
}
.src-manual { background: var(--c-purple-soft); border-color: var(--c-tag-info-border, rgba(139,92,246,0.25)); color: var(--c-purple); }

/* 健康评分胶囊（Figma ScorePill） */
.score-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  max-width: 150px;
}
.sp-bar {
  flex: 1;
  height: 4px;
  border-radius: 9999px;
  background: var(--c-border);
  overflow: hidden;
}
[data-theme="dark"] .sp-bar { background: rgba(255,255,255,0.07); }
.sp-bar b {
  display: block;
  height: 100%;
  border-radius: 9999px;
  transition: width 0.3s ease;
}
.sp-num {
  font-family: 'Outfit', sans-serif;
  font-weight: 700;
  font-size: 13px;
  min-width: 22px;
  text-align: right;
}
.crit-chip {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 8px;
  font-family: 'Outfit', sans-serif;
  font-size: 12px;
  font-weight: 700;
  color: var(--c-danger);
  background: var(--c-danger-soft);
  border: 1px solid var(--c-tag-danger-border, rgba(244,63,94,0.3));
}

.brand-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 16px;
  border: none;
  border-radius: 10px;
  cursor: pointer;
  font-family: 'Outfit', 'Inter', sans-serif;
  font-size: 12px;
  font-weight: 600;
  color: #fff;
  background: var(--gradient-brand);
  box-shadow: var(--shadow-glow-primary);
}
.brand-btn:hover { filter: brightness(1.06); }

@media (max-width: 1180px) {
  .kpi-grid { grid-template-columns: repeat(2, 1fr); }
  .dash-grid { grid-template-columns: 1fr; }
}
@media (max-width: 560px) {
  .kpi-grid { grid-template-columns: 1fr; }
}
</style>
