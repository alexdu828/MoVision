<template>
  <div class="page-container">
    <!-- 页面标题（Figma: h1 + 说明） -->
    <div class="page-head">
      <div>
        <h1 class="page-title">巡检概览</h1>
        <p class="page-sub">Zabbix 智能巡检平台 · 实时数据更新</p>
      </div>
    </div>

    <!-- KPI 指标卡（Figma: 语义色光晕卡片 + IBM Plex Sans 大数字 + 状态徽章） -->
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

    <!-- 图表行：左侧趋势 + 问题数量 / 右侧最新巡检 + 今日报告 -->
    <div class="dash-grid">
      <div class="dash-left">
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
              <span class="lg"><i class="lg-line lg-actual" />实际评分</span>
              <span class="lg"><i class="lg-line lg-ok" />健康线 ≥80</span>
              <span class="lg"><i class="lg-line lg-warn" />告警线 ≥60</span>
            </div>
          </div>
        </div>

        <div class="panel issue-panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">问题数量</div>
              <div class="panel-sub">当前活跃问题 · 按严重度计数</div>
            </div>
          </div>
          <div class="panel-body issue-body">
            <div ref="issueChartRef" class="issue-chart"></div>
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
                <span class="sp-num" :style="{ color: scoreColor(latestTask.overall_score) }">{{ latestTask.overall_score ?? '—' }}</span>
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
              <span class="ov-note">全局综合周/月报按周期调度另发</span>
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
            <span :class="['src-tag', 'src-' + row._type]">{{ ({ daily: '日报', weekly: '周报', monthly: '月报', manual: '手动' } as Record<string, string>)[row._type] }}</span>
          </template>
        </el-table-column>
        <el-table-column label="巡检时间" width="180">
          <template #default="{ row }">
            <span class="mono-cell">
              {{ row._isPeriodic ? (formatDate(row._time) + ' ~ ' + formatDate(row.date_end, -1)) : formatDate(row._time) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="健康评分" width="150">
          <template #default="{ row }">
            <span class="score-pill">
              <i class="sp-bar"><b :style="{ width: (row.overall_score ?? 0) + '%', background: scoreHex(row.overall_score) }" /></i>
              <span class="sp-num" :style="{ color: scoreColor(row.overall_score) }">{{ row.overall_score ?? '—' }}</span>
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
// echarts 按需引入（全量 import ~1MB → 仅折线图所需模块）
import * as echarts from 'echarts/core'
import { LineChart, BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkLineComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { graphic } from 'echarts/core'
echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer])
import { inspectionAPI, reportAPI } from '@/api'
import http from '@/api/http'
import { useTheme } from '@/composables/useTheme'
import { useScoreColor } from '@/composables/useScoreColor'
import { useTimeFormat } from '@/composables/useTimeFormat'
import type { HealthScoreData } from '@/api/types'

function openReport(row: any) {
  // 综合报告跳详情页，巡检报告打开后端 HTML
  if (row._isPeriodic) router.push(`/reports/digest/${row._id}`)
  else previewWithAuth('/reports/export/' + row._id + '?fmt=html', localStorage.getItem('patrol_token') || '')
}

const router = useRouter()
const { isDark } = useTheme()
const { scoreHex, scoreColor, scoreLevel, scoreCls } = useScoreColor()
const { formatLocale: formatTime, formatDate } = useTimeFormat()
// Dashboard KPI 徽章文案（正常/暂无），分级口径与 composable 一致
const KPI_LABELS = { ok: '正常', none: '暂无' } as const
const loading = ref(false)
const trendChartRef = ref<HTMLElement>()
const issueChartRef = ref<HTMLElement>()
const recentTasks = ref<any[]>([])
// 今日报告发送状态（v1.8.0 双轨总览）
const overview = ref<any>(null)
const scoreData = ref<HealthScoreData>({
  overall_score: null, level: '暂无数据',
  healthy_count: 0, warning_count: 0, error_count: 0, critical_count: 0,
  total_checks: 0, total_hosts: 0, latest_task_id: null, latest_time: null, trend: [],
})
// 最新巡检只取巡检任务，不取综合报告（评分分级统一取自 useScoreColor）
const latestTask = computed(() => recentTasks.value.find((t: any) => !t._isPeriodic) || null)

const issueTotal = computed(() => (scoreData.value.warning_count || 0) + (scoreData.value.error_count || 0) + (scoreData.value.critical_count || 0))
const kpi1 = computed(() => ({
  cls: scoreCls(scoreData.value.overall_score),
  label: '综合健康度',
  text: scoreData.value.overall_score ?? '—',
  badge: scoreLevel(scoreData.value.overall_score, KPI_LABELS),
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

async function loadData() {
  loading.value = true
  try {
    const [score, insp, periodicRaw, ov] = await Promise.all([
      reportAPI.getHealthScore(7),
      inspectionAPI.listTasks({ limit: 12 }),
      http.get<unknown, { items?: Record<string, unknown>[] }>('/digests?limit=10'),
      http.get('/digests/overview').catch(() => null),
    ])
    overview.value = ov
    scoreData.value = score
    const periodic = periodicRaw?.items ?? []
    const inspectionRows = (insp || []).map((t: any) => ({
      ...t,
      _type: t.trigger_type ? (t.trigger_type.startsWith('scheduled_') ? t.trigger_type.slice(10) : 'manual') : 'manual',
      _time: t.started_at, _id: t.id, _isPeriodic: false,
    }))
    const periodicRows = (periodic || []).map((t: any) => ({
      // v1.9.0：全局日报下线，综合报告仅周/月报
      template_name: ({ weekly: '综合周报', monthly: '综合月报' } as Record<string, string>)[t.period_type] || '综合报告',
      overall_score: t.overall_avg_score, total_hosts: t.total_hosts,
      warning_count: 0, error_count: 0, critical_count: 0,
      total_issues: t.total_issues || 0,
      // date_end 为排他边界 [start,end)：周期行展示收口到前一天（formatDate(row.date_end, -1)）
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
  // Carbon 图表：单序列 Blue 60（dark Blue 40）；data-viz 色盲安全色板（多序列备用）：#6929c4 #1192e8 #005d5d #9f1853 #198038 #002d9c #08bdba #fa4d56 #d02752
  const axisColor = dark ? '#C6C6C6' : '#525252'
  const gridColor = dark ? '#393939' : '#E0E0E0'
  const lineColor = dark ? '#4589FF' : '#0F62FE'
  const areaTop = dark ? 'rgba(69,137,255,0.16)' : 'rgba(15,98,254,0.08)'
  const scores = scoreData.value.trend.map((t: any) => t.score)
  trendChart.setOption({
    tooltip: {
      trigger: 'axis',
      backgroundColor: dark ? '#262626' : '#FFFFFF',
      borderColor: dark ? '#393939' : '#E0E0E0',
      borderWidth: 1,
      padding: [10, 14],
      textStyle: { color: dark ? '#F4F4F4' : '#161616', fontSize: 12 },
      extraCssText: 'border-radius:0;box-shadow:0 2px 6px rgba(0,0,0,0.3);',
      formatter: (ps: any) => {
        const p = ps[0]
        if (!p) return ''
        const v: number = p.value
        const c = v >= 80 ? (dark ? '#42BE65' : '#24A148') : v >= 60 ? (dark ? '#F1C21B' : '#8E6A00') : (dark ? '#FA4D56' : '#DA1E28')
        const lv = v >= 80 ? '正常' : v >= 60 ? '告警' : '严重'
        const color = dark ? '#C6C6C6' : '#525252'
        return `<div style="font-size:11px;color:${color};margin-bottom:4px">${p.axisValue}</div>` +
          `<div style="font-size:13px;font-weight:600;color:${dark ? '#F4F4F4' : '#161616'}">健康度 ` +
          `<b style="color:${c};font-family:'IBM Plex Sans','MiSans',sans-serif;font-weight: 600">${v} 分</b> · ${lv}</div>`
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
      data: scores,
      lineStyle: { width: 2, color: lineColor },
      itemStyle: { color: lineColor, borderColor: dark ? '#262626' : '#ffffff', borderWidth: 1.5 },
      areaStyle: {
        color: new graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: areaTop },
          { offset: 1, color: dark ? 'rgba(69,137,255,0)' : 'rgba(15,98,254,0)' },
        ]),
      },
      markLine: {
        silent: true,
        symbol: 'none',
        lineStyle: { type: 'dashed', width: 1 },
        data: [
          { yAxis: 80, label: { formatter: '正常 ≥80', position: 'insideEndTop', color: dark ? '#42BE65' : '#24A148', fontSize: 12 }, lineStyle: { color: dark ? '#42BE65' : '#24A148', opacity: 0.65 } },
          { yAxis: 60, label: { formatter: '告警 ≥60', position: 'insideEndTop', color: dark ? '#F1C21B' : '#8E6A00', fontSize: 12 }, lineStyle: { color: '#F1C21B', opacity: dark ? 0.6 : 0.9 } },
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

let issueChart: any = null
let issueResizeObserver: ResizeObserver | null = null
function initIssueChart() {
  if (!issueChartRef.value) return
  if (issueChart) {
    const oldHandler = (issueChart as any).__resizeHandler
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
      formatter: (p: any) => `${p.name} <b style="font-family:'IBM Plex Mono',Menlo,monospace">${p.value}</b> 个`,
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
        formatter: (p: any) => String(p.value),
      },
    }],
  })
  const onResize = () => issueChart && issueChart.resize()
  window.addEventListener('resize', onResize)
  ;(issueChart as any).__resizeHandler = onResize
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
    const handler = (trendChart as any).__resizeHandler
    if (handler) window.removeEventListener('resize', handler)
    trendChart.dispose()
    trendChart = null
  }
  if (issueChart) {
    const handler = (issueChart as any).__resizeHandler
    if (handler) window.removeEventListener('resize', handler)
    issueChart.dispose()
    issueChart = null
  }
  if (issueResizeObserver) { issueResizeObserver.disconnect(); issueResizeObserver = null }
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
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 20px;
  font-weight: 600;
  letter-spacing: 0;
  color: var(--c-heading);
  line-height: 1.2;
}
.page-sub { font-size: 14px; color: var(--c-text-sub); margin-top: 4px; }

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
  border-radius: 0;
  padding: 18px 20px 14px;
  background: var(--c-card);
  border: 1px solid var(--c-border);
  transition: border-color 0.2s, box-shadow 0.2s;
}
.kpi:hover { border-color: var(--c-active-border); }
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
  font-size: 11px;
  color: var(--c-text-muted);
  letter-spacing: 0.05em;
  text-transform: uppercase;
  margin-bottom: 10px;
}
.kpi-value {
  font-family: 'IBM Plex Mono', Menlo, monospace;
  font-size: 34px;
  font-weight: 500;
  line-height: 1;
  letter-spacing: 0;
}
.kpi-ok .kpi-value    { color: var(--c-ok); }
.kpi-warn .kpi-value  { color: var(--c-warning-text); }
.kpi-err .kpi-value   { color: var(--c-danger); }
.kpi-muted .kpi-value { color: var(--c-text-muted); }

.kpi-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 12px;
  padding: 3px 10px;
  border-radius: 0;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  border: 1px solid currentColor;
}
.kpi-ok .kpi-badge    { color: var(--c-ok-deep); background: color-mix(in srgb, var(--c-ok) 12%, transparent); }
.kpi-warn .kpi-badge  { color: var(--c-text); background: color-mix(in srgb, var(--c-warning) 12%, transparent); border-color: var(--c-warning); }
.kpi-warn .kpi-badge i { background: var(--c-warning); }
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
  font-size: 15px;
  font-weight: 600;
  color: var(--c-heading);
}
.panel-sub { font-size: 11px; color: var(--c-text-muted); margin-top: 2px; }
.panel-body { padding: 16px 20px; }
.panel-body.empty { text-align: center; color: var(--c-text-muted); font-size: 13px; padding: 28px; }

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
  padding: 3px 10px;
  border-radius: 0;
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
.lg-line { width: 18px; height: 2px; border-radius: 0; display: inline-block; }
.lg-actual { background: #0F62FE; }
[data-theme="dark"] .lg-actual { background: #4589FF; }
.lg-ok { background: #24A148; }
[data-theme="dark"] .lg-ok { background: #42BE65; }
.lg-warn { background: #F1C21B; }

/* 最新巡检 KV */
.kv-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 7px 0;
  border-bottom: 1px solid var(--c-border);
}
.kv-k { font-size: 12px; color: var(--c-text-muted); }
.kv-v { font-size: 12px; color: var(--c-text); font-weight: 400; }

.ghost-btn {
  margin-top: 14px;
  width: 100%;
  padding: 9px 0;
  border-radius: 0;
  cursor: pointer;
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 12px;
  font-weight: 600;
  background: var(--c-blue-soft);
  border: 1px solid var(--c-blue-mid);
  color: var(--c-blue);
  transition: all 0.15s;
}
.ghost-btn:hover { border-color: var(--c-blue); }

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
  border-radius: 0;
  background: var(--c-blue-soft);
  border: 1px solid var(--c-border);
}
.mini-stat b {
  display: block;
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 20px;
  font-weight: 600;
  color: var(--c-blue);
  line-height: 1.2;
}
.mini-stat span { font-size: 10px; color: var(--c-text-muted); }
.ov-lines { display: flex; flex-direction: column; gap: 2px; }
.ov-line { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--c-text-sub); }
.ov-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ov-time { font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: var(--c-text-muted); }
.ov-more { font-size: 11px; color: var(--c-text-muted); }
.ov-dot { font-weight: 600; }
.ov-dot.ok { color: var(--c-ok); }
.ov-dot.pending { color: var(--c-warning); }
.ov-foot {
  margin-top: 10px;
  font-size: 12px;
  color: var(--c-text-sub);
  line-height: 1.8;
}
.ov-foot b { color: var(--c-text); }
.ov-note { margin-left: 6px; font-weight: 400; font-size: 11px; color: var(--c-text-muted); }
.ov-actions { display: flex; gap: 8px; margin-top: 10px; }
.pill-btn {
  flex: 1;
  padding: 6px 0;
  border-radius: 0;
  cursor: pointer;
  font-size: 11px;
  font-weight: 400;
  background: var(--c-blue-soft);
  border: 1px solid var(--c-blue-mid);
  color: var(--c-blue);
}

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
.num.ok-num { color: var(--c-ok); font-weight: 600; }
.dash { color: var(--c-ok); font-size: 12px; }

.src-tag {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 0;
  vertical-align: top; /* 消除 inline-block 基线抬行：保 48px 行高（实测 A 方案） */
  line-height: 17px; /* Carbon 表行 48px：芯片总高 23px = 17 + 2×2 padding + 2×1 border */
  font-size: 11px;
  font-weight: 400;
  letter-spacing: 0.03em;
  background: var(--c-blue-soft);
  border: 1px solid var(--c-blue-mid);
  color: var(--c-blue);
}
.src-manual { background: var(--c-purple-soft); border-color: var(--c-purple); color: var(--c-purple); }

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
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-weight: 600;
  font-size: 13px;
  min-width: 22px;
  text-align: right;
}
.crit-chip {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 0;
  vertical-align: top; /* 同 .src-tag：保 48px 行高 */
  line-height: 17px; /* 同 .src-tag：芯片 23px 封顶，保 48px 行高 */
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 12px;
  font-weight: 600;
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
  border-radius: 0;
  cursor: pointer;
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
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
