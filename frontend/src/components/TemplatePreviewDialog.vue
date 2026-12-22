<template>
  <el-dialog
    :model-value="modelValue"
    width="min(1180px, 96vw)"
    top="6vh"
    append-to-body
    class="preview-dialog"
    :title="dialogTitle"
    @update:model-value="(v: boolean) => emit('update:modelValue', v)"
    @closed="onClosed"
  >
    <div class="preview-body">
      <!-- 巡检预览执行中 -->
      <div v-if="running" class="preview-state">
        <el-icon class="is-loading" :size="24"><Loading /></el-icon>
        <div class="preview-state-title">正在执行巡检预览…</div>
        <div class="preview-state-sub">实时拉取 Zabbix 数据并按模板阈值判定，请稍候</div>
      </div>

      <!-- 执行失败 -->
      <template v-else-if="error">
        <el-alert type="error" :closable="false" show-icon :title="error" />
        <div style="margin-top:12px">
          <el-button size="small" type="primary" @click="runPreview">重新执行</el-button>
        </div>
      </template>

      <!-- 巡检预览结果 -->
      <template v-else-if="task">
        <div class="preview-meta">
          <span>{{ template?.name || task.template_name }}</span>
          <span v-if="task.started_at">· {{ formatTime(task.started_at) }}</span>
          <span v-if="task.duration_seconds != null">· 耗时 {{ task.duration_seconds.toFixed(1) }}s</span>
          <span>· {{ task.total_hosts ?? 0 }} 台设备 / {{ task.total_checks ?? 0 }} 项指标</span>
          <el-tag v-if="task.status === 'failed'" type="danger" size="small">执行失败</el-tag>
        </div>

        <el-alert v-if="task.status === 'failed'" type="error" :closable="false" show-icon
          style="margin-bottom:12px" :title="task.error_message || '巡检预览执行失败'" />

        <div class="preview-kpi">
          <div class="preview-kpi-item">
            <div class="preview-kpi-num" :style="{ color: taskScoreColor }">{{ task.overall_score ?? '—' }}</div>
            <div class="preview-kpi-label">综合健康度</div>
          </div>
          <div class="preview-kpi-item">
            <div class="preview-kpi-num" style="color:var(--c-ok-deep)">{{ task.healthy_count ?? 0 }}</div>
            <div class="preview-kpi-label">健康指标</div>
          </div>
          <div class="preview-kpi-item">
            <div class="preview-kpi-num" :style="{ color: task.warning_count ? 'var(--c-warning-text)' : 'var(--c-text-muted)' }">{{ task.warning_count ?? 0 }}</div>
            <div class="preview-kpi-label">告警指标</div>
          </div>
          <div class="preview-kpi-item">
            <div class="preview-kpi-num" :style="{ color: task.error_count ? 'var(--c-danger)' : 'var(--c-text-muted)' }">{{ task.error_count ?? 0 }}</div>
            <div class="preview-kpi-label">错误指标</div>
          </div>
          <div class="preview-kpi-item">
            <div class="preview-kpi-num" :style="{ color: task.critical_count ? 'var(--c-danger)' : 'var(--c-text-muted)' }">{{ task.critical_count ?? 0 }}</div>
            <div class="preview-kpi-label">严重指标</div>
          </div>
          <div class="preview-kpi-item">
            <div class="preview-kpi-num" :style="{ color: unknownCount ? 'var(--c-warning-text)' : 'var(--c-text-muted)' }">{{ unknownCount }}</div>
            <div class="preview-kpi-label">未知指标</div>
          </div>
        </div>

        <div v-if="scoreDimensions.length" class="dim-strip">
          <div class="dim-strip-head">
            <span class="dim-strip-title">五维健康评分</span>
            <span v-if="task.score_detail?.forced_downgrade" class="dim-forced">
              强制降级 · 综合分封顶 59<template v-if="task.score_detail.forced_downgrade_reasons?.length">（{{ task.score_detail.forced_downgrade_reasons.join('、') }}）</template>
            </span>
            <span v-else class="dim-strip-sub">
              覆盖 {{ task.score_detail?.coverage?.covered_dimensions ?? 0 }}/{{ task.score_detail?.coverage?.total_dimensions ?? 5 }} 维度
            </span>
          </div>
          <div class="dim-grid">
            <div v-for="d in scoreDimensions" :key="d.key" class="dim-cell" :class="{ 'is-uncovered': !d.covered }">
              <div class="dim-name">{{ d.label }} <span class="dim-weight">{{ d.weight }}%</span></div>
              <div class="dim-score" :style="{ color: scoreColor(d.score) }">{{ d.covered ? d.score : '—' }}</div>
              <div class="dim-sub">{{ d.covered ? `${d.total_checks ?? 0} 项 · 扣 ${d.deduction_total ?? 0}` : '未覆盖（按 0 分计）' }}</div>
            </div>
          </div>
        </div>

        <!-- 试发通知 -->
        <div class="send-bar">
          <span class="send-label">试发通知</span>
          <el-select v-model="channel" size="small" style="width:110px" @change="sendResult = null">
            <el-option label="邮件" value="email" />
            <el-option label="企业微信" value="wechat" />
            <el-option label="钉钉" value="dingtalk" />
          </el-select>
          <el-input v-if="channel === 'email'" v-model="toAddr" size="small" clearable
            placeholder="收件邮箱（留空使用系统测试邮箱）" style="width:260px" @keyup.enter="sendPreview" />
          <el-button size="small" type="primary" :loading="sending" :disabled="running || task.status !== 'completed'"
            @click="sendPreview">试发通知</el-button>
          <span v-if="sendResult" class="send-result" :class="sendResult.ok ? 'ok' : 'fail'">{{ sendResult.msg }}</span>
        </div>

        <!-- 设备巡检明细：设备 × 检查项矩阵 -->
        <div class="section-head" style="margin-top:16px">
          <div class="section-head-main">
            <h2 class="section-title">设备巡检明细</h2>
            <span class="section-sub">
              {{ hasActiveFilter
                ? `筛选后 ${filteredHosts.length} / ${matrix.hosts.length} 台设备`
                : `共 ${matrix.hosts.length} 台设备` }}
            </span>
          </div>
          <div class="section-tools">
            <el-input v-model="searchHost" placeholder="搜索设备名 / IP..." :prefix-icon="Search" clearable size="small" style="width:180px" />
            <el-select v-model="severityFilter" placeholder="筛选设备状态" clearable size="small" style="width:132px">
              <el-option label="全部设备" value="" />
              <el-option label="仅看异常" value="abnormal" />
              <el-option label="含健康" value="healthy" />
              <el-option label="含告警" value="warning" />
              <el-option label="含错误" value="error" />
              <el-option label="含严重" value="critical" />
              <el-option label="含未知" value="unknown" />
            </el-select>
            <el-button size="small" :loading="exporting"
              :disabled="task.status !== 'completed' || !matrix.hosts.length" @click="exportDetail">
              导出 Excel
            </el-button>
          </div>
        </div>

        <div v-if="!matrix.hosts.length" class="preview-empty">暂无设备检查结果</div>
        <div v-else-if="!filteredHosts.length" class="preview-empty">无匹配的巡检结果</div>
        <template v-else>
          <div class="matrix-hint">每行一台设备；同一检查项的多实例展开为二级列，缺失实例显示 —；悬停单元格查看阈值与异常详情</div>
          <div class="matrix-scroll" tabindex="0" role="region" aria-label="设备巡检明细矩阵">
            <table class="matrix-table">
              <thead>
                <tr>
                  <th class="matrix-th fixed col-host" rowspan="2" scope="col">设备名称</th>
                  <th class="matrix-th fixed col-ip" rowspan="2" scope="col">IP</th>
                  <th class="matrix-th fixed col-score" rowspan="2" scope="col">评分</th>
                  <template v-for="group in matrix.groups" :key="group.name">
                    <th v-if="group.multi" class="matrix-th group-th" :colspan="group.metrics.length" scope="colgroup">
                      {{ group.name }}
                    </th>
                    <th v-else class="matrix-th single-th" rowspan="2" scope="col">
                      <div>{{ group.name }}</div>
                      <div v-if="group.metrics[0]?.label" class="th-instance">{{ group.metrics[0].label }}</div>
                    </th>
                  </template>
                </tr>
                <tr>
                  <template v-for="group in matrix.groups" :key="`${group.name}-sub`">
                    <template v-if="group.multi">
                      <th v-for="metric in group.metrics" :key="`${group.name}-${metric.key}`" class="matrix-th sub-th" scope="col">
                        {{ metric.label }}
                      </th>
                    </template>
                  </template>
                </tr>
              </thead>
              <tbody>
                <tr v-for="host in filteredHosts" :key="host.key">
                  <td class="matrix-td fixed col-host host-cell">
                    <div class="host-name" :title="host.name">{{ host.name }}</div>
                    <div class="host-badges">
                      <template v-if="host.counts.warning || host.counts.error || host.counts.critical || host.counts.unknown">
                        <span v-if="host.counts.warning" class="hb hb-warn">告警 {{ host.counts.warning }}</span>
                        <span v-if="host.counts.error" class="hb hb-err">错误 {{ host.counts.error }}</span>
                        <span v-if="host.counts.critical" class="hb hb-err">严重 {{ host.counts.critical }}</span>
                        <span v-if="host.counts.unknown" class="hb hb-unknown">未知 {{ host.counts.unknown }}</span>
                      </template>
                      <span v-else class="hb hb-ok">全部健康</span>
                    </div>
                  </td>
                  <td class="matrix-td fixed col-ip ip-cell" :title="host.ip">{{ host.ip || '—' }}</td>
                  <td class="matrix-td fixed col-score score-cell">
                    <span class="score-badge" :style="{ background: scoreColor(host.score) }">{{ host.score }}</span>
                  </td>
                  <template v-for="group in matrix.groups" :key="`${host.key}-${group.name}`">
                    <td
                      v-for="metric in group.metrics"
                      :key="`${host.key}-${group.name}-${metric.key}`"
                      class="matrix-td value-td"
                      :class="cellClass(host, group, metric.key)"
                      :title="cellTitle(host, group, metric)"
                    >
                      <template v-if="getCell(host, group.name, metric.key).length">
                        <div v-for="(r, i) in getCell(host, group.name, metric.key)" :key="i" class="cell-value-line">
                          <span>{{ formatResultValue(r) }}</span>
                          <span v-if="r.has_anomaly" class="trend-flag">趋势异常</span>
                        </div>
                      </template>
                      <span v-else class="value-empty">—</span>
                    </td>
                  </template>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </template>
    </div>

    <template #footer>
      <div class="dialog-footer">
        <el-button size="small" :loading="running" @click="runPreview">重新执行</el-button>
        <el-button size="small" @click="emit('update:modelValue', false)">关闭</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { Loading, Search } from '@element-plus/icons-vue'
