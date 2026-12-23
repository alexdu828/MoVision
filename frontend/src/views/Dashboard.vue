<template>
  <div class="page-container">
    <PageHeader title="巡检概览" desc="Zabbix 智能巡检平台 · 实时数据更新">
      <template #actions>
        <el-button size="small" @click="$router.push('/reports')">巡检报告</el-button>
        <el-button type="primary" size="small" @click="$router.push('/templates')">
          <el-icon><Plus /></el-icon>新建巡检
        </el-button>
      </template>
    </PageHeader>
    <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
      title="汇总最新巡检结果、健康度趋势与巡检问题；右侧展示今日计划报告发送进度与近期综合报告。数据随巡检任务与计划发送实时更新。" />

    <!-- KPI 指标卡（Carbon tile：语义色顶条 + 大数字 + 浅底标签） -->
    <div class="kpi-grid">
      <div class="kpi" :class="kpi1.cls">
        <div class="kpi-label">{{ kpi1.label }}</div>
        <div class="kpi-value">{{ kpi1.text }}</div>
        <span class="kpi-badge"><i />{{ kpi1.badge }}</span>
        <div class="kpi-sub">{{ kpi1.sub }}</div>
      </div>
      <div class="kpi" :class="kpi2.cls">
        <div class="kpi-label">{{ kpi2.label }}</div>
        <div class="kpi-value">{{ kpi2.text }}</div>
        <span class="kpi-badge"><i />{{ kpi2.badge }}</span>
        <div class="kpi-sub">{{ kpi2.sub }}</div>
      </div>
      <div class="kpi" :class="kpi3.cls">
        <div class="kpi-label">{{ kpi3.label }}</div>
        <div class="kpi-value">{{ kpi3.text }}</div>
        <span class="kpi-badge"><i />{{ kpi3.badge }}</span>
        <div class="kpi-sub">{{ kpi3.sub }}</div>
      </div>
      <div class="kpi" :class="kpi4.cls">
        <div class="kpi-label">{{ kpi4.label }}</div>
        <div class="kpi-value">{{ kpi4.text }}</div>
        <span class="kpi-badge"><i />{{ kpi4.badge }}</span>
        <div class="kpi-sub">{{ kpi4.sub }}</div>
      </div>
    </div>

    <!-- 图表行：左侧趋势 + 问题数量 / 右侧今日报告 -->
    <div class="dash-grid">
      <div class="dash-left">
        <div class="panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">健康度趋势</div>
              <div class="panel-sub">近 7 日综合评分 · 参考线：{{ scoreThresholds.labels.ok }} ≥{{ scoreThresholds.ok }} / {{ scoreThresholds.labels.warn }} ≥{{ scoreThresholds.warn }}</div>
            </div>
          </div>
          <div class="panel-body">
            <div v-loading="loading" ref="trendChartRef" style="width:100%;height:260px"></div>
            <div class="trend-legend" v-if="scoreData.trend?.length">
              <span class="lg"><i class="lg-line lg-actual" />实际评分</span>
              <span class="lg"><i class="lg-line lg-ok" />{{ scoreThresholds.labels.ok }}线 ≥{{ scoreThresholds.ok }}</span>
              <span class="lg"><i class="lg-line lg-warn" />{{ scoreThresholds.labels.warn }}线 ≥{{ scoreThresholds.warn }}</span>
            </div>
          </div>
        </div>

        <div class="panel trend-risk-panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">趋势风险</div>
              <div class="panel-sub">七类趋势预测 · 连续 3 周期确认 · 含原生/回退溯源</div>
            </div>
          </div>
          <div class="panel-body">
            <div v-if="!trendRisks.length" class="tr-empty">暂无趋势风险</div>
            <div v-for="r in trendRisks" :key="r.id" class="tr-row">
              <span class="tr-level" :class="`tr-${r.risk_level}`">{{ ({ critical: '严重', warning: '警告', notice: '提示' } as Record<string, string>)[r.risk_level] || r.risk_level }}</span>
              <div class="tr-main">
                <div class="tr-name">{{ r.host_name }} · {{ r.check_name || r.trend_label }}</div>
                <div class="tr-meta">
                  {{ r.trend_label }} · 当前 {{ r.current_value ?? '—' }} / 阈值 {{ r.threshold ?? '—' }}
                  <template v-if="r.timeleft_days != null"> · 预计 {{ r.timeleft_days }} 天</template>
                  · {{ r.source === 'zabbix_native' ? `原生 ${r.native_function || r.algorithm}` : `本地 ${r.algorithm}` }}
                  <template v-if="r.confidence != null"> · 置信度 {{ Math.round(r.confidence * 100) }}%</template>
                </div>
                <div v-if="r.fallback_reason" class="tr-fallback">回退原因：{{ r.fallback_reason }}</div>
              </div>
            </div>
          </div>
        </div>
        <div class="panel issue-panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">问题数量</div>
              <div class="panel-sub">最新巡检问题 · 按严重度计数（告警/错误/严重）</div>
            </div>
          </div>
          <div class="panel-body issue-body">
            <div ref="issueChartRef" class="issue-chart"></div>
          </div>
        </div>
      </div>

      <div class="rail">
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
                <span class="ov-dot" :class="p.failed ? 'failed' : p.sent ? 'ok' : 'pending'">{{ p.failed ? '!' : p.sent ? '✓' : '○' }}</span>
                <span class="ov-name" :title="p.name">{{ p.name }}</span>
                <span class="ov-time">{{ p.time }}</span>
              </div>
              <div v-if="overview.expected_today.length > 5" class="ov-more">…共 {{ overview.expected_today.length }} 个计划</div>
            </div>
            <div class="ov-foot">
              计划报告已发 <b>{{ overview.sent_today }}</b>/{{ overview.expected_today.length }}
              <template v-if="overview.failed_today">
                · 未送达 <b class="ov-failed">{{ overview.failed_today }}</b>
              </template>
              <span class="ov-note">全局综合周/月报按周期调度另发</span>
            </div>
            <div class="ov-actions">
              <el-button link type="primary" @click="$router.push('/reports')">报告中心 →</el-button>
              <el-button link @click="$router.push('/plans')">管理计划 →</el-button>
            </div>
          </div>
        </div>

        <!-- 近期综合报告（全局周报/月报）：右栏紧凑列表 -->
        <div class="panel" v-loading="loading">
          <div class="panel-head">
            <div>
              <div class="panel-title">近期综合报告</div>
              <div class="panel-sub">全局周报 / 月报汇总</div>
            </div>
            <el-button link type="primary" size="small" @click="$router.push('/reports')">全部报告 →</el-button>
          </div>
          <div class="panel-body recent-reports" v-if="recentReports.length">
            <router-link
              v-for="row in recentReports.slice(0, 5)"
              :key="row._id"
              :to="`/reports/digest/${row._id}`"
              class="rr-row"
            >
              <div class="rr-top">
                <span class="rr-name">{{ row.template_name }}</span>
                <span :class="['src-tag', 'src-' + row._type]">{{ ({ weekly: '周报', monthly: '月报' } as Record<string, string>)[row._type] || '综合报告' }}</span>
              </div>
              <div class="rr-meta">
                <span class="rr-period">{{ formatDate(row._time) }} ~ {{ formatDate(row.date_end, -1) }}</span>
                <span class="score-pill">
                  <i class="sp-bar"><b :style="{ width: (row.overall_score ?? 0) + '%', background: scoreHex(row.overall_score) }" /></i>
                  <span class="sp-num" :style="{ color: scoreColor(row.overall_score) }">{{ row.overall_score ?? '—' }}</span>
                </span>
              </div>
              <div class="rr-foot">
                <span>主机 <b class="rr-num">{{ row.total_hosts || 0 }}</b></span>
                <span>问题 <b class="rr-num" :class="row.issueCount ? 'warn-num' : 'ok-num'">{{ row.issueCount }}</b></span>
              </div>
            </router-link>
            <div v-if="recentReports.length > 5" class="rr-more">…共 {{ recentReports.length }} 份报告</div>
          </div>
          <div class="panel-body empty" v-else>暂无全局综合报告（周报/月报）</div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, nextTick, watch } from 'vue'
