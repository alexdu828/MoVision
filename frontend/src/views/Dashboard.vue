<template>
  <div class="page-container">
    <!-- 健康度总览 -->
    <el-row :gutter="16" class="card-margin">
      <el-col :span="6">
        <el-card shadow="hover">
          <div class="stat-value" :style="{ color: scoreColor }">{{ scoreData.overall_score ?? '—' }}</div>
          <div class="stat-label">综合健康度</div>
          <div class="score-level">{{ scoreData.level }}</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover">
          <div class="stat-value color-healthy">{{ scoreData.healthy_count }}</div>
          <div class="stat-label">健康项</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover">
          <div class="stat-value color-warning">{{ scoreData.warning_count }}</div>
          <div class="stat-label">告警</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="hover">
          <div class="stat-value color-error">{{ scoreData.error_count + scoreData.critical_count }}</div>
          <div class="stat-label">异常</div>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="16" class="card-margin">
      <!-- 评分趋势图 -->
      <el-col :span="16">
        <el-card shadow="hover">
          <template #header>
            <span>健康度趋势</span>
          </template>
          <div ref="trendChartRef" style="width:100%;height:300px"></div>
        </el-card>
      </el-col>

      <!-- 快速操作 -->
      <el-col :span="8">
        <el-card shadow="hover">
          <template #header>
            <span>快速操作</span>
          </template>
          <div style="display: flex; flex-direction: column; gap: 12px">
            <el-select
              v-model="quickRunTemplateId"
              placeholder="选择巡检模板"
              style="width: 100%"
              filterable
            >
              <el-option
                v-for="t in templates"
                :key="t.id"
                :label="t.name"
                :value="t.id"
              />
            </el-select>
            <el-button
              type="primary"
              :disabled="!quickRunTemplateId"
              :loading="running"
              style="width: 100%; margin-left: 0"
              @click="quickRun"
            >
              立即巡检
            </el-button>
            <el-button
              style="width: 100%; margin-left: 0"
              @click="$router.push('/templates/create')"
            >
              创建新模板
            </el-button>
          </div>
        </el-card>

        <!-- 最新巡检摘要 -->
        <el-card shadow="hover" style="margin-top: 16px">
          <template #header>
            <span>最新巡检</span>
          </template>
          <div v-if="latestTask" style="font-size: 13px; color: var(--c-text-sub)">
            <p>任务：{{ latestTask.template_name }}</p>
            <p>时间：{{ formatTime(latestTask._time || latestTask.finished_at) }}</p>
            <p>评分：<strong>{{ latestTask.overall_score ?? '—' }}</strong></p>
            <el-button link @click="openReport(latestTask)">查看报告 &rarr;</el-button>
          </div>
          <div v-else style="color: var(--c-text-muted); font-size: 13px">暂无巡检记录</div>
        </el-card>

        <!-- 今日报告发送状态（v1.8.0 双轨总览） -->
        <el-card shadow="hover" style="margin-top: 16px" v-if="overview">
          <template #header>
            <span>今日报告</span>
            <span style="float:right;font-size:11px;color:var(--c-text-muted)">{{ overview.date }}</span>
          </template>
          <div class="ov-line">
            <span>启用计划 <b>{{ overview.plans_enabled }}</b></span>
            <span>· 执行任务 <b>{{ overview.jobs_enabled }}</b></span>
            <span>· 今日应发 <b>{{ overview.expected_today.length }}</b> 份</span>
          </div>
          <div class="ov-plans" v-if="overview.expected_today.length">
            <div v-for="p in overview.expected_today.slice(0, 5)" :key="p.plan_id" class="ov-plan">
              <span class="ov-dot" :class="p.sent ? 'ok' : 'pending'">{{ p.sent ? '✓' : '○' }}</span>
              <span class="ov-name" :title="p.name">{{ p.name }}</span>
              <span class="ov-time">{{ p.time }}</span>
            </div>
            <div v-if="overview.expected_today.length > 5" class="ov-more">…共 {{ overview.expected_today.length }} 个计划</div>
          </div>
          <div class="ov-line" style="margin-top:8px">
            计划报告已发 <b>{{ overview.sent_today }}</b>/{{ overview.expected_today.length }}
            <template v-if="overview.global_daily.generated">
              · 全局日报 <span class="ov-dot ok" style="margin:0 2px">✓</span>已生成
              <el-button link size="small" @click="$router.push('/reports/digest/' + overview.global_daily.digest_id)">查看</el-button>
            </template>
            <template v-else>
              · 全局日报 <b>{{ overview.global_daily.time }}</b> 生成
            </template>
          </div>
          <div style="margin-top:6px;display:flex;gap:12px">
            <el-button link size="small" @click="$router.push('/reports')">报告中心 →</el-button>
            <el-button link size="small" @click="$router.push('/plans')">管理计划 →</el-button>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <!-- 近期巡检任务与全局报告 -->
    <el-card shadow="hover">
      <template #header>
        <span>近期巡检与全局报告</span>
      </template>
      <el-table :data="recentTasks" stripe style="width: 100%" v-loading="loading">
        <el-table-column prop="template_name" label="任务名称" min-width="160">
          <template #default="{ row }">
            <span style="font-weight:500">{{ row.template_name }}</span>
          </template>
        </el-table-column>
        <el-table-column label="类型" width="80" align="center">
          <template #default="{ row }">
            <span :class="['src-tag','src-'+row._type]">{{ {daily:'日报',weekly:'周报',monthly:'月报',manual:'手动'}[row._type] }}</span>
          </template>
        </el-table-column>
        <el-table-column label="巡检时间" width="170">
          <template #default="{ row }">
            <span style="font-family:'JetBrains Mono',monospace;font-size:12px;color:var(--c-text-sub)">
              {{ row._isPeriodic ? (formatDate(row._time) + ' ~ ' + formatDate(row.date_end)) : formatDate(row._time) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="健康评分" width="140">
          <template #default="{ row }">
            <div style="display:flex;align-items:center;gap:8px">
              <div style="flex:1;height:5px;background:var(--c-border);border-radius:3px;overflow:hidden">
                <div :style="{width:(row.overall_score||0)+'%',height:'100%',background:scoreBarColor(row.overall_score),borderRadius:'3px'}"/>
              </div>
              <span :style="{color:scoreBarColor(row.overall_score),fontWeight:'700',fontSize:'12px',fontFamily:'JetBrains Mono,monospace'}">{{ row.overall_score ?? '—' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="巡检主机" width="90" align="center">
          <template #default="{ row }">
            <span style="font-family:'JetBrains Mono',monospace;font-size:12px;color:var(--c-text-sub)">{{ row.total_hosts || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="发现问题" width="90" align="center">
          <template #default="{ row }">
            <span :style="{color:(row.warning_count||0)+(row.error_count||0)+(row.critical_count||0)+(row.total_issues||0)?'#d97706':'#16a34a',fontFamily:'JetBrains Mono,monospace',fontSize:'12px',fontWeight:'600'}">{{ (row.warning_count||0)+(row.error_count||0)+(row.critical_count||0)+(row.total_issues||0) || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="严重问题" width="90" align="center">
          <template #default="{ row }">
            <span :style="{color:row.critical_count?'#dc2626':'var(--c-text-muted)',fontFamily:'JetBrains Mono,monospace',fontSize:'12px',fontWeight:'600'}">{{ row.critical_count || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="80" fixed="right">
          <template #default="{ row }">
            <el-button link @click="openReport(row)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>

    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, nextTick, watch } from 'vue'
import { previewWithAuth } from '@/utils/download'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import * as echarts from 'echarts'
import { templateAPI, inspectionAPI, reportAPI } from '@/api'
import http from '@/api/http'
import { useTheme } from '@/composables/useTheme'
import type { InspectionTemplate, InspectionTask, HealthScoreData } from '@/api/types'
function openReport(row: any) {
  // 综合报告跳详情页，巡检报告打开后端 HTML
  if (row._isPeriodic) router.push(`/reports/digest/${row._id}`)
  else previewWithAuth('/reports/export/' + row._id + '?fmt=html', localStorage.getItem('patrol_token') || '')
}

const router = useRouter()
const { isDark } = useTheme()
const loading = ref(false)
const running = ref(false)
const trendChartRef = ref<HTMLElement>()
const quickRunTemplateId = ref<number | undefined>()
const templates = ref<InspectionTemplate[]>([])
const recentTasks = ref<any[]>([])
// 今日报告发送状态（v1.8.0 双轨总览）
const overview = ref<any>(null)
const scoreData = ref<HealthScoreData>({
  overall_score: null, level: '暂无数据',
  healthy_count: 0, warning_count: 0, error_count: 0, critical_count: 0,
  total_checks: 0, total_hosts: 0, latest_task_id: null, latest_time: null, trend: [],
})
// Fix B: latestTask 只取巡检任务，不取综合报告
const latestTask = computed(() => recentTasks.value.find((t: any) => !t._isPeriodic) || null)

const scoreColor = computed(() => {
  const s = scoreData.value.overall_score
  if (s === null) return 'var(--c-text-muted)'
  if (s >= 90) return '#67c23a'
  if (s >= 70) return '#e6a23c'
  if (s >= 60) return '#f56c6c'
  return '#cf1322'
})

function formatTime(t?: string) {
  if (!t) return '—'
  return new Date(t).toLocaleString('zh-CN', { month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit' })
}

function formatDate(t?: string) {
  if (!t) return ''
  const d = new Date(t)
  return (d.getMonth()+1).toString().padStart(2,'0')+'-'+d.getDate().toString().padStart(2,'0')+' '+d.getHours().toString().padStart(2,'0')+':'+d.getMinutes().toString().padStart(2,'0')
}

function scoreBarColor(v: any) {
  const n = Number(v) || 0
  if (n >= 90) return '#16a34a'
  if (n >= 70) return '#d97706'
  return '#dc2626'
}


async function loadData() {
  loading.value = true
  try {
    const [score, insp, periodicRaw, tmpls, ov] = await Promise.all([
      reportAPI.getHealthScore(7),
      inspectionAPI.listTasks({ limit: 12 }),
      http.get('/digests?limit=10'),
      templateAPI.list(),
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
      template_name: ({daily:'综合日报',weekly:'综合周报',monthly:'综合月报'}[t.period_type] || t.period_type),
      overall_score: t.overall_avg_score, total_hosts: t.total_hosts,
      // Fix A: 综合报告不再伪造 warning_count，避免与 total_issues 双重计数
      warning_count: 0, error_count: 0, critical_count: 0,
      total_issues: t.total_issues || 0,
      _type: t.period_type, _time: t.date_start, _id: t.id, _isPeriodic: true,
      period_type: t.period_type, date_end: t.date_end, created_at: t.created_at,
    }))
    recentTasks.value = [...inspectionRows, ...periodicRows]
      .sort((a: any, b: any) => new Date(b._time || b.created_at || 0).getTime() - new Date(a._time || a.created_at || 0).getTime())
      .slice(0, 12)
    templates.value = tmpls
  } catch {
    // 错误已在拦截器处理
  } finally {
    loading.value = false
  }
}

async function quickRun() {
  if (!quickRunTemplateId.value) return
  running.value = true
  try {
    await inspectionAPI.run(quickRunTemplateId.value)
    ElMessage.success('巡检任务已触发')
    await loadData()
  } catch {
    // 错误已在拦截器处理
  } finally {
    running.value = false
  }
}

let trendChart: any = null
function initTrendChart() {
  if (!trendChartRef.value) return
  if (trendChart) {
    // Fix E 补充：主题切换重建图表时，先移除旧的 resize handler 防止泄漏
    const oldHandler = (trendChart as any).__resizeHandler
    if (oldHandler) window.removeEventListener('resize', oldHandler)
    trendChart.dispose()
    trendChart = null
  }
  if (!scoreData.value.trend.length) return
  trendChart = echarts.init(trendChartRef.value)
  const dark = isDark.value
  // 深色 = Sci-Fi HUD 青色系；浅色维持原蓝色系
  const axisLineColor = dark ? '#14324a' : '#e2e8f0'
  const axisLabelColor = dark ? '#7fa3b8' : '#64748b'
  const splitColor = dark ? '#0b2136' : '#f1f5f9'
  const itemBorder = dark ? '#071022' : '#fff'
  const lineColor = dark ? '#22d3ee' : '#3b82f6'
  const areaTop = dark ? 'rgba(34,211,238,0.30)' : 'rgba(59,130,246,0.28)'
  const areaBottom = dark ? 'rgba(34,211,238,0.02)' : 'rgba(59,130,246,0.02)'
  const scores = scoreData.value.trend.map((t) => t.score)
  trendChart.setOption({
    tooltip: {
      trigger: 'axis',
      formatter: (ps: any) => {
        const p = ps[0]
        const v = p.value
        const color = v >= 90 ? '#67c23a' : v >= 70 ? '#e6a23c' : '#f56c6c'
        return `${p.axisValue}<br/><span style="color:${color}">● 健康度 ${v} 分</span>`
      },
    },
    grid: { left: 8, right: 16, bottom: 46, top: 20, containLabel: true },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: scoreData.value.trend.map((t) => t.date),
      axisLine: { lineStyle: { color: axisLineColor } },
      axisTick: { show: false },
      axisLabel: {
        rotate: 35,
        hideOverlap: true,
        color: axisLabelColor,
        fontSize: 11,
        // 后端 date 形如 "07-23 11:34"，只留 MM-DD，彻底避免裁切
        formatter: (v: string) => (v && v.length >= 5 ? v.slice(0, 5) : v),
      },
    },
    yAxis: {
      type: 'value',
      min: 0,
      max: 100,
      name: '分',
      nameTextStyle: { color: axisLabelColor, fontSize: 11 },
      axisLabel: { color: axisLabelColor, fontSize: 11 },
      splitLine: { lineStyle: { color: splitColor } },
    },
    series: [{
      type: 'line',
      smooth: true,
      symbol: 'circle',
      symbolSize: 6,
      data: scores,
      lineStyle: { width: 2.5, color: lineColor },
      itemStyle: { color: lineColor, borderColor: itemBorder, borderWidth: 1 },
      areaStyle: {
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: areaTop },
          { offset: 1, color: areaBottom },
        ]),
      },
      markLine: {
        silent: true,
        symbol: 'none',
        data: [
          { yAxis: 90, label: { formatter: '健康线', position: 'insideEndTop', color: '#67c23a', fontSize: 11 }, lineStyle: { type: 'dashed', color: '#67c23a' } },
          { yAxis: 70, label: { formatter: '告警线', position: 'insideEndTop', color: '#e6a23c', fontSize: 11 }, lineStyle: { type: 'dashed', color: '#e6a23c' } },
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
  // Fix E: 记录 resize handler 引用，onUnmounted 中移除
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

// Fix E: 清理 resize 监听器，防止路由切换后泄漏
onUnmounted(() => {
  if (trendChart) {
    const handler = (trendChart as any).__resizeHandler
    if (handler) window.removeEventListener('resize', handler)
    trendChart.dispose()
    trendChart = null
  }
})
</script>
/* 今日报告总览卡（v1.8.0） */
.ov-line { font-size:12px; color:var(--c-text-sub); line-height:1.9; }
.ov-plans { margin-top:6px; display:flex; flex-direction:column; gap:2px; }
.ov-plan { display:flex; align-items:center; gap:6px; font-size:12px; color:var(--c-text-sub); }
.ov-name { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ov-time { font-family:'JetBrains Mono',monospace; font-size:11px; color:var(--c-text-muted); }
.ov-more { font-size:11px; color:var(--c-text-muted); }
.ov-dot { font-weight:700; }
.ov-dot.ok { color:#16a34a; }
.ov-dot.pending { color:#d97706; }