import { inspectionAPI } from '@/api/inspections'
import type { CheckItem, InspectionResult, InspectionTask } from '@/api/types'
import { useScoreColor } from '@/composables/useScoreColor'
import { useTimeFormat } from '@/composables/useTimeFormat'
import { downloadWithAuth } from '@/utils/download'
import {
  buildInspectionMatrix,
  formatResultValue,
  normalizeSeverity,
  worstSeverity,
  type MatrixGroup,
  type MatrixHost,
  type SeverityKey,
} from '@/utils/inspectionMatrix'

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
const exporting = ref(false)
const sendResult = ref<{ ok: boolean; msg: string } | null>(null)

const dialogTitle = computed(() => `巡检预览 · ${props.template?.name || ''}`)
const taskScoreColor = computed(() => {
  const score = task.value?.overall_score
  return score != null ? scoreColor(score) : 'var(--c-text-muted)'
})
const unknownCount = computed(() => results.value.filter((r) => normalizeSeverity(r.severity) === 'unknown').length)
const scoreDimensions = computed(() => {
  const dims = task.value?.score_detail?.dimension_scores || {}
  return Object.entries(dims).map(([key, d]) => ({ key, ...d }))
})

const matrix = computed(() => buildInspectionMatrix(results.value, props.template?.checks || []))

