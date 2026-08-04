<template>
  <div class="page-container">
    <div class="toolbar card-margin" style="display: flex; justify-content: space-between">
      <h2 style="font-weight:700;font-size:16px">巡检计划</h2>
      <el-button type="primary" @click="showCreate = true" size="small">
        <el-icon><Plus /></el-icon>新建计划
      </el-button>
    </div>

    <!-- 已配置计划 -->
    <el-card shadow="hover">
      <template #header>
        <span style="font-weight:700;font-size:13px">已配置的巡检计划</span>
      </template>
      <el-table :data="schedules" v-loading="loading" style="width:100%">
        <el-table-column prop="name" label="计划名称" min-width="160">
          <template #default="{ row }">
            <span style="font-weight:500">{{ row.name }}</span>
            <div v-if="row.template_name" style="font-size:10px;color:var(--c-text-muted,#96aabf);margin-top:2px">{{ row.template_name }}</div>
          </template>
        </el-table-column>
        <el-table-column label="执行周期" width="170">
          <template #default="{ row }">
            <code style="font-size:11px;font-family:'JetBrains Mono',monospace;background:var(--c-blue-soft,#eff4ff);color:var(--c-blue,#2563eb);padding:2px 8px;border-radius:4px">
              {{ formatCron(row.cron_expression) }}
            </code>
          </template>
        </el-table-column>
        <el-table-column label="计划类型" width="80">
          <template #default="{ row }">
            <span v-if="row.report_period === 'daily'" style="color:var(--c-ok);font-weight:600">日报计划</span>
            <span v-else-if="row.report_period === 'weekly'" style="color:var(--c-blue);font-weight:600">周报计划</span>
            <span v-else-if="row.report_period === 'monthly'" style="color:var(--c-purple);font-weight:600">月报计划</span>
            <span v-else style="color:var(--c-text-muted)">—</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <span :class="['status-tag', row.enabled ? 'status-on' : 'status-off']">
              <span class="status-dot" :class="row.enabled ? 'dot-on' : 'dot-off'" />
              {{ row.enabled ? '已启用' : '已停用' }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="执行结果" width="100">
          <template #default="{ row }">
            <span
              :class="['status-tag', row.last_run_status === 'success' ? 'run-ok' : row.last_run_status === 'failed' ? 'run-fail' : row.last_run_status === 'running' ? 'run-run' : 'run-none']"
              :title="row.last_run_error || ''"
            >
              <span
                class="status-dot"
                :class="row.last_run_status === 'success' ? 'dot-on' : row.last_run_status === 'failed' ? 'dot-fail' : row.last_run_status === 'running' ? 'dot-run' : 'dot-off'"
              />
              {{ row.last_run_status === 'success' ? '成功' : row.last_run_status === 'failed' ? '失败' : row.last_run_status === 'running' ? '执行中' : '未执行' }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="上次执行" width="150">
          <template #default="{ row }">
            <span style="font-family:'JetBrains Mono',monospace;font-size:12px;color:var(--c-text-sub,#5a6f8a)">
              {{ formatTime(row.last_run_at) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="400" fixed="right">
          <template #default="{ row }">
            <div style="display:flex;gap:4px;flex-wrap:wrap">
              <el-button size="small" @click="editRow(row)" style="background:var(--c-blue-soft);color:var(--c-blue);border:1px solid var(--c-blue-mid)">编辑</el-button>
              <el-button size="small" @click="runNow(row)"
                :disabled="runState(row.id) !== 'idle'"
                :class="['btn-exec', 'btn-exec--' + runState(row.id)]"
              >
                <span v-if="runState(row.id) === 'idle'" class="btn-exec-label">执行</span>
                <span v-else-if="runState(row.id) === 'running'" class="btn-exec-label">
                  <span class="btn-exec-spin"></span>执行中
                </span>
                <span v-else-if="runState(row.id) === 'success'" class="btn-exec-label">
                  <span class="btn-exec-check">&#10003;</span>已触发
                </span>
              </el-button>
              <el-button size="small" @click="showHistory(row)" style="background:var(--c-purple-soft);color:var(--c-purple);border:1px solid var(--c-purple)">历史</el-button>
              <el-button size="small" @click="toggleEnabled(row, !row.enabled)" :style="row.enabled ? 'background:var(--c-ok-soft);color:var(--c-ok);border:1px solid var(--c-ok)' : 'background:var(--c-blue-soft);color:var(--c-blue);border:1px solid var(--c-blue-mid)'">
                {{ row.enabled ? '暂停' : '启用' }}
              </el-button>
              <el-button size="small" @click="confirmDelete(row)" style="background:var(--c-danger-soft);color:var(--c-danger);border:1px solid var(--sev-dis-bd)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!schedules.length && !loading" style="text-align:center;padding:32px;color:var(--c-text-muted,#96aabf);font-size:12px">
        暂无巡检计划，点击右上角"新建计划"创建
      </div>
    </el-card>

    <!-- 本周巡检日历 -->
    <el-card v-if="calendar.length" class="schedule-card" style="margin-top:14px">
      <template #header>
        <span style="font-weight:700;font-size:13px">本周巡检日历</span>
      </template>
      <div style="display:grid;grid-template-columns:repeat(7,1fr);gap:8px">
        <div v-for="(day, i) in calendar" :key="i" :class="['cal-day', { 'cal-today': day.isToday }]">
          <div class="cal-day-name">{{ day.name }}</div>
          <div class="cal-day-num">{{ day.date }}</div>
          <div v-if="day.tasks.length" style="display:flex;flex-direction:column;gap:3px;margin-top:4px">
            <span v-for="(t, j) in day.tasks" :key="j" :class="'cal-badge ' + (t.period === 'daily' ? 'cal-badge-daily' : t.period === 'weekly' ? 'cal-badge-weekly' : t.period === 'monthly' ? 'cal-badge-monthly' : 'cal-badge-'+(j%4))">{{ t.label }}</span>
          </div>
        </div>
      </div>
    </el-card>

    <!-- 巡检执行记录（按周查看，基于真实巡检任务） -->
    <el-card class="schedule-card" style="margin-top:14px">
      <template #header>
        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px">
          <span style="font-weight:700;font-size:13px">巡检执行记录（可按周查看）</span>
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
            <el-button size="small" @click="shiftExecWeek(-1)">
              <el-icon style="margin-right:2px"><ArrowLeft /></el-icon>上一周
            </el-button>
            <el-button size="small" type="primary" plain @click="backToThisExecWeek()">本周</el-button>
            <el-button size="small" @click="shiftExecWeek(1)">
              下一周<el-icon style="margin-left:2px"><ArrowRight /></el-icon>
            </el-button>
            <span style="font-family:'JetBrains Mono',monospace;font-size:11px;color:#5a6f8a;background:var(--c-soft-bg);padding:2px 8px;border-radius:5px">{{ execRangeText }}</span>
          </div>
        </div>
      </template>
      <div class="ex-grid" v-loading="execLoading">
        <div v-for="(col, idx) in execColumns" :key="idx" class="ex-col" :class="{ 'ex-col-today': col.isToday }">
          <div class="ex-col-head" :class="{ 'is-today': col.isToday }">
            <span class="ex-weekday">{{ col.weekday }}</span>
            <span class="ex-date">{{ col.dateLabel }}</span>
            <span v-if="col.isToday" class="ex-today-tag">今天</span>
          </div>
          <div class="ex-col-body">
            <div v-for="task in col.tasks" :key="task.id" class="ex-card" @click="openExecReport(task)">
              <div class="ex-card-top">
                <span class="ex-time">{{ formatHM(task.started_at) }}</span>
                <span class="ex-status" :class="'st-' + task.status"><i class="ex-dot" />{{ statusText(task.status) }}</span>
              </div>
              <div class="ex-card-name" :title="task.template_name">{{ task.template_name }}</div>
              <div class="ex-card-foot">
                <span class="ex-score" :style="{ color: scoreColor(task.overall_score) }">{{ task.overall_score == null ? '—' : task.overall_score }}</span>
                <span class="ex-trigger" :class="task.trigger_type && task.trigger_type.startsWith('scheduled') ? 'tr-sched' : 'tr-manual'">{{ task.trigger_type && task.trigger_type.startsWith('scheduled') ? '定时' : '手动' }}</span>
                <span class="ex-issues" v-if="issueCount(task)">{{ issueCount(task) }} 项问题</span>
              </div>
            </div>
            <div v-if="!col.tasks.length" class="ex-empty">无巡检</div>
          </div>
        </div>
      </div>
    </el-card>

    <!-- 新建/编辑对话框 -->
    <el-dialog v-model="showCreate" :title="editingId ? '编辑巡检计划' : '新建巡检计划'" width="500px">
      <el-form ref="createFormRef" :model="createForm" :rules="createRules" label-width="80px">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="计划名称" prop="name">
              <el-input v-model="createForm.name" placeholder="计划名称" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="模板" prop="template_id">
              <el-select v-model="createForm.template_id" filterable placeholder="巡检模板" style="width:100%">
                <el-option v-for="t in templates" :key="t.id" :label="t.name" :value="t.id" :disabled="!t.enabled">
                  <span>{{ t.name }}</span>
                  <span v-if="!t.enabled" style="color:var(--c-text-muted);font-size:11px;margin-left:8px">（已禁用）</span>
                </el-option>
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>

        <el-divider style="margin:4px 0 12px" />

        <el-form-item label="计划类型">
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
            <span :class="['cron-chip', { 'cron-chip-active': createForm.report_period === 'daily' }]" @click="setReportPeriod('daily')">日报计划</span>
            <span :class="['cron-chip', { 'cron-chip-active': createForm.report_period === 'weekly' }]" @click="setReportPeriod('weekly')">周报计划</span>
            <span :class="['cron-chip', { 'cron-chip-active': createForm.report_period === 'monthly' }]" @click="setReportPeriod('monthly')">月报计划</span>
            
          </div>
        </el-form-item>
        <el-form-item label="执行周期">
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <template v-if="cronMode === 'weekly'">
              <span style="font-size:12px;color:#5a6f8a">每</span>
              <el-select v-model="cronDayOfWeek" size="small" style="width:80px" @change="updateCronFromUI">
                <el-option v-for="(d,i) in weekDays" :key="i" :label="d" :value="i" />
              </el-select>
            </template>
            <template v-if="cronMode === 'monthly'">
              <span style="font-size:12px;color:#5a6f8a">每月</span>
              <el-select v-model="cronDayOfMonth" size="small" style="width:70px" @change="updateCronFromUI">
                <el-option v-for="d in 31" :key="d" :label="d+'号'" :value="d" />
              </el-select>
            </template>
            <span style="font-size:12px;color:#5a6f8a">时间</span>
            <el-time-picker v-model="cronTime" format="HH:mm" size="small" style="width:100px" @change="updateCronFromUI" />
          </div>
        </el-form-item>

        <el-divider style="margin:4px 0 12px" />
        <el-form-item label="通知方式">
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <span :class="['cron-chip', { 'cron-chip-active': notifySet.has('email') }]" @click="toggleNotify('email')">邮件</span>
            <span :class="['cron-chip', { 'cron-chip-active': notifySet.has('wechat') }]" @click="toggleNotify('wechat')">企业微信</span>
            <span :class="['cron-chip', { 'cron-chip-active': notifySet.has('dingtalk') }]" @click="toggleNotify('dingtalk')">钉钉</span>
          </div>
          <div style="color:var(--c-text-muted,#96aabf);font-size:10px;margin-top:4px">可多选；选邮件需填写下方发送目标，未配置凭据的渠道将自动跳过</div>
        </el-form-item>
        <el-form-item v-if="notifySet.has('email')" label="发送目标">
          <el-input v-model="createForm.notify_target" placeholder="admin@example.com, ops@example.com" />
          <div style="color:var(--c-text-muted,#96aabf);font-size:10px;margin-top:4px">多个邮箱用逗号分隔</div>
        </el-form-item>
        <el-divider style="margin:4px 0 12px" />


        <el-alert v-if="previewText" :title="'下次执行 ' + previewText" type="success" :closable="false" show-icon style="margin-top:4px" />
      </el-form>
      <template #footer>
        <el-button @click="showCreate = false; editingId = null">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createSchedule">{{ editingId ? '保存修改' : '创建计划' }}</el-button>
      </template>
    </el-dialog>

    <!-- 执行历史对话框 -->
    <el-dialog v-model="showHistoryDialog" :title="'执行历史 - ' + historyScheduleName" width="700px">
      <el-table :data="historyTasks" v-loading="loadingHistory" style="width:100%">
        <el-table-column label="状态" width="80">
          <template #default="{ row }">
            <span :class="['status-tag', row.status === 'completed' ? 'status-on' : row.status === 'failed' ? 'status-fail' : 'status-running']">
              <span class="status-dot" :class="row.status === 'completed' ? 'dot-on' : row.status === 'failed' ? 'dot-fail' : 'dot-running'" />
              {{ row.status === 'completed' ? '成功' : row.status === 'failed' ? '失败' : '执行中' }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="评分" width="60">
          <template #default="{ row }">{{ row.overall_score ?? '—' }}</template>
        </el-table-column>
        <el-table-column label="结果" width="180">
          <template #default="{ row }">
            <span style="font-size:12px;white-space:nowrap">
              <span style="color:var(--c-ok);font-weight:600">{{ row.healthy_count }}健康</span>
              <span v-if="row.warning_count" style="color:var(--c-warning);font-weight:600;margin-left:6px">{{ row.warning_count }}告警</span>
              <span v-if="row.error_count" style="color:var(--c-danger);font-weight:600;margin-left:6px">{{ row.error_count }}错误</span>
              <span v-if="row.critical_count" style="color:var(--sev-crit-fg);font-weight:600;margin-left:6px">{{ row.critical_count }}严重</span>
            </span>
          </template>
        </el-table-column>
        <el-table-column prop="total_hosts" label="主机" width="60" />
        <el-table-column prop="duration_seconds" label="耗时" width="70">
          <template #default="{ row }">{{ row.duration_seconds?.toFixed(1) + 's' || '—' }}</template>
        </el-table-column>
        <el-table-column label="执行时间" width="140">
          <template #default="{ row }">
            <span style="font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--c-text-sub)">{{ formatTime(row.started_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="60">
          <template #default="{ row }">
            <el-button link size="small" @click="viewReport(row.id)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { previewWithAuth } from '@/utils/download'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, ArrowLeft, ArrowRight } from '@element-plus/icons-vue'
import { scheduleAPI, templateAPI, inspectionAPI } from '@/api'
import http from '@/api/http'

const loading = ref(false)
const schedules = ref<any[]>([])
const templates = ref<any[]>([])
const showCreate = ref(false)
const showHistoryDialog = ref(false)
const historyScheduleName = ref('')
const historyTasks = ref<any[]>([])
const loadingHistory = ref(false)
const creating = ref(false)
const editingId = ref<number | null>(null)
const createFormRef = ref()

// 执行按钮状态：idle → running → success → idle
const runningStates = ref<Record<number, 'idle' | 'running' | 'success'>>({})
const pollingTimers = ref<Record<number, ReturnType<typeof setInterval>>>({})
const EXEC_TIMEOUT_MS = 120_000  // 巡检执行最长等待 2 分钟

function runState(id: number): 'idle' | 'running' | 'success' {
  return runningStates.value[id] || 'idle'
}

const weekDays = ['周一','周二','周三','周四','周五','周六','周日']
const cronMode = ref('daily')
const cronDayOfWeek = ref(0)
const cronDayOfMonth = ref(1)
const cronTime = ref(new Date(2024,0,1,8,0))

function setCronMode(mode: string) {
  cronMode.value = mode
  updateCronFromUI()
}

function updateCronFromUI() {
  const t = cronTime.value
  const h = t ? t.getHours() : 8
  const m = t ? t.getMinutes() : 0
  if (cronMode.value === 'daily') createForm.value.cron_expression = m + ' ' + h + ' * * *'
  else if (cronMode.value === 'weekly') { const zdow = cronDayOfWeek.value === 6 ? 0 : cronDayOfWeek.value + 1; createForm.value.cron_expression = m + ' ' + h + ' * * ' + zdow }
  else if (cronMode.value === 'monthly') createForm.value.cron_expression = m + ' ' + h + ' ' + cronDayOfMonth.value + ' * *'
}

function setReportPeriod(period: string) {
  createForm.value.report_period = period
  cronMode.value = period
  updateCronFromUI()
}

function toggleNotify(ch: string) {
  const cur = (createForm.value.notify_method || '').split(',').map((s: string) => s.trim()).filter((s: string) => s)
  const idx = cur.indexOf(ch)
  if (idx >= 0) cur.splice(idx, 1)
  else cur.push(ch)
  createForm.value.notify_method = cur.join(',')
}

function parseCronToUI(cron: string) {
  const parts = cron.split(' ')
  if (parts.length < 5) { cronMode.value = 'custom'; return }
  const [m, h, dom, mon, dow] = parts
  cronTime.value = new Date(2024,0,1, parseInt(h)||8, parseInt(m)||0)
  if (dom !== '*' && dom !== '?' && mon === '*') {
    cronMode.value = 'monthly'; cronDayOfMonth.value = parseInt(dom)||1
  } else if (dow !== '*' && dow !== '?' && dom === '*') {
    cronMode.value = 'weekly'; const zd = parseInt(dow)||0; cronDayOfWeek.value = zd === 0 ? 6 : zd - 1
  } else if (dom === '*' && dow === '*') {
    cronMode.value = 'daily'
  } else {
    cronMode.value = 'custom'
  }
}


const createForm = ref({
  name: '',
  template_id: undefined as number | undefined,
  cron_expression: '0 8 * * *',
  notify_method: '',
  notify_target: '',
  report_period: 'daily',
})

const notifySet = computed(() => new Set((createForm.value.notify_method || '').split(',').map((s: string) => s.trim()).filter((s: string) => s)))

const createRules = {
  name: [{ required: true, message: '请输入计划名称', trigger: 'blur' }],
  template_id: [{ required: true, message: '请选择模板', trigger: 'change' }],
  cron_expression: [{ required: true, message: '请输入 Cron 表达式', trigger: 'blur' }],
}

function formatTime(t?: string) {
  if (!t) return '—'
  return new Date(t).toLocaleString('zh-CN', { month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit' })
}

function formatCron(cron?: string) {
  if (!cron) return '—'
  const parts = cron.split(' ')
  if (parts.length < 5) return cron
  const [m, h, dom, mon, dow] = parts
  const time = h.padStart(2,'0') + ':' + m.padStart(2,'0')
  const weekNames = ['周日','周一','周二','周三','周四','周五','周六']

  if (dom === '*' && dow === '*') return '每天 ' + time
  if (dow !== '*') {
    const n = parseInt(dow)
    if (!isNaN(n)) return '每' + weekNames[n] + ' ' + time
    if (dow === '1-5') return '工作日 ' + time
    return '每周' + dow + ' ' + time
  }
  if (dom !== '*') {
    const d = parseInt(dom)
    if (!isNaN(d)) return '每月' + d + '号 ' + time
    return '每月' + dom + ' ' + time
  }
  return cron
}

async function loadData() {
  loading.value = true
  try {
    schedules.value = await scheduleAPI.list()
    templates.value = await templateAPI.list()
  } finally { loading.value = false }
}

async function toggleEnabled(row: any, enabled: boolean) {
  try {
    await scheduleAPI.update(row.id, { enabled })
    ElMessage.success(enabled ? '已启用' : '已停用')
  } catch { await loadData() }
}

async function showHistory(row: any) {
  historyScheduleName.value = row.name
  showHistoryDialog.value = true
  loadingHistory.value = true
  try {
    historyTasks.value = await inspectionAPI.listTasks({ schedule_job_id: row.id, limit: 20 })
  } catch { historyTasks.value = [] }
  finally { loadingHistory.value = false }
}

function viewReport(id: number) {
  previewWithAuth('/reports/export/' + id + '?fmt=html', localStorage.getItem('patrol_token') || '')
}

async function runNow(row: any) {
  const sid = row.id
  if (runState(sid) !== 'idle') return
  const tmpl = row.template_id
  if (!tmpl) { ElMessage.warning("未关联模板"); return }

  // 进入运行中
  runningStates.value = { ...runningStates.value, [sid]: 'running' }

  try {
    const resp: any = await http.post(
      '/inspections/run/' + tmpl + '?schedule_job_id=' + sid,
      null,
      { timeout: EXEC_TIMEOUT_MS },
    )
    // API 返回成功，校验任务真实状态
    const status = resp?.status
    if (status === 'completed') {
      runningStates.value = { ...runningStates.value, [sid]: 'success' }
      setTimeout(() => {
        runningStates.value = { ...runningStates.value, [sid]: 'idle' }
      }, 1500)
      return
    }
    // 任务已创建但执行结果非 normal（failed / cancelled / 其他）
    const errMsg = resp?.error_message || `巡检未正常完成（状态：${status || '未知'}）`
    ElMessage.error(errMsg)
    runningStates.value = { ...runningStates.value, [sid]: 'idle' }
  } catch (err: any) {
    const isTimeout = err?.code === 'ECONNABORTED' || String(err?.message || '').includes('timeout')
    if (isTimeout) {
      // HTTP 超时，后端可能仍在执行，通过 schedule_job_id 轮询
      ElMessage.info('巡检耗时较长，正在后台轮询状态…')
      pollByScheduleJob(sid, row.id)
      return
    }
    // 其他错误（网络、500 等）直接恢复 idle（错误提示已在拦截器弹出）
    runningStates.value = { ...runningStates.value, [sid]: 'idle' }
  }
}

/** HTTP 超时后，通过计划 ID 找到最新的巡检任务并轮询其完成状态 */
async function pollByScheduleJob(btnId: number, scheduleJobId: number) {
  let attempts = 0
  const maxAttempts = 40   // 40 × 3s = 120s
  let foundTaskId: number | null = null

  const timer = setInterval(async () => {
    attempts++
    try {
      // 还没找到任务 ID：按计划 ID 查最近一条
      if (!foundTaskId) {
        const tasks = await inspectionAPI.listTasks({ schedule_job_id: scheduleJobId, limit: 1 })
        if (tasks?.length > 0) foundTaskId = tasks[0].id
      }
      // 已找到，轮询状态
      if (foundTaskId) {
        const task: any = await inspectionAPI.getTaskDetail(foundTaskId)
        if (task?.status === 'completed') {
          clearInterval(timer)
          delete pollingTimers.value[btnId]
          runningStates.value = { ...runningStates.value, [btnId]: 'success' }
          setTimeout(() => {
            runningStates.value = { ...runningStates.value, [btnId]: 'idle' }
          }, 1500)
          return
        }
        if (task?.status === 'failed' || task?.status === 'cancelled') {
          clearInterval(timer)
          delete pollingTimers.value[btnId]
          runningStates.value = { ...runningStates.value, [btnId]: 'idle' }
          const errText = task.status === 'failed' ? '执行失败' : '已取消'
          ElMessage.error(`巡检${errText}${task.error_message ? '：' + task.error_message : ''}`)
          return
        }
        // still running, keep polling
      }
      if (attempts >= maxAttempts) {
        clearInterval(timer)
        delete pollingTimers.value[btnId]
        runningStates.value = { ...runningStates.value, [btnId]: 'idle' }
        ElMessage.warning('巡检状态获取超时，请查看历史记录确认结果')
      }
    } catch {
      if (attempts >= maxAttempts) {
        clearInterval(timer)
        delete pollingTimers.value[btnId]
        runningStates.value = { ...runningStates.value, [btnId]: 'idle' }
        ElMessage.warning('巡检状态获取超时，请查看历史记录确认结果')
      }
      // 瞬时网络错误不中断轮询
    }
  }, 3000)

  pollingTimers.value = { ...pollingTimers.value, [btnId]: timer }
}

function editRow(row: any) {
  editingId.value = row.id
  createForm.value = {
    name: row.name,
    template_id: row.template_id,
    cron_expression: row.cron_expression || '0 8 * * *',
    notify_method: row.notify_method || '',
    notify_target: row.notify_target || '',
    report_period: row.report_period || '',
  }
  parseCronToUI(row.cron_expression || '0 8 * * *')
  showCreate.value = true
}

async function createSchedule() {
  const valid = await createFormRef.value?.validate().catch(() => false)
  if (!valid) return
  creating.value = true
  try {
    if (editingId.value) {
      await scheduleAPI.update(editingId.value, {
        name: createForm.value.name,
        template_id: createForm.value.template_id,
        cron_expression: createForm.value.cron_expression,
      notify_method: createForm.value.notify_method,
      notify_target: createForm.value.notify_target,
      report_period: createForm.value.report_period,
      })
      ElMessage.success('已保存')
    } else {
      await scheduleAPI.create({
        name: createForm.value.name,
        template_id: createForm.value.template_id,
        schedule_type: 'cron',
        cron_expression: createForm.value.cron_expression,
        notify_method: createForm.value.notify_method,
        notify_target: createForm.value.notify_target,
        report_period: createForm.value.report_period,
        enabled: true,
      })
      ElMessage.success('创建成功')
    }
    showCreate.value = false
    editingId.value = null
    createForm.value = { name: '', template_id: undefined, cron_expression: '0 8 * * *', notify_method: '', notify_target: '', report_period: 'daily' }
    await loadData()
  } finally { creating.value = false }
}

async function confirmDelete(row: any) {
  try {
    await ElMessageBox.confirm(
      `确定要删除巡检计划「${row.name}」吗？此操作不可恢复，已执行的历史记录将保留。`,
      '删除确认',
      { confirmButtonText: '确定删除', cancelButtonText: '取消', type: 'warning' }
    )
    await deleteRow(row)
  } catch {
    // 用户取消操作
  }
}

async function deleteRow(row: any) {
  try {
    await scheduleAPI.delete(row.id)
    ElMessage.success('已删除')
    await loadData()
  } catch {}
}

const previewText = computed(() => {
  if (!createForm.value.cron_expression) return ''
  try {
    const parts = createForm.value.cron_expression.split(' ')
    if (parts.length < 5) return ''
    const h = parts[1], m = parts[0], dow = parts[4]
    const now = new Date()
    let next = new Date(now)
    next.setMinutes(0,0,0)
    next.setHours(parseInt(h)||0)
    next.setMinutes(parseInt(m)||0)
    if (next <= now) next.setDate(next.getDate() + 1)
    if (dow !== '*') {
      const target = parseInt(dow) % 7 || 7
      while (next.getDay() !== target % 7) next.setDate(next.getDate() + 1)
    }
    return next.toLocaleString('zh-CN', { month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit' })
  } catch { return '' }
})

const calendar = computed(() => {
  const days = []
  const now = new Date()
  const startOfWeek = new Date(now)
  startOfWeek.setDate(now.getDate() - ((now.getDay() + 6) % 7)) // Monday
  const weekDayNames = ['周一','周二','周三','周四','周五','周六','周日']

  for (let i = 0; i < 7; i++) {
    const d = new Date(startOfWeek)
    d.setDate(startOfWeek.getDate() + i)
    const dayTasks: any[] = []
    for (const s of schedules.value) {
      if (s.enabled && s.cron_expression) {
        const parts = s.cron_expression.split(' ')
        const dow = parts.length > 4 ? parts[4] : ''
        const hour = parts[1] || ''
        const min = parts[0] || ''
        // i: 0=Mon 1=Tue...6=Sun → Zabbix cron: 0=Sun 1=Mon...6=Sat
        const cronDow = i === 6 ? 0 : i + 1
        const match = dow === '*' || dow.split(',').some((d: string) => {
          if (d.includes('-')) {
            const [lo, hi] = d.split('-').map(Number)
            return cronDow >= lo && cronDow <= hi
          }
          return parseInt(d) === cronDow
        })
        if (match) {
          const time = hour !== '*' && min !== '*' ? (hour.padStart(2,'0') + ':' + min.padStart(2,'0')) : ''
          dayTasks.push({ label: time ? s.name + ' ' + time : s.name, period: s.report_period || 'daily' })
        }
      }
    }
    days.push({
      name: weekDayNames[i],
      date: d.getDate(),
      isToday: d.toDateString() === now.toDateString(),
      tasks: (() => { const order: any = {daily:0,weekly:1,monthly:2}; const sorted = [...dayTasks].sort((a,b) => (order[a.period]||9) - (order[b.period]||9)); const s = new Set(); return sorted.filter((t: any) => s.has(t.label) ? false : s.add(t.label) && true) })().slice(0, 3)
    })
  }
  return days
})


// —— 巡检执行记录（按周查看，基于真实巡检任务）——
const execLoading = ref(false)
const execWeekOffset = ref(0)
const execColumns = ref<any[]>([])
const EX_WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

function ymd(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
function buildExecWeek(offset: number): Date[] {
  const now = new Date()
  const day = now.getDay() // 0=Sun..6=Sat
  const monday = new Date(now)
  monday.setDate(now.getDate() - ((day + 6) % 7) + offset * 7)
  monday.setHours(0, 0, 0, 0)
  const days: Date[] = []
  for (let i = 0; i < 7; i++) {
    const d = new Date(monday)
    d.setDate(monday.getDate() + i)
    days.push(d)
  }
  return days
}
function formatHM(t?: string) {
  if (!t) return '—'
  const d = new Date(t)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}
function scoreColor(v: any) {
  const n = Number(v)
  if (v == null || isNaN(n)) return 'var(--c-text-muted)'
  if (n >= 90) return 'var(--c-ok)'
  if (n >= 70) return 'var(--c-warning)'
  if (n >= 60) return 'var(--c-danger)'
  return 'var(--c-danger)'
}
function statusText(s: string) {
  return { running: '执行中', completed: '已完成', failed: '失败', pending: '等待中', cancelled: '已取消' }[s] || s
}
function issueCount(t: any) {
  return (t.warning_count || 0) + (t.error_count || 0) + (t.critical_count || 0)
}
async function loadExecWeek() {
  execLoading.value = true
  try {
    const days = buildExecWeek(execWeekOffset.value)
    const start = ymd(days[0])
    const end = ymd(days[6])
    const todayKey = ymd(new Date())
    const tasks: any[] = await inspectionAPI.listTasksByRange(start, end)
    const grouped: Record<string, any[]> = {}
    for (const t of tasks) {
      const key = t.started_at ? ymd(new Date(t.started_at)) : ymd(new Date(t.created_at || Date.now()))
      ;(grouped[key] ||= []).push(t)
    }
    execColumns.value = days.map((d, i) => ({
      weekday: EX_WEEKDAYS[i],
      dateLabel: `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`,
      isToday: ymd(d) === todayKey,
      tasks: grouped[ymd(d)] || [],
    }))
  } catch {
    // 错误已在拦截器处理
  } finally {
    execLoading.value = false
  }
}
function shiftExecWeek(delta: number) {
  execWeekOffset.value += delta
  loadExecWeek()
}
function backToThisExecWeek() {
  execWeekOffset.value = 0
  loadExecWeek()
}
function openExecReport(task: any) {
  previewWithAuth(`/reports/export/${task.id}?fmt=html`, localStorage.getItem('patrol_token') || '')
}
const execRangeText = computed(() => {
  if (!execColumns.value.length) return ''
  return `${execColumns.value[0].dateLabel} ~ ${execColumns.value[6].dateLabel}`
})

onMounted(() => {
  loadData()
  loadExecWeek()
})

onUnmounted(() => {
  Object.values(pollingTimers.value).forEach(clearInterval)
})
</script>

<style scoped>
.status-tag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border-radius: 5px;
  font-size: 11px;
  font-weight: 600;
  font-family: 'JetBrains Mono', monospace;
}
.status-on {
  background: var(--c-ok-soft);
  color: var(--c-ok);
  border: 1px solid var(--c-ok);
}
.status-off {
  background: var(--c-text-muted);
  color: #fff;
  border: 1px solid var(--c-text-muted);
}
.status-dot {
  width: 6px; height: 6px;
  border-radius: 50%;
}
.dot-on {
  background: var(--c-ok);
  animation: pulse-dot 2s infinite;
}
.dot-off {
  background: var(--c-text-muted);
}
.run-ok {
  background: var(--c-ok-soft); color: var(--c-ok); border: 1px solid var(--c-ok);
}
.run-fail {
  background: var(--sev-dis-bg); color: var(--c-danger); border: 1px solid var(--sev-dis-bd);
}
.run-none {
  background: var(--c-soft-bg); color: var(--c-text-sub); border: 1px solid var(--c-border);
}
.run-run {
  background: var(--sev-info-bg); color: var(--c-blue); border: 1px solid var(--sev-info-bd);
}
.dot-fail {
  background: var(--c-danger);
}
.dot-run {
  background: var(--c-blue);
}

.cal-day {
  background: var(--c-soft-bg);
  border: 1px solid var(--c-border);
  border-radius: 6px;
  padding: 10px 8px;
  text-align: center;
}
.cal-today {
  background: var(--c-blue-soft);
  border-color: var(--c-blue);
}
.cal-day-name {
  font-size: 10px;
  font-weight: 600;
  color: var(--c-text-muted);
  margin-bottom: 6px;
}
.cal-today .cal-day-name { color: var(--c-blue); }
.cal-day-num {
  font-size: 14px;
  font-weight: 700;
  font-family: 'JetBrains Mono', monospace;
  color: var(--c-heading);
  margin-bottom: 6px;
}
.cal-today .cal-day-num { color: var(--c-blue); }
.cal-badge {
  border-radius: 3px;
  font-size: 9px;
  padding: 1px 4px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.cal-badge-0 { background: var(--c-ok-soft); color: var(--c-ok); }
.cal-badge-1 { background: var(--c-blue-soft); color: var(--c-blue); }
.cal-badge-2 { background: var(--c-purple-soft); color: var(--c-purple); }
.cal-badge-3 { background: var(--c-warn-soft); color: var(--c-warning); }
.cal-badge-daily { background: var(--c-ok-soft); color: var(--c-ok); }
.cal-badge-weekly { background: var(--c-blue-soft); color: var(--c-blue); }
.cal-badge-monthly { background: var(--c-purple-soft); color: var(--c-purple); }
.cron-chip {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 12px;
  font-size: 11px;
  cursor: pointer;
  border: 1px solid var(--c-border);
  background: var(--c-card);
  color: var(--c-text-sub);
  transition: all 0.15s;
  font-weight: 500;
}
.cron-chip:hover { background: var(--c-blue-soft); border-color: var(--c-blue); color: var(--c-blue); }
.cron-chip-active { background: var(--c-blue-soft); border-color: var(--c-blue); color: var(--c-blue); font-weight: 600; }
.tab-toggle { display:inline-block;padding:4px 12px;border-radius:6px;font-size:12px;cursor:pointer;border:1px solid var(--c-border);color:var(--c-text-sub);font-weight:500;transition:all .15s } .tab-toggle:hover { background:var(--c-blue-soft);color:var(--c-blue) } .tab-toggle.active { background:var(--c-blue);color:#fff;border-color:var(--c-blue) }
.schedule-card {
  border: 1px solid var(--c-border) !important;
  border-radius: 10px !important;
}
.ex-grid {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 10px;
  align-items: stretch;
  min-height: 40vh;
}
.ex-col {
  background: var(--c-card);
  border: 1px solid var(--c-border);
  border-radius: 12px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  transition: box-shadow 0.2s;
}
.ex-col:hover { box-shadow: 0 6px 20px rgba(37, 99, 235, 0.08); }
.ex-col-today { border-color: var(--c-blue); box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.12); }
.ex-col-head {
  padding: 10px 12px;
  border-bottom: 1px solid var(--c-border);
  display: flex;
  align-items: center;
  gap: 6px;
  background: var(--c-soft-bg);
}
.ex-col-head.is-today { background: var(--c-blue-soft); }
.ex-weekday { font-size: 13px; font-weight: 600; color: var(--c-text); }
.ex-date { font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--c-text-sub); }
.ex-today-tag {
  margin-left: auto;
  font-size: 10px;
  color: var(--c-blue);
  background: var(--c-card);
  border: 1px solid var(--c-blue);
  border-radius: 4px;
  padding: 1px 6px;
}
.ex-col-body {
  flex: 1;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
}
.ex-card {
  border: 1px solid var(--c-border);
  border-radius: 8px;
  padding: 8px 10px;
  background: var(--c-card);
  cursor: pointer;
  transition: all 0.15s;
}
.ex-card:hover {
  border-color: var(--c-blue);
  background: var(--c-card);
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.1);
}
.ex-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 4px;
}
.ex-time { font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--c-text-sub); }
.ex-status { display: inline-flex; align-items: center; gap: 4px; font-size: 11px; }
.ex-dot { width: 6px; height: 6px; border-radius: 50%; display: inline-block; }
.st-running .ex-dot { background: var(--c-blue); animation: ex-pulse-dot 1.5s infinite; }
.st-running { color: var(--c-blue); }
.st-completed .ex-dot { background: var(--c-ok); }
.st-completed { color: var(--c-ok); }
.st-failed .ex-dot { background: var(--c-danger); }
.st-failed { color: var(--c-danger); }
.st-pending .ex-dot { background: var(--c-text-muted); }
.st-pending { color: var(--c-text-muted); }
.st-cancelled .ex-dot { background: var(--c-text-muted); }
.st-cancelled { color: var(--c-text-muted); }
.ex-card-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--c-text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  margin-bottom: 6px;
}
.ex-card-foot { display: flex; align-items: center; gap: 8px; font-size: 11px; }
.ex-score { font-family: 'JetBrains Mono', monospace; font-weight: 700; font-size: 13px; }
.ex-trigger { padding: 1px 7px; border-radius: 4px; font-size: 10px; }
.tr-manual { color: var(--c-blue); background: var(--c-blue-soft); }
.tr-sched { color: var(--c-purple); background: var(--c-purple-soft); }
.ex-issues { color: var(--c-warning); font-weight: 600; margin-left: auto; }
.ex-empty { text-align: center; color: var(--c-text-muted); font-size: 12px; padding: 24px 0; }
@keyframes ex-pulse-dot {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

/* ---- 执行按钮三态 ---- */
.btn-exec {
  transition: all 0.25s ease;
}
/* 默认态：保持原样式 */
.btn-exec--idle {
  background: var(--c-ok-soft) !important;
  color: var(--c-ok) !important;
  border: 1px solid var(--c-ok) !important;
}
/* 运行中：灰色底 + 转圈 */
.btn-exec--running {
  background: var(--c-blue-soft) !important;
  color: var(--c-blue) !important;
  border: 1px solid var(--c-blue) !important;
  cursor: not-allowed !important;
}
/* 成功态：绿色高亮闪现 */
.btn-exec--success {
  background: var(--c-ok) !important;
  color: #fff !important;
  border: 1px solid var(--c-ok) !important;
}
.btn-exec-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
/* 转圈动画 */
.btn-exec-spin {
  display: inline-block;
  width: 12px;
  height: 12px;
  border: 2px solid transparent;
  border-top-color: var(--c-blue);
  border-right-color: var(--c-blue);
  border-radius: 50%;
  animation: btn-spin 0.6s linear infinite;
}
@keyframes btn-spin {
  to { transform: rotate(360deg); }
}
/* 成功勾 */
.btn-exec-check {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: #fff;
  color: var(--c-ok);
  font-size: 10px;
  font-weight: 700;
  line-height: 1;
}
@media (max-width: 1100px) {
  .ex-grid { grid-template-columns: repeat(3, 1fr); }
}
@media (max-width: 640px) {
  .ex-grid { grid-template-columns: repeat(2, 1fr); }
}
</style>