import { useRouter } from 'vue-router'
// echarts 按需引入（全量 import ~1MB → 仅折线图所需模块）
import * as echarts from 'echarts/core'
import { LineChart, BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkLineComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer])
import { reportAPI } from '@/api/reports'
import PageHeader from '@/components/PageHeader.vue'
import http from '@/api/http'
import { useTheme } from '@/composables/useTheme'
import { getScoreThresholds, useScoreColor } from '@/composables/useScoreColor'
import { useTimeFormat } from '@/composables/useTimeFormat'
import type { HealthScoreData, TrendRisk } from '@/api/types'

interface DigestOverviewItem {
  id: number
  period_type: string
  overall_avg_score?: number
  total_hosts?: number
  total_issues?: number
  date_start?: string
  date_end?: string
  created_at?: string
}
interface DigestOverview {
  date: string
  plans_enabled: number
  jobs_enabled: number
  sent_today: number
  failed_today?: number
  expected_today: { plan_id: number; name: string; time: string; sent: boolean; failed?: boolean }[]
}
interface RecentReport {
  template_name: string
  overall_score?: number
  total_hosts?: number
  issueCount: number
  _type: string
  _time?: string
  _id: number
  period_type: string
  date_end?: string
  created_at?: string
}
type ChartInstance = ReturnType<typeof echarts.init> & { __resizeHandler?: () => void }
interface PieParam { name?: string; value?: string | number; axisValue?: string }