const hasActiveFilter = computed(() => !!searchHost.value.trim() || !!severityFilter.value)

const filteredHosts = computed(() => {
  const query = searchHost.value.trim().toLowerCase()
  const filter = severityFilter.value
  return matrix.value.hosts.filter((host) => {
    if (query && !host.name.toLowerCase().includes(query) && !host.ip.toLowerCase().includes(query)) return false
    if (filter === 'abnormal') {
      return host.counts.warning + host.counts.error + host.counts.critical + host.counts.unknown > 0
    }
    if (filter) return host.counts[filter as SeverityKey] > 0
    return true
  })
})

const SEVERITY_LABELS: Record<SeverityKey, string> = {
  healthy: '健康',
  warning: '告警',
  error: '错误',
  critical: '严重',
  unknown: '未知',
}

function severityLabel(s: string | null | undefined): string {
  return SEVERITY_LABELS[normalizeSeverity(s)]
}

function getCell(host: MatrixHost, groupName: string, metricKey: string): InspectionResult[] {
  return host.cells[groupName]?.[metricKey] || []
}

function cellClass(host: MatrixHost, group: MatrixGroup, metricKey: string): string {
  const cellResults = getCell(host, group.name, metricKey)
  if (!cellResults.length) return 'sev-empty'
  return `sev-${worstSeverity(cellResults)}`
}

