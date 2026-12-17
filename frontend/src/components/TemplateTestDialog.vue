<template>
  <el-dialog
    :model-value="modelValue"
    width="min(1040px, 96vw)"
    top="6vh"
    append-to-body
    class="test-dialog"
    :title="dialogTitle"
    @update:model-value="(v: boolean) => emit('update:modelValue', v)"
    @closed="onClosed"
  >
    <div class="test-body">
      <!-- 测试执行中 -->
      <div v-if="running" class="test-state">
        <el-icon class="is-loading" :size="24"><Loading /></el-icon>
        <div class="test-state-title">正在执行巡检测试…</div>
        <div class="test-state-sub">实时拉取 Zabbix 数据并按模板阈值判定，请稍候</div>
      </div>

      <!-- 执行失败 -->
      <template v-else-if="error">
        <el-alert type="error" :closable="false" show-icon :title="error" />
        <div style="margin-top:12px">
          <el-button size="small" type="primary" @click="runTest">重新测试</el-button>
        </div>
      </template>

      <!-- 测试结果 -->
      <template v-else-if="task">
        <div class="test-meta">
          <span>{{ template?.name || task.template_name }}</span>
          <span v-if="task.started_at">· {{ formatTime(task.started_at) }}</span>
          <span v-if="task.duration_seconds != null">· 耗时 {{ task.duration_seconds.toFixed(1) }}s</span>
          <span>· {{ task.total_hosts ?? 0 }} 台设备 / {{ task.total_checks ?? 0 }} 项指标</span>
          <el-tag v-if="task.status === 'failed'" type="danger" size="small">执行失败</el-tag>
        </div>

        <el-alert v-if="task.status === 'failed'" type="error" :closable="false" show-icon
          style="margin-bottom:12px" :title="task.error_message || '测试巡检执行失败'" />

        <div class="test-kpi">
          <div class="test-kpi-item">
            <div class="test-kpi-num" :style="{ color: taskScoreColor }">{{ task.overall_score ?? '—' }}</div>
            <div class="test-kpi-label">综合健康度</div>
          </div>
          <div class="test-kpi-item">
            <div class="test-kpi-num" style="color:var(--c-ok-deep)">{{ task.healthy_count ?? 0 }}</div>
            <div class="test-kpi-label">健康指标</div>
          </div>
          <div class="test-kpi-item">
            <div class="test-kpi-num" :style="{ color: task.warning_count ? 'var(--c-warning-text)' : 'var(--c-text-muted)' }">{{ task.warning_count ?? 0 }}</div>
            <div class="test-kpi-label">告警指标</div>
          </div>
          <div class="test-kpi-item">
            <div class="test-kpi-num" :style="{ color: task.error_count ? 'var(--c-danger)' : 'var(--c-text-muted)' }">{{ task.error_count ?? 0 }}</div>
            <div class="test-kpi-label">错误指标</div>
          </div>
          <div class="test-kpi-item">
            <div class="test-kpi-num" :style="{ color: task.critical_count ? 'var(--c-danger)' : 'var(--c-text-muted)' }">{{ task.critical_count ?? 0 }}</div>
            <div class="test-kpi-label">严重指标</div>
          </div>
          <div class="test-kpi-item">
            <div class="test-kpi-num" :style="{ color: unknownCount ? 'var(--c-warning-text)' : 'var(--c-text-muted)' }">{{ unknownCount }}</div>
            <div class="test-kpi-label">未知指标</div>
          </div>
        </div>

        <!-- 测试发送 -->
        <div class="send-bar">
          <span class="send-label">测试发送</span>
          <el-select v-model="channel" size="small" style="width:110px" @change="sendResult = null">
            <el-option label="邮件" value="email" />
            <el-option label="企业微信" value="wechat" />
            <el-option label="钉钉" value="dingtalk" />
          </el-select>
          <el-input v-if="channel === 'email'" v-model="toAddr" size="small" clearable
            placeholder="收件邮箱（留空使用系统测试邮箱）" style="width:260px" @keyup.enter="sendTest" />
          <el-button size="small" type="primary" :loading="sending" :disabled="running || task.status !== 'completed'"
            @click="sendTest">测试发送</el-button>
          <span v-if="sendResult" class="send-result" :class="sendResult.ok ? 'ok' : 'fail'">{{ sendResult.msg }}</span>
        </div>

        <!-- 设备巡检明细 -->
        <div class="section-head" style="margin-top:16px">
          <div class="section-head-main">
            <h2 class="section-title">设备巡检明细</h2>
            <span class="section-sub">共 {{ filteredHosts.length }} 台设备</span>
          </div>
          <div class="section-tools">
            <el-input v-model="searchHost" placeholder="搜索设备名..." prefix-icon="Search" clearable size="small" style="width:180px" />
            <el-select v-model="severityFilter" placeholder="筛选异常" clearable size="small" style="width:120px">
              <el-option label="全部" value="" />
              <el-option label="健康" value="healthy" />
              <el-option label="告警" value="warning" />
              <el-option label="错误" value="error" />
              <el-option label="严重" value="critical" />
              <el-option label="未知" value="unknown" />
            </el-select>
          </div>
        </div>

        <div v-if="!filteredHosts.length" class="test-empty">无匹配的巡检结果</div>
        <div v-else class="device-list">
          <div v-for="host in filteredHosts" :key="host.key" class="device-card">
            <div class="device-header">
              <div class="device-title">
                <el-icon><Monitor /></el-icon>
                <span class="device-name">{{ host.name }}</span>
                <span v-if="host.ip" class="device-ip">{{ host.ip }}</span>
              </div>
              <div class="device-counts">
                <span style="color:var(--c-ok);font-weight:600">{{ host.healthy }} 健康</span>
                <span style="color:var(--c-warning);font-weight:600">{{ host.warning }} 告警</span>
                <span style="color:var(--c-danger);font-weight:600">{{ host.error }} 错误</span>
                <span style="color:var(--c-danger);font-weight:600">{{ host.critical }} 严重</span>
                <span style="color:var(--c-text-muted);font-weight:600">{{ host.unknown }} 未知</span>
                <span class="device-score" :style="{ background: scoreColor(host.score) }">{{ host.score }}</span>
              </div>
            </div>
            <el-table :data="host.metrics" stripe size="small" style="width:100%">
              <el-table-column label="指标" min-width="130">
                <template #default="{ row }">{{ metricDisplayName(row) }}</template>
              </el-table-column>
              <el-table-column label="当前值" min-width="220">
                <template #default="{ row }">{{ row.current_value }} <span style="color:var(--c-text-muted)">{{ row.unit }}</span></template>
              </el-table-column>
              <el-table-column prop="warning_threshold" label="告警阈值" width="76" />
              <el-table-column prop="error_threshold" label="严重阈值" width="76" />
              <el-table-column label="状态" width="76">
                <template #default="{ row }">
                  <el-tag :type="severityTag(row.severity)" size="small" effect="dark">{{ severityLabel(row.severity) }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="趋势" width="70" align="center">
                <template #default="{ row }">
                  <el-tag v-if="row.has_anomaly" type="danger" size="small" effect="plain">异常</el-tag>
                  <span v-else style="color:var(--c-text-muted)">—</span>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </div>
      </template>
    </div>

    <template #footer>
      <div class="dialog-footer">
        <el-button size="small" :loading="running" @click="runTest">重新测试</el-button>
        <el-button size="small" @click="emit('update:modelValue', false)">关闭</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { Loading, Monitor } from '@element-plus/icons-vue'
import { inspectionAPI } from '@/api'
import type { CheckItem, InspectionResult, InspectionTask } from '@/api/types'
import { useScoreColor } from '@/composables/useScoreColor'
import { useTimeFormat } from '@/composables/useTimeFormat'

interface HostMetricGroup {
  key: string
  name: string
  ip?: string
  metrics: InspectionResult[]
  healthy: number
  warning: number
  error: number
  critical: number
  unknown: number
  score: number
}
const SEVERITY_SCORE: Record<string, number> = {
  healthy: 100,
  warning: 60,
  error: 30,
  critical: 0,
  unknown: 50,
}
function errorText(e: unknown): string {
  const err = e as { response?: { data?: { detail?: string } }; message?: string }
  return err?.response?.data?.detail || err?.message || ''
}

const props = defineProps<{
  modelValue: boolean
  template: { id: number; name: string; checks?: CheckItem[] } | null
}>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()

const { scoreColor } = useScoreColor()
const { formatShort: formatTime } = useTimeFormat()

const running = ref(false)
const error = ref('')
const task = ref<InspectionTask | null>(null)
const results = ref<InspectionResult[]>([])
const searchHost = ref('')
const severityFilter = ref('')
const channel = ref<'email' | 'wechat' | 'dingtalk'>('email')
const toAddr = ref('')
const sending = ref(false)
const sendResult = ref<{ ok: boolean; msg: string } | null>(null)

const dialogTitle = computed(() => `模板测试 · ${props.template?.name || ''}`)
const taskScoreColor = computed(() => (task.value?.overall_score ? scoreColor(task.value.overall_score) : 'var(--c-text-muted)'))
const unknownCount = computed(() => results.value.filter((r) => r.severity === 'unknown').length)

function templateCheckIndex(r: InspectionResult): number {
  const checks = props.template?.checks || []
  // 优先按模板显示名称匹配（结果 check_name 可能形如 "显示名称 · 实例/类型"）
  for (let i = 0; i < checks.length; i++) {
    const name = (checks[i].name || '').trim()
    if (name && (r.check_name === name || r.check_name.startsWith(`${name} · `))) return i
  }
  // 无显示名称时回退到 type + item_key / type 匹配
  const exact = checks.findIndex((c) => c.type === r.check_type && c.item_key && c.item_key === r.item_key)
  if (exact >= 0) return exact
  const byType = checks.findIndex((c) => c.type === r.check_type)
  return byType >= 0 ? byType : checks.length
}

function metricDisplayName(r: InspectionResult): string {
  const checks = props.template?.checks || []
  for (const c of checks) {
    const name = (c.name || '').trim()
    if (name && (r.check_name === name || r.check_name.startsWith(`${name} · `))) return name
  }
  // 兜底：去掉后端附带在显示名称后的 " · 实例/类型" 后缀
  return (r.check_name || '').split(' · ')[0] || r.check_name || '—'
}

function compareHostName(a: HostMetricGroup, b: HostMetricGroup): number {
  // 主排序忽略大小写（zh-CN base 排序仍会把小写字母排在后面），同值再按原大小写/ID 稳定排序
  return a.name.toLowerCase().localeCompare(b.name.toLowerCase(), 'zh-CN', { numeric: true, sensitivity: 'base' })
    || a.name.localeCompare(b.name, 'zh-CN', { numeric: true })
    || a.key.localeCompare(b.key, 'zh-CN', { numeric: true })
}
const hostGroups = computed(() => {
  const map = new Map<string, HostMetricGroup>()
  for (const r of results.value) {
    // 与后端一致按 host_id 聚合（同名主机不合并），缺失时回退 host_name
    const key = r.host_id != null ? String(r.host_id) : (r.host_name || '未知设备')
    if (!map.has(key)) {
      map.set(key, {
        key, name: r.host_name || '未知设备', ip: r.host_ip,
        metrics: [], healthy: 0, warning: 0, error: 0, critical: 0, unknown: 0, score: 0,
      })
    }
    const host = map.get(key)!
    host.metrics.push(r)
    if (r.severity === 'healthy') host.healthy++
    else if (r.severity === 'warning') host.warning++
    else if (r.severity === 'error') host.error++
    else if (r.severity === 'critical') host.critical++
    else if (r.severity === 'unknown') host.unknown++
  }
  const hosts = Array.from(map.values())
  for (const host of hosts) {
    host.metrics.sort((a, b) => {
      const ai = templateCheckIndex(a)
      const bi = templateCheckIndex(b)
      if (ai !== bi) return ai - bi
      return (a.check_name || '').localeCompare(b.check_name || '', 'zh-CN', { numeric: true })
    })
    const total = host.metrics.length
    const sum = host.metrics.reduce((acc, m) => acc + (SEVERITY_SCORE[m.severity] ?? 50), 0)
    host.score = total ? Math.round((sum / total) * 10) / 10 : 0
  }
  // 设备固定按名称自然升序（如 RDS-RD-001、RDS-RD-002…），避免结果按严重度排序导致首台设备漂移
  return hosts.sort(compareHostName)
})

const filteredHosts = computed(() => {
  let hosts = hostGroups.value
  const q = searchHost.value.trim().toLowerCase()
  if (q) hosts = hosts.filter((h) => h.name.toLowerCase().includes(q))
  if (severityFilter.value) {
    hosts = hosts
      .map((h) => ({ ...h, metrics: h.metrics.filter((m) => m.severity === severityFilter.value) }))
      .filter((h) => h.metrics.length > 0)
  }
  return hosts
})

function severityTag(s: string) {
  return ({ healthy: 'success', warning: 'warning', error: 'danger', critical: 'danger', unknown: 'info' } as Record<string, string>)[s] || 'info'
}
function severityLabel(s: string) {
  return ({ healthy: '健康', warning: '告警', error: '错误', critical: '严重', unknown: '未知' } as Record<string, string>)[s] || s
}

function resetState() {
  error.value = ''
  task.value = null
  results.value = []
  searchHost.value = ''
  severityFilter.value = ''
  sendResult.value = null
}

async function runTest() {
  if (!props.template?.id || running.value) return
  resetState()
  running.value = true
  try {
    const created = await inspectionAPI.runTest(props.template.id) as InspectionTask
    if (!created?.id) throw new Error('未返回测试任务')
    // M9：后端异步执行，轮询任务详情直到 completed/failed
    let data = await inspectionAPI.getTaskDetail(created.id)
    let guard = 0
    while (props.modelValue && data.task && ['pending', 'running'].includes(data.task.status) && guard < 600) {
      await new Promise((r) => setTimeout(r, 1000))
      guard += 1
      if (!props.modelValue) return
      data = await inspectionAPI.getTaskDetail(created.id)
    }
    if (data.task && ['pending', 'running'].includes(data.task.status)) {
      error.value = '测试执行超时，请稍后到巡检任务中查看结果或重新测试'
      return
    }
    task.value = data.task ?? null
    results.value = data.results || []
    if (data.task?.status === 'failed') error.value = data.task?.error_message || '测试执行失败'
  } catch (e: unknown) {
    error.value = errorText(e) || '测试执行失败，请检查 Zabbix 配置或模板'
  } finally {
    running.value = false
  }
}

async function sendTest() {
  if (!task.value?.id || task.value.status !== 'completed' || sending.value) return
  sending.value = true
  sendResult.value = null
  try {
    const res = await inspectionAPI.testSend(task.value.id, {
      channel: channel.value,
      to_addr: channel.value === 'email' ? toAddr.value.trim() : '',
    })
    sendResult.value = { ok: !!res?.success, msg: res?.message || (res?.success ? '测试消息已发送' : '发送失败') }
  } catch (e: unknown) {
    sendResult.value = { ok: false, msg: errorText(e) || '发送失败，请稍后重试' }
  } finally {
    sending.value = false
  }
}

function onClosed() {
  running.value = false
  resetState()
}

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) runTest()
  },
)
</script>