const router = useRouter()
const { isDark } = useTheme()
const { scoreHex, scoreColor, scoreLevel, scoreCls, scoreBand } = useScoreColor()
const scoreThresholds = computed(() => getScoreThresholds())
const { formatDate } = useTimeFormat()
// Dashboard KPI 徽章文案（暂无），分级口径与 composable 一致
const KPI_LABELS = { none: '暂无' } as const
const loading = ref(false)
const trendChartRef = ref<HTMLElement>()
const issueChartRef = ref<HTMLElement>()
const recentReports = ref<RecentReport[]>([])
// 今日报告发送状态（v1.8.0 双轨总览）
const overview = ref<DigestOverview | null>(null)
const trendRisks = ref<TrendRisk[]>([])
const scoreData = ref<HealthScoreData>({
  overall_score: null, level: '暂无数据',
  healthy_count: 0, warning_count: 0, error_count: 0, critical_count: 0,
  total_checks: 0, total_hosts: 0, latest_task_id: null, latest_time: null,
  template_count: 0, trend: [],
})

const issueTotal = computed(() => (scoreData.value.warning_count || 0) + (scoreData.value.error_count || 0) + (scoreData.value.critical_count || 0))
const hasChecks = computed(() => (scoreData.value.total_checks || 0) > 0)
const unknownCount = computed(() => {
  const s = scoreData.value
  return Math.max(0, (s.total_checks || 0) - (s.healthy_count || 0) - (s.warning_count || 0) - (s.error_count || 0) - (s.critical_count || 0))
})
const kpi1 = computed(() => ({
  cls: scoreCls(scoreData.value.overall_score),
  label: '综合健康度',
  text: scoreData.value.overall_score ?? '—',
  badge: scoreLevel(scoreData.value.overall_score, KPI_LABELS),
  sub: scoreData.value.template_count
    ? `全部模板最新巡检 · ${scoreData.value.template_count} 个模板`
    : '暂无模板巡检记录',
}))
const kpi2 = computed(() => {
  const healthy = scoreData.value.healthy_count || 0
  const total = scoreData.value.total_checks || 0
  return {
    cls: healthy ? 'kpi-ok' : total ? 'kpi-err' : 'kpi-muted',
    label: '健康项',
    text: String(healthy),
    badge: healthy ? '正常' : total ? '异常' : '暂无',
    sub: total ? `正常检查项 · 共 ${total} 项` : '暂无巡检检查项',
  }
})
const kpi3 = computed(() => {
  const warning = scoreData.value.warning_count || 0
  return {
    cls: !hasChecks.value ? 'kpi-muted' : warning ? 'kpi-warn' : 'kpi-ok',
    label: '告警项',
    text: String(warning),
    badge: !hasChecks.value ? '暂无' : warning ? '告警' : '正常',
    sub: '最新巡检告警检查项',
  }
})
const kpi4 = computed(() => {
  const critical = scoreData.value.critical_count || 0
  const error = scoreData.value.error_count || 0
  const warning = scoreData.value.warning_count || 0
  return {
    cls: !hasChecks.value ? 'kpi-muted' : critical || error ? 'kpi-err' : warning ? 'kpi-warn' : 'kpi-ok',
    label: '发现问题',
    text: String(issueTotal.value),
    badge: !hasChecks.value ? '暂无' : critical ? '严重' : error ? '错误' : warning ? '告警' : '正常',
    sub: unknownCount.value ? `告警/错误/严重检查项 · 未知 ${unknownCount.value} 项` : '告警/错误/严重检查项',
  }
})