function cellTitle(host: MatrixHost, group: MatrixGroup, metric: { key: string; label: string }): string {
  const fullName = metric.label ? `${group.name} · ${metric.label}` : group.name
  const cellResults = getCell(host, group.name, metric.key)
  if (!cellResults.length) return `${fullName}：无检查结果`
  const lines: string[] = []
  for (const r of cellResults) {
    lines.push(fullName)
    lines.push(`当前值：${formatResultValue(r)}`)
    lines.push(`状态：${severityLabel(r.severity)}`)
    if (r.warning_threshold) lines.push(`告警阈值：${r.warning_threshold}`)
    if (r.error_threshold) lines.push(`严重阈值：${r.error_threshold}`)
    if (r.has_anomaly) lines.push('趋势异常：是')
    if (r.anomaly_detail != null) {
      let detail = ''
      try {
        detail = typeof r.anomaly_detail === 'string' ? r.anomaly_detail : JSON.stringify(r.anomaly_detail)
      } catch {
        detail = String(r.anomaly_detail)
      }
      if (detail) lines.push(`异常详情：${detail.slice(0, 300)}`)
    }
  }
  return lines.join('\n')
}

function resetState() {
  error.value = ''
  task.value = null
  results.value = []
  searchHost.value = ''
  severityFilter.value = ''
  sendResult.value = null
}

async function runPreview() {
  if (!props.template?.id || running.value) return
  resetState()
  running.value = true
  try {
    const created = await inspectionAPI.runPreview(props.template.id) as InspectionTask
    if (!created?.id) throw new Error('未返回巡检预览任务')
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
      error.value = '巡检预览执行超时，请稍后到巡检任务中查看结果或重新执行'
      return
    }
    task.value = data.task ?? null
    results.value = data.results || []
    if (data.task?.status === 'failed') error.value = data.task?.error_message || '巡检预览执行失败'
  } catch (e: unknown) {
    error.value = errorText(e) || '巡检预览执行失败，请检查 Zabbix 配置或模板'
  } finally {
    running.value = false
  }
}

async function sendPreview() {
  if (!task.value?.id || task.value.status !== 'completed' || sending.value) return
  sending.value = true
  sendResult.value = null
  try {
    const res = await inspectionAPI.sendPreview(task.value.id, {
      channel: channel.value,
      to_addr: channel.value === 'email' ? toAddr.value.trim() : '',
    })
    sendResult.value = { ok: !!res?.success, msg: res?.message || (res?.success ? '预览通知已发送' : '发送失败') }
  } catch (e: unknown) {
    sendResult.value = { ok: false, msg: errorText(e) || '发送失败，请稍后重试' }
  } finally {
    sending.value = false
  }
}

