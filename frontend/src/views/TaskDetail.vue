<template>
  <div class="page-container">
    <PageHeader :title="`巡检详情 #${taskId}`" :desc="task ? `${task.template_name} · ${formatTime(task.started_at)} · 耗时 ${task.duration_seconds?.toFixed(1)}s · ${task.trigger_type?.startsWith('scheduled') ? '巡检计划' : '手动执行'} · ${task.total_hosts} 台设备 / ${task.total_checks} 项检查` : undefined">
      <template #actions>
        <el-button size="small" @click="$router.push('/tasks')"><el-icon><ArrowLeft /></el-icon>返回</el-button>
        <el-button size="small" type="primary" @click="exportReport">
          <el-icon><Download /></el-icon>导出报告
        </el-button>
      </template>
    </PageHeader>

    <!-- 任务概要：与综合报告详情同构的 KPI 条 -->
    <div class="kpi-row" v-if="task">
      <div class="kpi-card">
        <div class="kpi-num" :style="{ color: taskScoreColor }">{{ task.overall_score ?? '—' }}</div>
        <div class="kpi-label">综合健康度</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-num" :style="{ color: 'var(--c-ok-deep)' }">{{ task.healthy_count ?? 0 }}</div>
        <div class="kpi-label">健康指标</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-num" :style="{ color: task.warning_count ? 'var(--c-warning-text)' : 'var(--c-text-muted)' }">{{ task.warning_count ?? 0 }}</div>
        <div class="kpi-label">告警指标</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-num" :style="{ color: task.error_count ? 'var(--c-danger)' : 'var(--c-text-muted)' }">{{ task.error_count ?? 0 }}</div>
        <div class="kpi-label">错误指标</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-num" :style="{ color: task.critical_count ? 'var(--c-danger)' : 'var(--c-text-muted)' }">{{ task.critical_count ?? 0 }}</div>
        <div class="kpi-label">严重指标</div>
      </div>
    </div>

    <!-- 设备明细区块头：标题 + 说明 + 右侧筛选（巡检计划页区块头样式） -->
    <div class="section-head" style="margin-top: 20px">
      <div class="section-head-main">
        <h2 class="section-title">设备巡检明细</h2>
        <span class="section-sub">共 {{ filteredHosts.length }} 台设备</span>
      </div>
      <div class="section-tools">
        <el-input
          v-model="searchHost"
          placeholder="搜索设备名..."
          prefix-icon="Search"
          clearable
          style="width: 200px"
          size="small"
        />
        <el-select v-model="severityFilter" placeholder="筛选异常" clearable size="small" style="width: 130px">
          <el-option label="全部" value="" />
          <el-option label="健康" value="healthy" />
          <el-option label="告警" value="warning" />
          <el-option label="错误" value="error" />
          <el-option label="严重" value="critical" />
        </el-select>
      </div>
    </div>

    <!-- 设备卡片列表 -->
    <div v-if="loading" v-loading="loading" style="height: 200px" />
    <div v-else-if="!filteredHosts.length" style="text-align: center; padding: 40px; color: var(--c-text-muted)">
      无匹配结果
    </div>
    <div v-else class="device-list">
      <div v-for="host in filteredHosts" :key="host.name" class="device-card">
        <!-- 设备头 -->
        <div class="device-header">
          <div style="display: flex; align-items: center; gap: 8px">
            <el-icon style="margin-right:4px"><Monitor /></el-icon><span class="device-name">{{ host.name }}</span>
            <span v-if="host.ip" class="device-ip">{{ host.ip }}</span>
          </div>
          <div style="display: flex; align-items: center; gap: 12px; font-size: 14px">
            <span style="color:var(--c-ok);font-weight:600">{{ host.healthy }} 健康</span>
            <span style="color:var(--c-warning);font-weight:600">{{ host.warning }} 告警</span>
            <span style="color:var(--c-danger);font-weight:600">{{ host.error }} 错误</span>
            <span
              class="device-score"
              :style="{ background: scoreColor(host.score) }"
            >{{ host.score }}</span>
          </div>
        </div>
        <!-- 指标表格 -->
        <el-table :data="host.metrics" stripe size="small" style="width: 100%">
          <el-table-column prop="check_name" label="指标" min-width="140" />
          <el-table-column label="当前值" width="130">
            <template #default="{ row }">{{ row.current_value }} <span style="color: var(--c-text-muted)">{{ row.unit }}</span></template>
          </el-table-column>
          <el-table-column prop="warning_threshold" label="告警阈值" width="80" />
          <el-table-column prop="error_threshold" label="严重阈值" width="80" />
          <el-table-column label="状态" width="80">
            <template #default="{ row }">
              <el-tag :type="severityTag(row.severity)" size="small" effect="dark">
                {{ severityLabel(row.severity) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="趋势" width="80" align="center">
            <template #default="{ row }">
              <el-tag v-if="row.has_anomaly" type="danger" size="small" effect="plain">异常</el-tag>
              <span v-else style="color: var(--c-text-muted)">—</span>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { previewWithAuth } from '@/utils/download'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Search, Monitor } from '@element-plus/icons-vue'
import { inspectionAPI } from '@/api'
import PageHeader from '@/components/PageHeader.vue'
import { useScoreColor } from '@/composables/useScoreColor'
import { useTimeFormat } from '@/composables/useTimeFormat'

const route = useRoute()
const taskId = Number(route.params.id)
const { scoreColor } = useScoreColor()
const { formatLocale: formatTime } = useTimeFormat()

const task = ref<any>(null)
const results = ref<any[]>([])
const loading = ref(false)
const searchHost = ref('')
const severityFilter = ref('')

// 按设备分组
const hostGroups = computed(() => {
  const map = new Map<string, any>()
  for (const r of results.value) {
    const key = r.host_name
    if (!map.has(key)) {
      map.set(key, { name: r.host_name, ip: r.host_ip, metrics: [], healthy: 0, warning: 0, error: 0, score: 0 })
    }
    const host = map.get(key)!
    host.metrics.push(r)
    if (r.severity === 'healthy') host.healthy++
    else if (r.severity === 'warning') host.warning++
    else if (r.severity === 'error' || r.severity === 'critical') host.error++
  }
  // 计算每台设备评分
  for (const host of map.values()) {
    const total = host.healthy + host.warning + host.error
    host.score = total ? Math.round((host.healthy / total) * 100) : 0
  }
  return Array.from(map.values())
})

// 按搜索和筛选过滤设备
const filteredHosts = computed(() => {
  let hosts = hostGroups.value
  if (searchHost.value) {
    const q = searchHost.value.toLowerCase()
    hosts = hosts.filter((h) => h.name.toLowerCase().includes(q))
  }
  if (severityFilter.value) {
    hosts = hosts.map((h) => ({
      ...h,
      metrics: h.metrics.filter((m: any) => m.severity === severityFilter.value),
    })).filter((h) => h.metrics.length > 0)
  }
  return hosts
})

// 0 分与无评分同显灰（保留原 !s 口径），其余分级统一取自 useScoreColor
const taskScoreColor = computed(() => (task.value?.overall_score ? scoreColor(task.value.overall_score) : 'var(--c-text-muted)'))

function severityTag(s: string) {
  return { healthy: 'success', warning: 'warning', error: 'danger', critical: 'danger' }[s] || 'info'
}
function severityLabel(s: string) {
  return { healthy: '健康', warning: '告警', error: '错误', critical: '严重' }[s] || s
}

function exportReport() {
  const token = localStorage.getItem('patrol_token') || ''
  previewWithAuth(`/reports/export/${taskId}?fmt=html`, token)
}

onMounted(async () => {
  loading.value = true
  try {
    const data = await inspectionAPI.getTaskDetail(taskId)
    task.value = data.task
    results.value = data.results
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.kpi-row { display:grid; grid-template-columns:repeat(5, 1fr); gap:12px; margin-bottom:16px; }
.kpi-card { text-align:center; padding:16px 12px 12px; background:var(--c-card); border:1px solid var(--c-border); border-radius:0; }
.kpi-num { font-family:'IBM Plex Sans','MiSans',sans-serif; font-size:28px; font-weight:600; line-height:36px; }
.kpi-label { font-size:12px; line-height:18px; color:var(--c-text-muted); margin-top:4px; letter-spacing:0.32px; }
@media (max-width: 900px) { .kpi-row { grid-template-columns:repeat(3, 1fr); } }
@media (max-width: 560px) { .kpi-row { grid-template-columns:repeat(2, 1fr); } }
.device-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.device-card {
  background: var(--c-card);
  border-radius: 0;
  overflow: hidden;
  border: 1px solid var(--c-border);
}

.device-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 16px;
  background: var(--c-soft-bg);
  border-bottom: 1px solid var(--c-border);
}

.device-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--c-text);
}

.device-ip {
  font-size: 12px;
  color: var(--c-text-muted);
}

.device-score {
  display: inline-block;
  min-width: 32px;
  height: 22px;
  line-height: 22px;
  text-align: center;
  border-radius: 0;
  color: #fff;
  font-weight: 600;
  font-family: 'IBM Plex Mono', Menlo, monospace;
  font-size: 12px;
  padding: 0 8px;
}
</style>