async function loadData() {
  loading.value = true
  try {
    const [score, periodicRaw, ov, riskRaw] = await Promise.all([
      reportAPI.getHealthScore(7),
      http.get<unknown, { items?: DigestOverviewItem[] }>('/digests?limit=10'),
      http.get<unknown, DigestOverview | null>('/digests/overview').catch(() => null),
      http.get<unknown, { items?: TrendRisk[] }>('/trends/risks', { params: { limit: 8 } }).catch(() => ({ items: [] })),
    ])
    trendRisks.value = riskRaw?.items || []
    overview.value = ov
    scoreData.value = score
    const periodic = periodicRaw?.items ?? []
    recentReports.value = periodic.map((t): RecentReport => ({
      // v1.9.0：全局日报下线，综合报告仅周/月报
      template_name: ({ weekly: '综合周报', monthly: '综合月报' } as Record<string, string>)[t.period_type] || '综合报告',
      overall_score: t.overall_avg_score, total_hosts: t.total_hosts,
      issueCount: t.total_issues || 0,
      // date_end 为排他边界 [start,end)：展示收口到前一天（formatDate(row.date_end, -1)）
      _type: t.period_type, _time: t.date_start, _id: t.id,
      period_type: t.period_type, date_end: t.date_end, created_at: t.created_at,
    })).sort((a, b) => new Date(b._time || b.created_at || 0).getTime() - new Date(a._time || a.created_at || 0).getTime()).slice(0, 12)
  } catch {
    // 错误已在拦截器处理
  } finally {
    loading.value = false
  }
}

let trendChart: ChartInstance | null = null
function initTrendChart() {
  if (!trendChartRef.value) return
  if (trendChart) {
    // 主题切换重建时先移除旧的 resize handler 防止泄漏
    const oldHandler = trendChart.__resizeHandler
    if (oldHandler) window.removeEventListener('resize', oldHandler)
    trendChart.dispose()
    trendChart = null
  }
  if (!scoreData.value.trend.length) return
  trendChart = echarts.init(trendChartRef.value)
  const dark = isDark.value
  // Carbon 图表：单序列 Blue 60（dark Blue 40）；data-viz 色盲安全色板（多序列备用）：#6929c4 #1192e8 #005d5d #9f1853 #198038 #002d9c #08bdba #fa4d56 #d02752
  const axisColor = dark ? '#C6C6C6' : '#525252'
  const gridColor = dark ? '#393939' : '#E0E0E0'
  const lineColor = dark ? '#4589FF' : '#0F62FE'
  const warnColor = dark ? '#F1C21B' : '#C48A00'
  const dangerColor = dark ? '#FA4D56' : '#DA1E28'
  const areaColors: [string, string, string] = dark
    ? ['rgba(69,137,255,0.20)', 'rgba(241,194,27,0.16)', 'rgba(250,77,86,0.18)']
    : ['rgba(15,98,254,0.10)', 'rgba(196,138,0,0.09)', 'rgba(218,30,40,0.10)']
  const { ok: okThreshold, warn: warnThreshold } = scoreThresholds.value
  // 低于阈值换语义色；阈值上下各留半宽过渡带，竖向渐变避免颜色硬切
  const fadeBand = Math.max(0.5, Math.min(4, (okThreshold - warnThreshold) / 4))
  function buildStops(colors: [string, string, string]) {
    const stops: { offset: number; color: string }[] = []
    const pushStop = (score: number, color: string) => {
      const offset = Math.min(1, Math.max(0, (100 - score) / 100))
      const last = stops[stops.length - 1]
      if (last && Math.abs(last.offset - offset) < 1e-6) last.color = color
      else stops.push({ offset, color })
    }
    pushStop(100, colors[0])
    pushStop(okThreshold + fadeBand, colors[0])
    pushStop(okThreshold - fadeBand, colors[1])
    pushStop(warnThreshold + fadeBand, colors[1])
    pushStop(warnThreshold - fadeBand, colors[2])
    pushStop(0, colors[2])
    return stops
  }
  const lineGradient = new echarts.graphic.LinearGradient(0, 0, 0, 1, buildStops([lineColor, warnColor, dangerColor]))
  const areaGradient = new echarts.graphic.LinearGradient(0, 0, 0, 1, buildStops(areaColors))
  const pointColor = (v: number) => (v >= okThreshold ? lineColor : v >= warnThreshold ? warnColor : dangerColor)
  trendChart.setOption({
    tooltip: {
      trigger: 'axis',
      backgroundColor: dark ? '#262626' : '#FFFFFF',
      borderColor: dark ? '#393939' : '#E0E0E0',
      borderWidth: 1,
      padding: [10, 14],
      textStyle: { color: dark ? '#F4F4F4' : '#161616', fontSize: 12 },
      extraCssText: 'border-radius:0;box-shadow:0 2px 6px rgba(0,0,0,0.3);',
      formatter: (ps: unknown) => {
        const p = (Array.isArray(ps) ? ps[0] : ps) as PieParam | undefined
        if (!p) return ''
        const v = Number(p.value ?? 0)
        const band = scoreBand(v)
        const c = band === 'ok' ? (dark ? '#42BE65' : '#24A148') : band === 'warn' ? (dark ? '#F1C21B' : '#8E6A00') : (dark ? '#FA4D56' : '#DA1E28')
        const lv = scoreLevel(v, KPI_LABELS)
        const color = dark ? '#C6C6C6' : '#525252'
        return `<div style="font-size:12px;color:${color};margin-bottom:4px">${p.axisValue}</div>` +
          `<div style="font-size:13px;font-weight:600;color:${dark ? '#F4F4F4' : '#161616'}">健康度 ` +
          `<b style="color:${c};font-family:'IBM Plex Sans','MiSans',sans-serif;font-weight: 600">${v} 分</b> · ${lv}</div>`
      },
    },
    grid: { left: 8, right: 16, bottom: 40, top: 16, containLabel: true },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: scoreData.value.trend.map((t) => t.date),
      axisLine: { lineStyle: { color: gridColor } },
      axisTick: { show: false },
      axisLabel: {
        rotate: 35,
        hideOverlap: true,
        color: axisColor,
        fontSize: 12,
        fontFamily: "'IBM Plex Mono', Menlo, monospace",
        // 后端 date 形如 "07-23 11:34"，只留 MM-DD，避免裁切
        formatter: (v: string) => (v && v.length >= 5 ? v.slice(0, 5) : v),
      },
    },
    yAxis: {
      type: 'value',
      min: 0,
      max: 100,
      name: '分',
      nameTextStyle: { color: axisColor, fontSize: 12, fontFamily: "'IBM Plex Mono', Menlo, monospace" },
      axisLabel: { color: axisColor, fontSize: 12, fontFamily: "'IBM Plex Mono', Menlo, monospace" },
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { color: gridColor } },
    },
    series: [{
      type: 'line',
      smooth: false,
      symbol: 'circle',
      symbolSize: 5,
      data: scoreData.value.trend.map((t) => ({
        value: t.score,
        itemStyle: {
          color: pointColor(Number(t.score)),
          borderColor: dark ? '#262626' : '#ffffff',
          borderWidth: 1.5,
        },
      })),
      lineStyle: { width: 2, color: lineGradient },
      itemStyle: { borderColor: dark ? '#262626' : '#ffffff', borderWidth: 1.5 },
      areaStyle: { color: areaGradient, opacity: 0.6 },
      markLine: {
        silent: true,
        symbol: 'none',
        lineStyle: { type: 'dashed', width: 1 },
        data: [
          { yAxis: okThreshold, label: { formatter: `${scoreThresholds.value.labels.ok} ≥${okThreshold}`, position: 'insideEndTop', color: dark ? '#42BE65' : '#24A148', fontSize: 12 }, lineStyle: { color: dark ? '#42BE65' : '#24A148', opacity: 0.65 } },
          { yAxis: warnThreshold, label: { formatter: `${scoreThresholds.value.labels.warn} ≥${warnThreshold}`, position: 'insideEndTop', color: dark ? '#F1C21B' : '#8E6A00', fontSize: 12 }, lineStyle: { color: '#F1C21B', opacity: dark ? 0.6 : 0.9 } },
        ],
      },
    }],
  })
  // 记录 resize handler 引用，onUnmounted 中移除
  const onResize = () => trendChart && trendChart.resize()
  window.addEventListener('resize', onResize)
  trendChart.__resizeHandler = onResize
}