<style scoped>
.test-body { min-height: 160px; }
.test-state { text-align: center; padding: 48px 16px; color: var(--c-text-muted); }
.test-state-title { margin-top: 10px; font-size: 14px; font-weight: 600; color: var(--c-text); }
.test-state-sub { margin-top: 4px; font-size: 12px; }
.test-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 6px; font-size: 12px; color: var(--c-text-muted); margin-bottom: 12px; }

.test-kpi { display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; margin-bottom: 14px; }
.test-kpi-item { text-align: center; padding: 12px 8px 10px; background: var(--c-card); border: 1px solid var(--c-border); border-radius: 0; }
.test-kpi-num { font-family: 'IBM Plex Sans', 'MiSans', sans-serif; font-size: 24px; font-weight: 600; line-height: 30px; }
.test-kpi-label { font-size: 12px; line-height: 18px; color: var(--c-text-muted); margin-top: 2px; }

.send-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 10px 12px; background: var(--c-soft-bg); border: 1px solid var(--c-border); border-radius: 0; }
.send-label { font-size: 13px; font-weight: 600; color: var(--c-heading); margin-right: 2px; }
.send-result { font-size: 12px; }
.send-result.ok { color: var(--c-ok-deep); }
.send-result.fail { color: var(--c-danger); }