async function exportDetail() {
  if (!task.value?.id || task.value.status !== 'completed' || exporting.value) return
  exporting.value = true
  const templateName = props.template?.name || task.value.template_name || '巡检任务'
  try {
    await downloadWithAuth(
      `/inspections/tasks/${task.value.id}/export`,
      localStorage.getItem('patrol_token') || '',
      `巡检预览明细_${templateName}.xlsx`,
    )
  } finally {
    exporting.value = false
  }
}

function onClosed() {
  running.value = false
  exporting.value = false
  resetState()
}

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) runPreview()
  },
)
</script>

<style scoped>
.preview-body { min-height: 160px; }
.preview-state { text-align: center; padding: 48px 16px; color: var(--c-text-muted); }
.preview-state-title { margin-top: 10px; font-size: 14px; font-weight: 600; color: var(--c-text); }
.preview-state-sub { margin-top: 4px; font-size: 12px; }
.preview-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 6px; font-size: 12px; color: var(--c-text-muted); margin-bottom: 12px; }

.preview-kpi { display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; margin-bottom: 14px; }
.preview-kpi-item { text-align: center; padding: 12px 8px 10px; background: var(--c-card); border: 1px solid var(--c-border); border-radius: 0; }
.preview-kpi-num { font-family: 'IBM Plex Sans', 'MiSans', sans-serif; font-size: 24px; font-weight: 600; line-height: 30px; }
.preview-kpi-label { font-size: 12px; line-height: 18px; color: var(--c-text-muted); margin-top: 2px; }

.send-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 10px 12px; background: var(--c-soft-bg); border: 1px solid var(--c-border); border-radius: 0; }
.send-label { font-size: 13px; font-weight: 600; color: var(--c-heading); margin-right: 2px; }
.send-result { font-size: 12px; }
.send-result.ok { color: var(--c-ok-deep); }
.send-result.fail { color: var(--c-danger); }

.matrix-hint { font-size: 12px; line-height: 18px; color: var(--c-text-muted); margin-bottom: 6px; }
.matrix-scroll { max-height: 48vh; overflow: auto; border: 1px solid var(--c-border); background: var(--c-card); outline: none; }
.matrix-scroll:focus-visible { box-shadow: 0 0 0 2px var(--c-blue); }
.matrix-table {
  --col-host: 170px;
  --col-ip: 112px;
  --col-score: 72px;
  width: max-content;
  min-width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 12px;
}
.matrix-th {
  position: sticky;
  z-index: 2;
  box-sizing: border-box;
  padding: 6px 8px;
  background: var(--c-table-head-bg);
  color: var(--c-heading);
  font-weight: 600;
  line-height: 16px;
  text-align: center;
  vertical-align: middle;
  white-space: normal;
  border-right: 1px solid var(--c-border);
  border-bottom: 1px solid var(--c-table-head-border);
}
.matrix-table thead tr:first-child { height: 34px; }
.matrix-table thead tr:nth-child(2) { height: 32px; }
.matrix-table thead tr:first-child .matrix-th { top: 0; }
.matrix-table thead tr:nth-child(2) .matrix-th { top: 34px; }
.matrix-th.group-th { border-bottom: 1px solid var(--c-border); }
.matrix-th.sub-th { font-weight: 500; color: var(--c-text-sub); }
.matrix-th.single-th { min-width: 112px; }
.th-instance { margin-top: 2px; font-size: 12px; font-weight: 500; color: var(--c-text-sub); }
.matrix-th.fixed { z-index: 4; }

.matrix-td {
  padding: 6px 8px;
  background-color: inherit;
  color: var(--c-text);
  vertical-align: middle;
  border-right: 1px solid var(--c-border);
  border-bottom: 1px solid var(--c-border);
}
.matrix-table tbody tr { background: var(--c-card); }
.matrix-table tbody tr:nth-child(even) { background: var(--c-stripe-bg); }
.matrix-td.fixed { position: sticky; z-index: 1; }
.matrix-th.col-host, .matrix-td.col-host { left: 0; width: var(--col-host); min-width: var(--col-host); max-width: var(--col-host); }
.matrix-th.col-ip, .matrix-td.col-ip { left: var(--col-host); width: var(--col-ip); min-width: var(--col-ip); max-width: var(--col-ip); }
.matrix-th.col-score, .matrix-td.col-score { left: calc(var(--col-host) + var(--col-ip)); width: var(--col-score); min-width: var(--col-score); max-width: var(--col-score); }
.matrix-td.col-score { box-shadow: 2px 0 4px rgba(0, 0, 0, 0.06); }