let issueChart: ChartInstance | null = null
let issueResizeObserver: ResizeObserver | null = null
function initIssueChart() {
  if (!issueChartRef.value) return
  if (issueChart) {
    const oldHandler = issueChart.__resizeHandler
    if (oldHandler) window.removeEventListener('resize', oldHandler)
    if (issueResizeObserver) { issueResizeObserver.disconnect(); issueResizeObserver = null }
    issueChart.dispose()
    issueChart = null
  }
  const s = scoreData.value
  const dark = isDark.value
  const axisColor = dark ? '#C6C6C6' : '#525252'
  const trackColor = dark ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.05)'
  const rows = [
    { name: '严重', value: s.critical_count || 0, color: dark ? '#FA4D56' : '#DA1E28' },
    { name: '错误', value: s.error_count || 0, color: '#FF832B' },
    { name: '告警', value: s.warning_count || 0, color: '#F1C21B' },
  ]
  issueChart = echarts.init(issueChartRef.value)
  issueChart.setOption({
    tooltip: {
      trigger: 'item',
      backgroundColor: dark ? '#262626' : '#FFFFFF',
      borderColor: dark ? '#393939' : '#E0E0E0',
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: dark ? '#F4F4F4' : '#161616', fontSize: 12 },
      extraCssText: 'border-radius:0;box-shadow:0 2px 6px rgba(0,0,0,0.3);',
      formatter: (raw: unknown) => {
        const p = raw as PieParam
        return `${p.name} <b style="font-family:'IBM Plex Mono',Menlo,monospace">${p.value}</b> 个`
      },
    },
    grid: { left: 8, right: 44, top: 6, bottom: 6, containLabel: true },
    xAxis: { type: 'value', axisLabel: { show: false }, axisLine: { show: false }, axisTick: { show: false }, splitLine: { show: false } },
    yAxis: {
      type: 'category',
      inverse: true,
      data: rows.map((r) => r.name),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: axisColor, fontSize: 12, fontFamily: "'IBM Plex Sans','MiSans',sans-serif" },
    },
    series: [{
      type: 'bar',
      barWidth: 12,
      barCategoryGap: '40%',
      showBackground: true,
      backgroundStyle: { color: trackColor },
      data: rows.map((r) => ({ value: r.value, itemStyle: { color: r.color } })),
      label: {
        show: true, position: 'right', color: axisColor, fontSize: 12, fontWeight: 600,
        fontFamily: "'IBM Plex Mono',Menlo,monospace",
        formatter: (raw: unknown) => String((raw as PieParam).value),
      },
    }],
  })
  const onResize = () => issueChart && issueChart.resize()
  window.addEventListener('resize', onResize)
  issueChart.__resizeHandler = onResize
  // flex 高度容器：尺寸变化时自适应重绘
  if (typeof ResizeObserver !== 'undefined') {
    issueResizeObserver = new ResizeObserver(() => issueChart && issueChart.resize())
    issueResizeObserver.observe(issueChartRef.value)
  }
}

