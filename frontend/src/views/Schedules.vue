<!-- 执行任务明细（v1.5.0）：巡检执行任务的运行时视图。
     计划的创建/模板编排/收件配置已上移至「巡检计划」页（Plans.vue），
     本页仅保留：查看归属、启停、手动执行、历史、删除。 -->
<template>
  <div class="page-container">
    <h2 class="title">执行任务明细</h2>
    <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
      title="执行任务由「巡检计划」自动编排维护（模板/时刻/收件人请在计划页调整）。本页用于查看运行状态、临时启停、手动执行与排查历史。" />

    <el-table :data="jobs" v-loading="loading" stripe style="width:100%">
      <el-table-column prop="id" label="ID" width="55" align="center" />
      <el-table-column label="任务名称" min-width="200">
        <template #default="{ row }">
          <span style="font-weight:500">{{ row.name }}</span>
        </template>
      </el-table-column>
      <el-table-column label="归属计划" width="150">
        <template #default="{ row }">
          <el-tag v-if="planName(row.plan_id)" size="small" type="primary" effect="plain">
            {{ planName(row.plan_id) }}
          </el-tag>
          <el-tag v-else size="small" type="info" effect="plain">手工/存量</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="调度" width="170">
        <template #default="{ row }">
          <span style="font-size:12px">{{ cronText(row) }}</span>
          <div class="mono" style="font-size:10px;color:var(--c-text-muted)">{{ row.cron_expression || row.schedule_type }}</div>
        </template>
      </el-table-column>
      <el-table-column label="上次执行" width="150">
        <template #default="{ row }">
          <span class="mono" style="font-size:12px">{{ fmtShort(row.last_run_at) }}</span>
          <el-tooltip v-if="row.last_run_status === 'failed' && row.last_run_error" :content="row.last_run_error" placement="top">
            <div><el-tag size="small" type="danger">失败</el-tag></div>
          </el-tooltip>
          <el-tag v-else-if="row.last_run_status === 'success'" size="small" type="success">成功</el-tag>
          <el-tag v-else-if="!row.last_run_at" size="small" type="info">未执行</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="下次执行" width="110">
        <template #default="{ row }">
          <span class="mono" style="font-size:12px">{{ row.enabled ? fmtShort(row.next_run_at) : '—' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="启用" width="65" align="center">
        <template #default="{ row }">
          <el-switch :model-value="row.enabled" size="small" @change="(v: boolean) => toggle(row, v)" />
        </template>
      </el-table-column>
      <el-table-column label="操作" width="185" fixed="right">
        <template #default="{ row }">
          <el-button size="small" :loading="running[row.id]" style="font-size:11px" @click="runNow(row)">执行</el-button>
          <el-button size="small" style="font-size:11px" @click="showHistory(row)">历史</el-button>
          <el-popconfirm title="删除该执行任务？" @confirm="remove(row)">
            <template #reference>
              <el-button size="small" type="danger" style="font-size:11px">删除</el-button>
            </template>
          </el-popconfirm>
        </template>
      </el-table-column>
    </el-table>
    <el-empty v-if="!loading && !jobs.length" description="暂无执行任务——请到「巡检计划」页创建计划自动编排" />

    <el-dialog v-model="histVisible" :title="'执行历史 · ' + histName" width="680px">
      <el-table :data="histTasks" v-loading="histLoading" size="small" style="width:100%">
        <el-table-column label="时间" width="120">
          <template #default="{ row }"><span class="mono">{{ fmtShort(row.started_at || row.finished_at) }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'completed' ? 'success' : row.status === 'failed' ? 'danger' : 'warning'">
              {{ { completed: '完成', failed: '失败', running: '执行中' }[row.status] || row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="overall_score" label="得分" width="70" />
        <el-table-column label="问题(告/错/严)" width="120">
          <template #default="{ row }">{{ row.warning_count }} / {{ row.error_count }} / {{ row.critical_count }}</template>
        </el-table-column>
        <el-table-column label="耗时" width="80">
          <template #default="{ row }">{{ row.duration_seconds ? row.duration_seconds.toFixed(1) + 's' : '—' }}</template>
        </el-table-column>
        <el-table-column label="" width="70">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="router.push('/tasks/' + row.id)">报告 →</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import http from '@/api/http'
import { inspectionAPI } from '@/api'
import { useTimeFormat } from '@/composables/useTimeFormat'

const router = useRouter()
const { formatShort: fmtShort } = useTimeFormat()

const loading = ref(false)
const jobs = ref<any[]>([])
const plans = ref<any[]>([])
const running = ref<Record<number, boolean>>({})

function planName(pid: number | null) {
  if (!pid) return ''
  return plans.value.find((p: any) => p.id === pid)?.name || `计划#${pid}`
}

// cron → 人话（覆盖计划编排生成的常见形态，其他回退原表达式）
function cronText(row: any) {
  const c = row.cron_expression || ''
  const m = c.match(/^(\d+)\s+(\d+)\s+(\S+)\s+\*\s+(\S+)$/)
  if (m && row.schedule_type === 'cron') {
    const [, mm, hh, dom, dow] = m
    const t = `${hh.padStart(2, '0')}:${mm.padStart(2, '0')}`
    if (dom !== '*' && dow === '*') return `每月${+dom}日 ${t}`
    if (dow !== '*' && dom === '*') {
      const map: Record<string, string> = { mon: '一', tue: '二', wed: '三', thu: '四', fri: '五', sat: '六', sun: '日', '0': '日', '1': '一', '2': '二', '3': '三', '4': '四', '5': '五', '6': '六' }
      return `每周${map[dow] || dow} ${t}`
    }
    if (dom === '*' && dow === '*') return `每天 ${t}`
  }
  return c || row.schedule_type || '—'
}

async function load() {
  loading.value = true
  try {
    jobs.value = await http.get('/scheduler') as any
    plans.value = await http.get('/report-plans') as any
  } catch { jobs.value = [] }
  finally { loading.value = false }
}

async function toggle(row: any, v: boolean) {
  try {
    await http.put(`/scheduler/${row.id}`, { enabled: v })
    row.enabled = v
    ElMessage.success(v ? '已启用' : '已暂停（所属计划重新保存时会按计划配置恢复）')
    load()
  } catch (e: any) { ElMessage.error(e?.response?.data?.detail || '操作失败') }
}

async function runNow(row: any) {
  if (!row.template_id) { ElMessage.warning('未关联模板'); return }
  running.value = { ...running.value, [row.id]: true }
  try {
    const resp: any = await http.post(`/inspections/run/${row.template_id}?schedule_job_id=${row.id}`, null, { timeout: 600000 })
    if (resp?.status === 'completed') ElMessage.success('执行完成')
    else ElMessage.warning(`执行结束：${resp?.status || '未知'}`)
    load()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '执行失败')
  } finally { running.value = { ...running.value, [row.id]: false } }
}

const histVisible = ref(false)
const histLoading = ref(false)
const histName = ref('')
const histTasks = ref<any[]>([])
async function showHistory(row: any) {
  histName.value = row.name
  histVisible.value = true
  histLoading.value = true
  try {
    histTasks.value = await inspectionAPI.listTasks({ schedule_job_id: row.id, limit: 20 }) as any
  } catch { histTasks.value = [] }
  finally { histLoading.value = false }
}

async function remove(row: any) {
  try {
    await http.delete(`/scheduler/${row.id}`)
    ElMessage.success('已删除')
    load()
  } catch (e: any) { ElMessage.error(e?.response?.data?.detail || '删除失败') }
}

onMounted(load)
</script>

<style scoped>
.title { font-weight:700;font-size:16px;margin-bottom:12px }
.mono { font-family:'JetBrains Mono',ui-monospace,monospace }
</style>
