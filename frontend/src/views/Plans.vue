<!-- 汇总分析计划（v1.5.0）：模板组 × 汇总周期/发送时刻 × 收件人；保存后自动编排巡检执行 -->
<template>
  <div class="page-container">
    <div class="head-row">
      <h2 class="page-title">巡检计划</h2>
      <div style="display:flex;gap:8px">
        <el-badge v-if="orphanJobs.length" :value="orphanJobs.length" type="warning">
          <el-button size="small" plain @click="openTasks(null)">独立任务</el-button>
        </el-badge>
        <el-button type="primary" size="small" @click="openCreate">
          <el-icon><Plus /></el-icon> 新建计划
        </el-button>
      </div>
    </div>
    <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
      title="一个计划 = 一组巡检模板 + 汇总周期 + 发送时刻 + 收件人。保存后系统自动为每个模板编排巡检执行（发送前约 N 分钟、逐个错峰），到点汇总当天数据生成一份精简计划报告并做一次 AI 整体分析。" />

    <el-table :data="plans" v-loading="loading" stripe style="width:100%">
      <el-table-column label="计划名称" min-width="150">
        <template #default="{ row }">
          <span style="font-weight:600">{{ row.name }}</span>
          <el-tag v-if="!row.enabled" size="small" type="info" style="margin-left:6px">停用</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="关联模板" min-width="220">
        <template #default="{ row }">
          <el-tag v-for="n in row.template_names.slice(0, 3)" :key="n" size="small" style="margin-right:4px">{{ n }}</el-tag>
          <el-tooltip v-if="row.template_names.length > 3" :content="row.template_names.slice(3).join('、')" placement="top">
            <el-tag size="small" type="info">+{{ row.template_names.length - 3 }}</el-tag>
          </el-tooltip>
          <el-tooltip v-if="row.shared_templates?.length" placement="top">
            <template #content>
              <div v-for="s in row.shared_templates" :key="s.template_id">
                {{ s.template_name }} 也被「{{ s.other_plans.join('」「') }}」引用
              </div>
            </template>
            <el-icon color="var(--c-warning)" style="margin-left:4px"><WarningFilled /></el-icon>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column label="周期" width="110" align="center">
        <template #default="{ row }">{{ periodText(row) }}</template>
      </el-table-column>
      <el-table-column label="发送" width="90" align="center">
        <template #default="{ row }"><span class="mono">{{ row.send_time }}</span></template>
      </el-table-column>
      <el-table-column label="自动巡检时刻" width="150">
        <template #default="{ row }"><span class="mono" style="font-size:11px">{{ execTimes(row) }}</span></template>
      </el-table-column>
      <el-table-column label="通知" min-width="160">
        <template #default="{ row }">
          <span v-if="!row.notify_method" style="color:var(--c-text-muted)">未配置</span>
          <template v-else>
            <el-tag v-for="m in row.notify_method.split(',')" :key="m" size="small" style="margin-right:4px">{{ chName(m) }}</el-tag>
            <div class="notify-target" :title="row.notify_target">{{ row.notify_target }}</div>
          </template>
        </template>
      </el-table-column>
      <el-table-column label="启用" width="70" align="center">
        <template #default="{ row }">
          <el-switch :model-value="row.enabled" size="small" @change="(v: boolean) => toggle(row, v)" />
        </template>
      </el-table-column>
      <el-table-column label="操作" width="250" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
          <el-button link size="small" @click="openTasks(row)">执行任务<template v-if="tasksOf(row.id).length">（{{ tasksOf(row.id).length }}）</template></el-button>
          <el-button link type="primary" size="small" :loading="runningId === row.id" @click="runNow(row)">立即发送</el-button>
          <el-button link size="small" @click="viewReports(row)">报告</el-button>
          <el-button link type="danger" size="small" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-empty v-if="!loading && !plans.length" description="还没有计划，点击右上角「新建计划」开始" />

    <!-- 编辑抽屉 -->
    <el-drawer v-model="drawer" :title="form.id ? '编辑计划' : '新建计划'" size="520px" direction="rtl">
      <el-form label-width="96px" label-position="left">
        <el-form-item label="计划名称" required>
          <el-input v-model="form.name" maxlength="200" placeholder="如：核心交易系统日报" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="1" maxlength="500" />
        </el-form-item>
        <el-form-item label="关联模板" required>
          <el-select v-model="form.template_ids" multiple filterable style="width:100%" placeholder="选择本计划要汇总的巡检模板">
            <el-option v-for="t in templates" :key="t.id" :label="t.name" :value="t.id" :disabled="!t.enabled">
              <span>{{ t.name }}</span>
              <span v-if="!t.enabled" style="float:right;color:var(--c-text-muted);font-size:11px">已禁用</span>
              <span v-else-if="sharedMap[t.id]" style="float:right;color:var(--c-warning);font-size:11px">也在「{{ sharedMap[t.id] }}」</span>
            </el-option>
          </el-select>
        </el-form-item>
        <el-form-item label="汇总周期">
          <el-radio-group v-model="form.period_type">
            <el-radio value="daily">每日</el-radio>
            <el-radio value="weekly">每周</el-radio>
            <el-radio value="monthly">每月</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="form.period_type === 'weekly'" label="发送日">
          <el-select v-model="form.day_of_week" multiple style="width:100%" placeholder="可多选，如周三、周五">
            <el-option v-for="(n, i) in ['周一','周二','周三','周四','周五','周六','周日']" :key="i" :value="i" :label="n" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="form.period_type === 'monthly'" label="发送日">
          <el-select v-model="form.day_of_month" multiple style="width:100%" placeholder="可多选，如 1、15 号">
            <el-option v-for="d in 28" :key="d" :value="d" :label="`${d} 号`" />
          </el-select>
        </el-form-item>
        <el-form-item label="发送时刻" required>
          <el-time-picker v-model="form.send_time" format="HH:mm" value-format="HH:mm" :clearable="false" style="width:140px" />
        </el-form-item>
        <el-form-item label="执行提前量">
          <el-input-number v-model="form.exec_lead_minutes" :min="5" :max="720" :step="15" /> <span class="tip">分钟（巡检自动安排在发送前）</span>
        </el-form-item>
        <el-form-item label="通知渠道">
          <el-checkbox-group v-model="notifyChannels">
            <el-checkbox value="email">邮件</el-checkbox>
            <el-checkbox value="wechat">企业微信</el-checkbox>
            <el-checkbox value="dingtalk">钉钉</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item v-if="notifyChannels.includes('email')" label="收件邮箱">
          <el-input v-model="emailTargets" placeholder="逗号分隔多个，如 ops@a.com, db@a.com" />
        </el-form-item>
        <el-form-item label="启用计划">
          <el-switch v-model="form.enabled" />
        </el-form-item>

        <div class="preview">
          <div class="pv-title">⚙ 保存后自动编排</div>
          <div v-if="form.template_ids.length" class="pv-body">
            {{ periodPreview }}将巡检 {{ form.template_ids.length }} 个模板：
            <span class="mono">{{ execTimes({ send_time: form.send_time, exec_lead_minutes: form.exec_lead_minutes, period_type: form.period_type, day_of_week: form.day_of_week, day_of_month: form.day_of_month, template_ids: form.template_ids }) }}</span>
            起依次执行（间隔 2 分钟错峰），{{ form.send_time }} 汇总生成计划报告并发送。
          </div>
          <div v-else class="pv-body" style="color:var(--c-text-muted)">尚未选择模板</div>
        </div>
      </el-form>
      <template #footer>
        <el-button @click="drawer = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-drawer>

    <!-- 执行任务抽屉（v1.5.1：自「执行任务明细」页合并而来） -->
    <el-drawer v-model="tasksVisible" :title="tasksTitle" size="720px" direction="rtl">
      <div class="tasks-tip">
        <span v-if="tasksPlan">执行任务由计划自动编排（{{ periodText(tasksPlan) }} {{ tasksPlan.send_time }} 发送，提前 {{ tasksPlan.exec_lead_minutes }} 分钟起逐个错峰巡检）；临时停用后，下次保存计划会按计划配置恢复。</span>
        <span v-else>未归属任何计划的手工/存量执行任务。建议尽快迁移到「巡检计划」管理：新建计划关联对应模板后，删除这里的旧任务。</span>
      </div>
      <el-table :data="drawerJobs" size="small" stripe style="width:100%">
        <el-table-column label="任务" min-width="150">
          <template #default="{ row }">
            <span style="font-weight:500">{{ row.name }}</span>
            <div v-if="!row.plan_id" class="mono" style="font-size:10px;color:var(--c-text-muted)">模板：{{ row.template_name || '#' + row.template_id }}</div>
          </template>
        </el-table-column>
        <el-table-column label="调度" width="140">
          <template #default="{ row }">
            <span style="font-size:12px">{{ cronText(row) }}</span>
            <div class="mono" style="font-size:10px;color:var(--c-text-muted)">{{ row.cron_expression || row.schedule_type }}</div>
          </template>
        </el-table-column>
        <el-table-column label="上次" width="110">
          <template #default="{ row }">
            <span class="mono" style="font-size:11px">{{ fmtShort(row.last_run_at) }}</span>
            <el-tooltip v-if="row.last_run_status === 'failed' && row.last_run_error" :content="row.last_run_error" placement="top">
              <div><el-tag size="small" type="danger">失败</el-tag></div>
            </el-tooltip>
            <el-tag v-else-if="row.last_run_status === 'success'" size="small" type="success">成</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="下次" width="80">
          <template #default="{ row }"><span class="mono" style="font-size:11px">{{ row.enabled ? fmtShort(row.next_run_at) : '—' }}</span></template>
        </el-table-column>
        <el-table-column label="启用" width="55" align="center">
          <template #default="{ row }">
            <el-switch :model-value="row.enabled" size="small" @change="(v: boolean) => toggleJob(row, v)" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="155" fixed="right">
          <template #default="{ row }">
            <el-button size="small" link type="primary" :loading="jobRunning[row.id]" @click="runJob(row)">执行</el-button>
            <el-button size="small" link @click="showHistory(row)">历史</el-button>
            <el-popconfirm title="删除该执行任务？" @confirm="removeJob(row)">
              <template #reference><el-button size="small" link type="danger">删除</el-button></template>
            </el-popconfirm>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!drawerJobs.length" :image-size="50"
        :description="tasksPlan ? '计列还未编排执行任务（保存计划后自动生成）' : '没有独立任务'" />
    </el-drawer>

    <!-- 执行历史弹窗（抽屉内二级） -->
    <el-dialog v-model="histVisible" :title="'执行历史 · ' + histName" width="640px" append-to-body>
      <el-table :data="histTasks" v-loading="histLoading" size="small" style="width:100%">
        <el-table-column label="时间" width="110">
          <template #default="{ row }"><span class="mono">{{ fmtShort(row.started_at || row.finished_at) }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'completed' ? 'success' : row.status === 'failed' ? 'danger' : 'warning'">
              {{ ({ completed: '完成', failed: '失败', running: '执行中' } as Record<string,string>)[row.status] || row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="overall_score" label="得分" width="60" />
        <el-table-column label="问题(告/错/严)" width="120">
          <template #default="{ row }">{{ row.warning_count }} / {{ row.error_count }} / {{ row.critical_count }}</template>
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
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, WarningFilled } from '@element-plus/icons-vue'
import http from '@/api/http'
import { inspectionAPI } from '@/api'
import { useTimeFormat } from '@/composables/useTimeFormat'

const router = useRouter()
const { formatShort: fmtShort } = useTimeFormat()
const loading = ref(false)
const saving = ref(false)
const runningId = ref<number | null>(null)
const plans = ref<any[]>([])
const templates = ref<any[]>([])
const drawer = ref(false)

const emptyForm = () => ({
  id: 0, name: '', description: '', template_ids: [] as number[],
  period_type: 'daily', send_time: '18:30', day_of_week: [0] as number[], day_of_month: [1] as number[],
  exec_lead_minutes: 60, notify_method: 'email', notify_target: '', enabled: true,
})
const form = ref(emptyForm())
const notifyChannels = ref<string[]>(['email'])
const emailTargets = ref('')

const chName = (m: string) => ({ email: '邮件', wechat: '企微', dingtalk: '钉钉' } as any)[m] || m
const DOW = ['一', '二', '三', '四', '五', '六', '日']
const toDays = (v: any, def: number[]) =>
  Array.isArray(v) ? (v.length ? [...v].sort((a, b) => a - b) : def) : (v == null ? def : [Number(v)])
function periodText(row: any) {
  if (row.period_type === 'weekly') return '每周' + toDays(row.day_of_week, [0]).map((d: number) => DOW[d]).join('、')
  if (row.period_type === 'monthly') return '每月' + toDays(row.day_of_month, [1]).join('、') + '号'
  return '每日'
}
const periodPreview = computed(() => {
  if (form.value.period_type === 'weekly') return periodText(form.value) + '将'
  if (form.value.period_type === 'monthly') return periodText(form.value) + '将'
  return '每天将'
})

// 与后端 plan_service.exec_cron_for 同口径的预览计算（发送 - 提前量 + 2*idx，回绕取当日时刻）
function execTimes(row: any): string {
  const n = Array.isArray(row.template_ids) ? row.template_ids.length : 1
  const [h, m] = (row.send_time || '18:30').split(':').map(Number)
  const base = ((h * 60 + m - (row.exec_lead_minutes ?? 60)) % 1440 + 1440) % 1440
  const fmt = (t: number) => `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`
  const times = Array.from({ length: Math.min(n, 4) }, (_, i) => fmt((base + i * 2) % 1440))
  return times.join(' / ') + (n > 4 ? ` …共${n}个` : '')
}

// 模板 → 其他计划的引用映射（编辑提示用；排除自身）
const sharedMap = computed(() => {
  const map: Record<number, string> = {}
  for (const p of plans.value) {
    for (const tid of p.template_ids || []) {
      if (p.id !== form.value.id) map[tid] = map[tid] ? `${map[tid]}、${p.name}` : p.name
    }
  }
  return map
})

async function load() {
  loading.value = true
  try {
    plans.value = await http.get('/report-plans') as any
    const tpls: any = await http.get('/templates')
    templates.value = Array.isArray(tpls) ? tpls : (tpls.items || [])
    jobs.value = await http.get('/scheduler') as any
  } catch { plans.value = [] }
  finally { loading.value = false }
}

// ─── 执行任务抽屉（v1.5.1 自独立页合并）───
const jobs = ref<any[]>([])
const tasksVisible = ref(false)
const tasksPlan = ref<any>(null)          // null = 独立任务视图
const tasksTitle = computed(() => tasksPlan.value ? `执行任务 · ${tasksPlan.value.name}` : '独立执行任务（手工/存量）')
function tasksOf(pid: number) { return jobs.value.filter((j: any) => j.plan_id === pid) }
const orphanJobs = computed(() => jobs.value.filter((j: any) => !j.plan_id))
const drawerJobs = computed(() => tasksPlan.value ? tasksOf(tasksPlan.value.id) : orphanJobs.value)
function openTasks(plan: any) { tasksPlan.value = plan; tasksVisible.value = true }

// cron → 人话（覆盖计划编排生成的常见形态）
function cronText(row: any) {
  const c = row.cron_expression || ''
  const m = c.match(/^(\d+)\s+(\d+)\s+(\S+)\s+\*\s+(\S+)$/)
  if (m && row.schedule_type === 'cron') {
    const [, mm, hh, dom, dow] = m
    const t = `${hh.padStart(2, '0')}:${mm.padStart(2, '0')}`
    if (dom !== '*' && dow === '*') return `每月${+dom}日 ${t}`
    if (dow !== '*' && dom === '*') {
      const map: Record<string, string> = { mon: '一', tue: '二', wed: '三', thu: '四', fri: '五', sat: '六', sun: '日' }
      return `每周${map[dow] || dow} ${t}`
    }
    if (dom === '*' && dow === '*') return `每天 ${t}`
  }
  return c || row.schedule_type || '—'
}

const jobRunning = ref<Record<number, boolean>>({})
async function toggleJob(row: any, v: boolean) {
  try {
    await http.put(`/scheduler/${row.id}`, { enabled: v })
    row.enabled = v
    ElMessage.success(v ? '已启用' : '已暂停（下次保存计划时会按计划配置恢复）')
  } catch (e: any) { ElMessage.error(e?.response?.data?.detail || '操作失败') }
}

async function runJob(row: any) {
  jobRunning.value = { ...jobRunning.value, [row.id]: true }
  try {
    const resp: any = await http.post(`/inspections/run/${row.template_id}?schedule_job_id=${row.id}`, null, { timeout: 600000 })
    if (resp?.status === 'completed') ElMessage.success('执行完成')
    else ElMessage.warning(`执行结束：${resp?.status || '未知'}`)
    load()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '执行失败')
  } finally { jobRunning.value = { ...jobRunning.value, [row.id]: false } }
}