// 主题切换时重渲染图表（销毁重建以套用新的坐标/分隔线配色）
watch(() => isDark.value, () => nextTick(() => { initTrendChart(); initIssueChart() }))

onMounted(async () => {
  await loadData()
  nextTick(() => { initTrendChart(); initIssueChart() })
})

onUnmounted(() => {
  if (trendChart) {
    const handler = trendChart.__resizeHandler
    if (handler) window.removeEventListener('resize', handler)
    trendChart.dispose()
    trendChart = null
  }
  if (issueChart) {
    const handler = issueChart.__resizeHandler
    if (handler) window.removeEventListener('resize', handler)
    issueChart.dispose()
    issueChart = null
  }
  if (issueResizeObserver) { issueResizeObserver.disconnect(); issueResizeObserver = null }
})
</script>

<style scoped>
/* ─── KPI 指标卡（Carbon tile） ─── */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 16px;
  margin-bottom: 16px;
}
.kpi {
  position: relative;
  overflow: hidden;
  border-radius: 0;
  padding: 20px 20px 16px;
  background: var(--c-card);
  border: 1px solid var(--c-border);
  transition: border-color 0.15s ease-out;
}
.kpi:hover { border-color: var(--c-blue); }
/* Carbon KPI 卡：实色卡片 + 3px 语义顶条（OD 规格），无光晕装饰 */
.kpi::before {
  content: '';
  position: absolute;
  top: 0; left: 0; right: 0;
  height: 3px;
  background: var(--c-border);
}
.kpi-ok::before    { background: var(--c-ok); }
.kpi-warn::before  { background: var(--c-warning); }
.kpi-err::before   { background: var(--c-danger); }
.kpi-muted::before { background: var(--c-text-muted); }

.kpi-label {
  font-size: 12px;
  line-height: 20px;
  color: var(--c-text-sub);
  letter-spacing: 0.32px;
  margin-bottom: 8px;
}
.kpi-value {
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 34px;
  font-weight: 600;
  line-height: 40px;
  letter-spacing: 0;
}
.kpi-ok .kpi-value    { color: var(--c-ok); }
.kpi-warn .kpi-value  { color: var(--c-warning-text); }
.kpi-err .kpi-value   { color: var(--c-danger); }
.kpi-muted .kpi-value { color: var(--c-text-muted); }