.device-list { display: flex; flex-direction: column; gap: 10px; max-height: 46vh; overflow-y: auto; padding-right: 2px; }
.device-card { flex-shrink: 0; background: var(--c-card); border: 1px solid var(--c-border); border-radius: 0; overflow: hidden; }
.device-header { display: flex; justify-content: space-between; align-items: center; padding: 8px 12px; background: var(--c-soft-bg); border-bottom: 1px solid var(--c-border); }
.device-title { display: flex; align-items: center; gap: 6px; }
.device-name { font-size: 13px; font-weight: 600; color: var(--c-text); }
.device-ip { font-size: 12px; color: var(--c-text-muted); }
.device-counts { display: flex; align-items: center; gap: 10px; font-size: 12px; }
.device-score { display: inline-block; min-width: 30px; height: 20px; line-height: 20px; text-align: center; border-radius: 0; color: #fff; font-weight: 600; font-family: 'IBM Plex Mono', Menlo, monospace; font-size: 12px; padding: 0 6px; }
.test-empty { text-align: center; padding: 28px 12px; color: var(--c-text-muted); font-size: 13px; }
.dialog-footer { display: flex; justify-content: flex-end; gap: 8px; }

@media (max-width: 720px) {
  .test-kpi { grid-template-columns: repeat(2, 1fr); }
  .device-list { max-height: 40vh; }
}
</style>