async function removeJob(row: any) {
  try {
    await http.delete(`/scheduler/${row.id}`)
    ElMessage.success('已删除（不影响计划：保存计划时会自动重建编排）')
    load()
  } catch (e: any) { ElMessage.error(e?.response?.data?.detail || '删除失败') }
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

function openCreate() {
  form.value = emptyForm()
  notifyChannels.value = ['email']
  emailTargets.value = ''
  drawer.value = true
}

function openEdit(row: any) {
  form.value = {
    ...emptyForm(), ...row,
    day_of_week: toDays(row.day_of_week, [0]),
    day_of_month: toDays(row.day_of_month, [1]),
  }
  notifyChannels.value = (row.notify_method || '').split(',').filter(Boolean)
  emailTargets.value = notifyChannels.value.includes('email') ? row.notify_target : ''
  drawer.value = true
}

async function save() {
  const f = form.value
  if (!f.name.trim()) { ElMessage.warning('请填写计划名称'); return }
  if (!f.template_ids.length) { ElMessage.warning('请至少选择一个巡检模板'); return }
  const method = notifyChannels.value.join(',')
  const target = notifyChannels.value.includes('email') ? emailTargets.value.trim() : ''
  if (method && !target && notifyChannels.value.includes('email')) {
    ElMessage.warning('邮件渠道需要填写收件地址'); return
  }
  const body: any = {
    name: f.name.trim(), description: f.description || '', template_ids: f.template_ids,
    period_type: f.period_type, send_time: f.send_time,
    day_of_week: toDays(f.day_of_week, [0]), day_of_month: toDays(f.day_of_month, [1]),
    exec_lead_minutes: f.exec_lead_minutes ?? 60,
    notify_method: method, notify_target: target, enabled: f.enabled,
  }
  if (!body.day_of_week.length) { ElMessage.warning('请至少选择一个发送日'); return }
  if (!body.day_of_month.length) { ElMessage.warning('请至少选择一个发送日'); return }
  saving.value = true
  try {
    if (f.id) await http.put(`/report-plans/${f.id}`, body)
    else await http.post('/report-plans', body)
    ElMessage.success(f.id ? '计划已更新，执行编排已同步' : '计划已创建，巡检执行已自动编排')
    drawer.value = false
    load()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '保存失败')
  } finally { saving.value = false }
}