/* 与全站 Carbon Tag 同语言：无描边、浅底深字、12px */
.kpi-badge {
  display: inline-flex;
  align-items: center;
  height: 24px;
  margin-top: 12px;
  padding: 0 8px;
  border-radius: 0;
  font-size: 12px;
  font-weight: 400;
  letter-spacing: 0.32px;
  border: none;
}
.kpi-ok .kpi-badge    { color: var(--c-ok-deep); background: var(--c-ok-soft); }
.kpi-warn .kpi-badge  { color: var(--c-text); background: var(--c-warn-soft); }
[data-theme="dark"] .kpi-warn .kpi-badge { color: var(--c-warning-text); }
.kpi-err .kpi-badge   { color: var(--c-danger); background: var(--c-danger-soft); }
.kpi-muted .kpi-badge { color: var(--c-text-muted); background: var(--c-tag-bg); }
.kpi-badge i { display: none; }
.kpi-sub {
  margin-top: 8px;
  font-size: 12px;
  line-height: 18px;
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
  border-radius: 0;
  overflow: hidden;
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
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 16px;
  font-weight: 600;
  line-height: 24px;
  color: var(--c-heading);
}
.panel-sub { font-size: 12px; line-height: 18px; color: var(--c-text-muted); margin-top: 2px; }
.panel-body { padding: 16px 20px; }
.panel-body.empty { text-align: center; color: var(--c-text-muted); font-size: 14px; padding: 28px; }

/* 左列：健康度趋势 + 问题数量（flex 填充，与右 rail 等高，消除趋势图下方空块） */
.dash-left {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
  align-self: stretch;
}
.dash-left > .panel:not(.issue-panel) { flex: 0 0 auto; }
.issue-panel { flex: 1 1 0; min-height: 0; display: flex; flex-direction: column; }
.issue-body { flex: 1; min-height: 0; display: flex; padding: 10px 20px 16px; }
.issue-chart { flex: 1; width: 100%; min-height: 64px; }

.live-chip {
  display: inline-block;
  height: 24px;
  line-height: 24px;
  padding: 0 8px;
  border-radius: 0;
  font-size: 12px;
  font-weight: 400;
  letter-spacing: 0.32px;
  color: var(--c-blue-deep);
  background: var(--c-blue-soft);
}

/* 趋势图例 */
.trend-legend {
  display: flex;
  gap: 16px;
  margin-top: 6px;
}
.lg { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--c-text-muted); }
.lg-line { width: 16px; height: 2px; border-radius: 0; display: inline-block; }
.lg-actual { background: linear-gradient(90deg, var(--c-blue) 0%, var(--c-blue) 35%, var(--c-warning) 65%, var(--c-danger) 100%); }
.lg-ok { background: var(--c-ok); }
.lg-warn { background: var(--c-warning); }

/* 最新巡检 KV */
.kv-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 7px 0;
  border-bottom: 1px solid var(--c-border);
}
.kv-k { font-size: 12px; color: var(--c-text-muted); }
.kv-v { font-size: 14px; color: var(--c-text); font-weight: 400; }
.btn-block { width: 100%; margin-top: 16px; }

/* 今日报告 */
.mini-stats {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
  margin-bottom: 12px;
}
.mini-stat {
  text-align: center;
  padding: 12px 6px 10px;
  border-radius: 0;
  background: var(--c-soft-bg);
  border: 1px solid var(--c-border);
}
.mini-stat b {
  display: block;
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 24px;
  font-weight: 600;
  color: var(--c-heading);
  line-height: 28px;
}
.mini-stat span { font-size: 12px; color: var(--c-text-muted); }
.ov-lines { display: flex; flex-direction: column; gap: 2px; }
.ov-line { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--c-text-sub); }
.ov-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ov-time { font-family: 'IBM Plex Mono', monospace; font-size: 12px; color: var(--c-text-muted); }
.ov-more { font-size: 12px; color: var(--c-text-muted); }
.ov-dot { font-weight: 600; }
.ov-dot.ok { color: var(--c-ok-deep); }
.ov-dot.pending { color: var(--c-warning-text); }
.ov-dot.failed { color: var(--c-danger); }
.ov-foot {
  margin-top: 10px;
  font-size: 12px;
  color: var(--c-text-sub);
  line-height: 1.8;
}
.ov-foot b { color: var(--c-text); }
.ov-foot b.ov-failed { color: var(--c-danger); }
.ov-note { margin-left: 6px; font-weight: 400; font-size: 12px; color: var(--c-text-muted); }
.ov-actions { display: flex; gap: 4px; margin-top: 12px; margin-left: -8px; }