.host-cell { text-align: left; }
.host-name { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.host-badges { display: flex; flex-wrap: wrap; gap: 2px 6px; margin-top: 3px; font-size: 11px; line-height: 15px; }
.hb { font-weight: 600; white-space: nowrap; }
.hb-ok { color: var(--c-ok-deep); }
.hb-warn { color: var(--c-warning-text); }
.hb-err { color: var(--c-danger); }
.hb-unknown { color: var(--c-text-muted); }
.ip-cell { color: var(--c-text-muted); font-family: 'IBM Plex Mono', Menlo, monospace; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.score-cell { text-align: center; }
.score-badge { display: inline-block; min-width: 32px; padding: 1px 6px; font-family: 'IBM Plex Mono', Menlo, monospace; font-size: 12px; font-weight: 600; line-height: 18px; color: #fff; }
.value-td { min-width: 96px; max-width: 160px; text-align: center; }
.value-td.sev-warning { background-color: var(--c-warn-soft); color: var(--c-warning-text); }
.value-td.sev-error, .value-td.sev-critical { background-color: var(--c-danger-soft); color: var(--c-danger); }
.value-td.sev-unknown { background-color: var(--c-soft-bg); color: var(--c-text-muted); }
.value-td.sev-empty { color: var(--c-text-muted); }
.cell-value-line { display: flex; align-items: center; justify-content: center; flex-wrap: wrap; gap: 4px; line-height: 18px; }
.cell-value-line + .cell-value-line { margin-top: 2px; padding-top: 2px; border-top: 1px dashed var(--c-border); }
.trend-flag { padding: 0 4px; font-size: 10px; font-weight: 600; line-height: 16px; color: var(--c-danger); background: var(--c-danger-soft); }
.value-empty { color: var(--c-text-muted); }

.preview-empty { text-align: center; padding: 28px 12px; color: var(--c-text-muted); font-size: 13px; }
.dialog-footer { display: flex; justify-content: flex-end; gap: 8px; }

@media (max-width: 720px) {
  .preview-kpi { grid-template-columns: repeat(2, 1fr); }
  .matrix-scroll { max-height: 42vh; }
  .matrix-table { --col-host: 136px; --col-ip: 92px; --col-score: 62px; }
  .section-tools { width: 100%; }
}

@media (max-width: 560px) {
  .matrix-table { --col-host: 126px; --col-score: 60px; }
  .col-ip { display: none; }
  .matrix-th.col-score, .matrix-td.col-score { left: var(--col-host); }
}

.dim-strip { margin-top: 12px; border: 1px solid var(--c-border); background: var(--c-surface); padding: 10px 12px; }
.dim-strip-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; }
.dim-strip-title { font-size: 13px; font-weight: 600; color: var(--c-text); }
.dim-strip-sub { font-size: 12px; color: var(--c-text-muted); }
.dim-forced { font-size: 12px; color: var(--c-danger); font-weight: 600; }
.dim-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 8px; }
.dim-cell { border-left: 2px solid var(--c-blue); padding: 6px 8px; background: var(--c-surface-alt, var(--c-surface)); }
.dim-cell.is-uncovered { border-left-color: var(--c-border); opacity: 0.72; }
.dim-name { font-size: 12px; color: var(--c-text-sub); }
.dim-weight { font-family: 'IBM Plex Mono', monospace; color: var(--c-text-muted); }
.dim-score { font-family: 'IBM Plex Mono', monospace; font-size: 20px; font-weight: 600; line-height: 26px; }
.dim-sub { font-size: 11px; color: var(--c-text-muted); }
@media (max-width: 760px) { .dim-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