async function toggle(row: any, v: boolean) {
  try {
    await http.put(`/report-plans/${row.id}`, { enabled: v })
    row.enabled = v
    ElMessage.success(v ? '已启用（执行任务同步恢复）' : '已停用（执行任务与报告发送一并暂停）')
  } catch (e: any) { ElMessage.error(e?.response?.data?.detail || '操作失败') }
}

async function runNow(row: any) {
  runningId.value = row.id
  try {
    const res: any = await http.post(`/report-plans/${row.id}/run`)
    if (res.digest_id) {
      ElMessage.success(`已生成并发送（收件 ${res.sent_to?.length || 0} 路）`)
      router.push(`/reports/digest/${res.digest_id}`)
    } else ElMessage.warning(res.message || '未生成报告')
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '生成失败')
  } finally { runningId.value = null }
}

function viewReports(row: any) { router.push({ path: '/reports', query: { plan: row.id } }) }

async function remove(row: any) {
  try {
    await ElMessageBox.confirm(
      `删除计划「${row.name}」？其自动编排的执行任务将被禁用，已生成的报告保留。`, '删除计划', { type: 'warning' })
    await http.delete(`/report-plans/${row.id}`)
    ElMessage.success('已删除')
    load()
  } catch { /* 取消 */ }
}

onMounted(load)
</script>

<style scoped>
.head-row { display:flex;justify-content:space-between;align-items:center;margin-bottom:10px }
.page-title { font-weight:700;font-size:16px;margin:0 }
.mono { font-family:'JetBrains Mono',ui-monospace,monospace;font-size:12px;color:var(--c-text-sub) }
.notify-target { font-size:11px;color:var(--c-text-sub);max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap }
.tip { font-size:12px;color:var(--c-text-muted);margin-left:6px }
.preview { margin-top:8px;padding:10px 12px;background:var(--c-soft-bg);border:1px dashed var(--c-border);border-radius:8px }
.tasks-tip { font-size:12px;color:var(--c-text-sub);background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius:8px;padding:8px 12px;margin-bottom:12px;line-height:1.6 }
.pv-title { font-size:12px;font-weight:700;color:var(--c-heading);margin-bottom:4px }
.pv-body { font-size:12px;color:var(--c-text-sub);line-height:1.7 }
</style>