/* 近期综合报告（右栏紧凑列表） */
.recent-reports { padding-top: 6px; padding-bottom: 6px; }
.rr-row {
  display: block;
  padding: 10px 0;
  border-bottom: 1px solid var(--c-border);
  color: inherit;
  text-decoration: none;
}
.rr-row:last-of-type { border-bottom: none; }
.rr-row:hover .rr-name { color: var(--c-blue); }
.rr-row:focus-visible { outline: 2px solid var(--c-blue); outline-offset: 2px; }
.rr-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.rr-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 600;
  color: var(--c-text);
}
.rr-meta { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 6px; }
.rr-period {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 11px;
  color: var(--c-text-muted);
  white-space: nowrap;
}
.rr-meta .score-pill { max-width: 96px; }
.rr-foot { display: flex; gap: 14px; margin-top: 4px; font-size: 12px; color: var(--c-text-muted); }
.rr-num { font-family: 'IBM Plex Mono', Menlo, monospace; font-weight: 600; color: var(--c-text-secondary); }
.rr-num.warn-num { color: var(--c-warning-text); }
.rr-num.ok-num { color: var(--c-ok-deep); }
.rr-more { padding: 6px 0 2px; font-size: 12px; color: var(--c-text-muted); text-align: center; }

/* ─── 近期巡检表格 ─── */
.table-panel { margin-bottom: 4px; }
.task-name { font-weight: 600; color: var(--c-text); }
.mono-cell {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 12px;
  color: var(--c-text-sub);
}
.mono-cell.num { font-weight: 600; color: var(--c-text-secondary); }
/* .num.warn-num：与 .mono-cell.num 同特异性且靠后，确保语义色生效 */
.num.warn-num { color: var(--c-warning-text); font-weight: 600; }
.num.ok-num { color: var(--c-ok-deep); font-weight: 600; }
.dash { color: var(--c-text-muted); font-size: 12px; }

/* 与全站 Carbon Tag 同语言：无描边、浅底深字、12px、24px 高（保 48px 表行） */
.src-tag {
  display: inline-block;
  vertical-align: top;
  height: 24px;
  line-height: 24px;
  padding: 0 8px;
  border-radius: 0;
  font-size: 12px;
  font-weight: 400;
  letter-spacing: 0.32px;
  background: var(--c-blue-soft);
  color: var(--c-blue-deep);
}
.src-manual { background: var(--c-purple-soft); color: var(--c-purple); }

/* 健康评分胶囊（Figma ScorePill） */
.score-pill {
  display: inline-flex;
  vertical-align: top; /* inline-flex 基线会抬行到 51px；top 对齐实测保 48px */
  align-items: center;
  gap: 8px;
  width: 100%;
  max-width: 150px;
}
.sp-bar {
  flex: 1;
  height: 4px;
  border-radius: 0;
  background: var(--c-border);
  overflow: hidden;
}
[data-theme="dark"] .sp-bar { background: rgba(255,255,255,0.07); }
.sp-bar b {
  display: block;
  height: 100%;
  border-radius: 0;
  transition: width 0.3s ease;
}
.sp-num {
  font-family: 'IBM Plex Mono', Menlo, monospace;
  font-weight: 600;
  font-size: 12px;
  min-width: 26px;
  text-align: right;
}
.crit-chip {
  display: inline-block;
  vertical-align: top;
  height: 24px;
  line-height: 24px;
  padding: 0 8px;
  border-radius: 0;
  font-family: 'IBM Plex Mono', Menlo, monospace;
  font-size: 12px;
  font-weight: 500;
  color: var(--c-danger);
  background: var(--c-danger-soft);
}

@media (max-width: 1180px) {
  .kpi-grid { grid-template-columns: repeat(2, 1fr); }
  .dash-grid { grid-template-columns: 1fr; }
}
@media (max-width: 560px) {
  .kpi-grid { grid-template-columns: 1fr; }
}

.trend-risk-panel .panel-body { display:flex; flex-direction:column; gap:0; }
.tr-empty { font-size:12px; color:var(--c-text-muted); padding:8px 0; }
.tr-row { display:flex; gap:8px; align-items:flex-start; padding:8px 0; border-bottom:1px solid var(--c-border); }
.tr-row:last-child { border-bottom:none; }
.tr-level { flex:none; font-size:11px; font-weight:600; padding:2px 6px; border:1px solid currentColor; }
.tr-critical { color:var(--c-danger); }
.tr-warning { color:var(--c-warning-text); }
.tr-notice { color:var(--c-blue); }
.tr-main { min-width:0; flex:1; }
.tr-name { font-size:13px; font-weight:600; color:var(--c-text); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.tr-meta { font-size:11px; color:var(--c-text-muted); line-height:1.5; font-family:'IBM Plex Mono',monospace; }
.tr-fallback { font-size:11px; color:var(--c-text-muted); line-height:1.5; }
</style>
