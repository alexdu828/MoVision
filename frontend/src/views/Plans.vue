<!-- 汇总分析计划（v1.5.0）：模板组 × 汇总周期/发送时刻 × 收件人；保存后自动编排巡检执行 -->
<template>
  <div class="page-container plans-page">
    <PageHeader title="巡检计划" desc="计划相当于一个分组，按巡检对象归集多个巡检任务：每个任务单独设置执行节奏、执行时刻与通知方式，结果汇总为本计划报告并完成一次 AI 整体分析。">
      <template #actions>
        <el-button v-if="orphanJobs.length" size="small" plain @click="openTasks()">独立任务（{{ orphanJobs.length }}）</el-button>
        <el-button type="primary" size="small" @click="openCreate">
          <el-icon><Plus /></el-icon>新建计划
        </el-button>
      </template>
    </PageHeader>

    <!-- 统计条：计划分组 / 巡检任务 / 启用任务 -->
    <div class="stat-strip">
      <div class="stat-strip-item">
        <div class="stat-strip-value">{{ plans.length }}</div>
        <div class="stat-strip-label">计划分组</div>
      </div>
      <div class="stat-strip-item">
        <div class="stat-strip-value">{{ planJobsCount }}</div>
        <div class="stat-strip-label">巡检任务</div>
      </div>
      <div class="stat-strip-item">
        <div class="stat-strip-value">{{ planJobsEnabled }}</div>
        <div class="stat-strip-label">启用任务</div>
      </div>
      <div class="stat-strip-aside">
        <el-tooltip content="计划到点自动执行并汇总报告；停用计划后，其巡检任务同步暂停，下次保存时按计划配置恢复。" placement="top">
          <span class="remind-link"><el-icon><Bell /></el-icon>计划到期提醒</span>
        </el-tooltip>
      </div>
    </div>

    <!-- 计划列表卡片 -->
    <div class="panel-card">
      <div class="panel-card-head">
        <div class="panel-card-title">
          <h2>计划列表</h2>
          <span>{{ filteredPlans.length }} 个计划</span>
        </div>
        <div class="panel-card-tools">
          <el-input v-model="planKeyword" size="small" clearable placeholder="搜索计划、巡检对象或业务链" style="width:230px">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <div class="seg-group">
            <button type="button" class="seg-btn" :class="{ 'is-active': planFilter === 'all' }" @click="planFilter = 'all'">全部 <small>{{ plans.length }}</small></button>
            <button type="button" class="seg-btn" :class="{ 'is-active': planFilter === 'enabled' }" @click="planFilter = 'enabled'">已启用 <small>{{ plans.filter(p => p.enabled).length }}</small></button>
            <button type="button" class="seg-btn" :class="{ 'is-active': planFilter === 'disabled' }" @click="planFilter = 'disabled'">已停用 <small>{{ plans.filter(p => !p.enabled).length }}</small></button>
          </div>
          <el-button size="small" :loading="loading" @click="load"><el-icon><Refresh /></el-icon>刷新</el-button>
        </div>
      </div>

      <el-table ref="tableRef" :data="filteredPlans" v-loading="loading" style="width:100%" row-key="id"
        :expand-row-keys="expandedKeys" @expand-change="onExpandChange">
        <el-table-column type="expand" width="44">
          <template #default="{ row }">
            <div class="group-panel">
              <div class="group-panel-head">
                <div class="group-panel-title">组内巡检任务 <span class="count">{{ tasksOf(row.id).length }}</span></div>
                <div class="group-panel-tools">
                  <el-button size="small" type="primary" plain @click="openEdit(row)"><el-icon><Plus /></el-icon>添加任务</el-button>
                  <el-button size="small" plain :loading="runningId === row.id" @click="runNow(row)"><el-icon><VideoPlay /></el-icon>执行计划</el-button>
                  <el-button size="small" plain @click="viewReports(row)"><el-icon><Document /></el-icon>查看报告</el-button>
                </div>
              </div>
              <p class="group-panel-desc">
                <template v-if="row.target_type === 'chain'">
                  <span v-if="tasksOf(row.id).length">共 {{ tasksOf(row.id).length }} 个任务，将在 {{ row.send_time }} 发送前 {{ row.exec_lead_minutes }} 分钟执行业务巡检「{{ row.chain_name || ('链 #' + row.chain_id) }}」（链状态判定 + 根因分析）；临时停用后，下次保存计划会按计划配置恢复。</span>
                  <span v-else class="warn-line"><el-icon><WarningFilled /></el-icon>计划尚未编排到执行任务（保存计划时自动生成；若刚删除过任务，重新保存一次计划即可恢复）。</span>
                </template>
                <template v-else>
                  <span v-if="tasksOf(row.id).length">共 {{ tasksOf(row.id).length }} 个巡检任务，{{ tasksOf(row.id).filter(j => j.enabled).length }} 个已启用。每个任务独立设置执行节奏、执行时刻与通知方式，执行结果汇总为本计划报告。本计划自动编排 {{ tasksOf(row.id).length }} 个执行任务（{{ periodText(row) }} {{ row.send_time }} 发送，提前 {{ row.exec_lead_minutes }} 分钟起逐个错峰巡检）。</span>
                  <span v-else class="warn-line"><el-icon><WarningFilled /></el-icon>计划尚未编排到执行任务（保存计划时自动生成；若刚删除过任务，重新保存一次计划即可恢复）。</span>
                </template>
              </p>
              <PlanTasksTable v-if="tasksOf(row.id).length" :jobs="tasksOf(row.id)" :running="jobRunning"
                @toggle="toggleJob" @run="runJob" @history="showHistory" @remove="removeJob" />
              <div class="group-panel-foot">{{ row.target_type === 'chain' ? '执行历史可在巡检报告中查看' : '停用或删除任务后，下次保存计划会按计划配置恢复编排' }}</div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="计划" min-width="240">
          <template #default="{ row }">
            <div class="plan-name-cell">
              <span class="plan-name">{{ row.name }}</span>
              <el-tag size="small" type="info" style="margin-left:8px">分组</el-tag>
              <el-tag v-if="!row.enabled" size="small" type="warning" style="margin-left:4px">已停用</el-tag>
            </div>
            <div v-if="row.description" class="plan-desc">{{ row.description }}</div>
          </template>
        </el-table-column>
        <el-table-column label="巡检对象" min-width="250">
          <template #default="{ row }">
            <template v-if="row.target_type === 'chain'">
              <el-tag size="small" type="warning" style="margin-right:6px">业务链</el-tag>
              <span class="object-link">{{ row.chain_name || ('链 #' + row.chain_id) }}</span>
            </template>
            <template v-else>
              <div class="object-tags">
                <el-tag v-for="n in row.template_names.slice(0, 3)" :key="n" size="small" style="margin-right:6px">{{ n }}</el-tag>
                <el-tooltip v-if="row.template_names.length > 3" :content="row.template_names.slice(3).join('、')" placement="top">
                  <el-tag size="small" type="info">+{{ row.template_names.length - 3 }}</el-tag>
                </el-tooltip>
                <el-tooltip v-if="row.shared_templates?.length" placement="top">
                  <template #content>
                    <div v-for="s in row.shared_templates" :key="s.template_id">{{ s.template_name }} 也被「{{ s.other_plans.join('」「') }}」引用</div>
                  </template>
                  <el-icon color="var(--c-warning)" style="margin-left:6px"><WarningFilled /></el-icon>
                </el-tooltip>
              </div>
            </template>
          </template>
        </el-table-column>
        <el-table-column label="巡检任务" min-width="250">
          <template #default="{ row }">
            <div class="task-cell">
              <span class="task-count">{{ tasksOf(row.id).length ? tasksOf(row.id).length + ' 个任务' : '未编排任务' }}</span>
              <span class="task-sub">{{ periodText(row) }} {{ row.send_time }} 发送 · 提前 {{ row.exec_lead_minutes }} 分钟{{ row.notify_method ? ' · 通知 ' + row.notify_method.split(',').map(chName).join(' / ') : '' }}</span>
              <span class="task-sub" v-if="tasksOf(row.id).length">自动巡检时刻 {{ execTimes(row) }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="启用" width="84" align="center">
          <template #default="{ row }">
            <el-switch :model-value="row.enabled" size="small" @change="(v: boolean) => toggle(row, v)" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="124">
          <template #default="{ row }">
            <div class="cell-ops">
              <el-button size="small" link type="primary" @click="openEdit(row)"><el-icon><EditPen /></el-icon>编辑</el-button>
              <el-dropdown trigger="click" @command="(cmd: string) => planMore(cmd, row)">
                <button type="button" class="more-btn" aria-label="更多操作"><el-icon><MoreFilled /></el-icon></button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="toggleExpand">{{ expandedKeys.includes(row.id) ? '收起任务' : '执行任务' }}（{{ tasksOf(row.id).length }}）</el-dropdown-item>
                    <el-dropdown-item command="run" :disabled="runningId === row.id">立即发送</el-dropdown-item>
                    <el-dropdown-item command="reports">查看报告</el-dropdown-item>
                    <el-dropdown-item command="toggle">{{ row.enabled ? '停用计划' : '启用计划' }}</el-dropdown-item>
                    <el-dropdown-item command="remove" divided>删除计划</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && !plans.length" description="还没有计划，点击右上角「新建计划」开始" :image-size="72" style="padding: 24px 0" />
      <el-empty v-else-if="!loading && plans.length && !filteredPlans.length" description="没有符合筛选条件的计划" :image-size="60" style="padding: 24px 0" />
    </div>

    <!-- 编辑抽屉 -->
    <el-drawer v-model="drawer" :title="form.id ? '编辑计划' : '新建计划'" :size="'min(520px, 96vw)'" direction="rtl">
      <el-form label-width="96px" label-position="left">
        <el-form-item label="计划名称" required>
          <el-input v-model="form.name" maxlength="200" placeholder="如：核心交易系统日报" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="1" maxlength="500" />
        </el-form-item>
        <el-form-item label="巡检对象" required>
          <el-radio-group v-model="form.target_type">
            <el-radio value="templates">设备模板组</el-radio>
            <el-radio value="chain">业务链</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="form.target_type === 'chain'" label="业务链" required>
          <el-select v-model="form.chain_id" filterable clearable style="width:100%" placeholder="选择本计划要巡检的业务链" :loading="chainsLoading">
            <el-option v-for="c in chains" :key="c.id" :label="c.name" :value="c.id">
              <span>{{ c.name }}</span>
              <el-tag v-if="c.critical" size="small" type="danger" style="float:right;margin-top:4px">核心</el-tag>
              <span style="float:right;color:var(--c-text-muted);font-size:12px;margin-right:6px">{{ c.node_count }} 节点</span>
            </el-option>
          </el-select>
          <div v-if="!chainsLoading && !chains.length" class="tip" style="margin-left:0;margin-top:4px">暂无业务链，请先在「业务视图」创建</div>
        </el-form-item>
        <el-form-item v-else label="关联模板" required>
          <el-select v-model="form.template_ids" multiple filterable style="width:100%" placeholder="选择本计划要汇总的巡检模板">
            <el-option v-for="t in templates" :key="t.id" :label="t.name" :value="t.id" :disabled="!t.enabled">
              <span>{{ t.name }}</span>
              <span v-if="!t.enabled" style="float:right;color:var(--c-text-muted);font-size:12px">已禁用</span>
              <span v-else-if="sharedMap[t.id]" style="float:right;color:var(--c-warning-text);font-size:12px">也在「{{ sharedMap[t.id] }}」</span>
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
          <div v-if="form.target_type === 'chain'" class="pv-body">
            <template v-if="form.chain_id">
              {{ periodPreview }}发送前 {{ form.exec_lead_minutes }} 分钟执行业务巡检「{{ selectedChainName }}」（链状态判定 + 根因分析，无逐模板错峰），{{ form.send_time }} 汇总生成业务报告并发送。
            </template>
            <span v-else style="color:var(--c-text-muted)">尚未选择业务链</span>
          </div>
          <div v-else-if="form.template_ids.length" class="pv-body">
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

    <!-- 独立任务抽屉（手工/存量兜底；计划关联任务已改为行内展开 v1.6.2） -->
    <el-drawer v-model="tasksVisible" title="独立执行任务（手工/存量）" :size="'min(720px, 96vw)'" direction="rtl">
      <div class="tasks-tip">未归属任何计划的手工/存量执行任务。建议尽快迁移到「巡检计划」管理：新建计划关联对应模板后，删除这里的旧任务。</div>
      <PlanTasksTable :jobs="orphanJobs" :running="jobRunning"
        @toggle="toggleJob" @run="runJob" @history="showHistory" @remove="removeJob" />
      <el-empty v-if="!orphanJobs.length" :image-size="50" description="没有独立任务" />
    </el-drawer>

    <!-- 执行历史弹窗（抽屉内二级） -->
    <el-dialog v-model="histVisible" :title="'执行历史 · ' + histName" :width="'min(640px, 94vw)'" append-to-body>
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
import { Plus, WarningFilled, Search, Refresh, EditPen, MoreFilled, VideoPlay, Document, Bell } from '@element-plus/icons-vue'
import http from '@/api/http'
import { inspectionAPI, bizAPI } from '@/api'
import type { BizChainListItem, ReportPlanForm, PlanTargetType } from '@/api/types'
import PlanTasksTable from '@/components/PlanTasksTable.vue'
import { useTimeFormat } from '@/composables/useTimeFormat'

const router = useRouter()
const { formatShort: fmtShort } = useTimeFormat()
const planKeyword = ref('')
const planFilter = ref<'all' | 'enabled' | 'disabled'>('all')
const loading = ref(false)
const saving = ref(false)
const runningId = ref<number | null>(null)
const plans = ref<any[]>([])
const templates = ref<any[]>([])
const drawer = ref(false)

const emptyForm = () => ({
  id: 0, name: '', description: '', template_ids: [] as number[],
  target_type: 'templates' as PlanTargetType, chain_id: null as number | null,
  period_type: 'daily', send_time: '18:30', day_of_week: [0] as number[], day_of_month: [1] as number[],
  exec_lead_minutes: 60, notify_method: 'email', notify_target: '', enabled: true,
})
const form = ref(emptyForm())

// 业务链列表（chain 计划选择器；与 load 同口径分段捕获）
const chains = ref<BizChainListItem[]>([])
const chainsLoading = ref(false)
async function loadChains() {
  chainsLoading.value = true
  try { chains.value = await bizAPI.list() } catch { /* 拦截器已统一提示 */ }
  finally { chainsLoading.value = false }
}
const selectedChainName = computed(() => chains.value.find(c => c.id === form.value.chain_id)?.name || '')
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
  // 分段捕获：任一请求失败保留其余已加载数据，不再清空 plans（错误 toast 由拦截器统一弹）
  try {
    plans.value = await http.get('/report-plans') as any
    expandedKeys.value = (plans.value as any[]).map((p: any) => p.id)
  } catch { /* 保留已加载数据 */ }
  try {
    const tpls: any = await http.get('/templates')
    templates.value = Array.isArray(tpls) ? tpls : (tpls.items || [])
  } catch { /* 保留已加载数据 */ }
  loadChains()
  try {
    jobs.value = await http.get('/scheduler') as any
  } catch { /* 保留已加载数据 */ }
  finally { loading.value = false }
}

// ─── 执行任务：行内展开（v1.6.2）+ 独立任务抽屉 ───
const jobs = ref<any[]>([])
const tasksVisible = ref(false)           // 仅独立任务抽屉使用
function tasksOf(pid: number) { return jobs.value.filter((j: any) => j.plan_id === pid) }
const orphanJobs = computed(() => jobs.value.filter((j: any) => !j.plan_id))
function openTasks() { tasksVisible.value = true }

const planJobsCount = computed(() => jobs.value.filter((j: any) => j.plan_id).length)
const planJobsEnabled = computed(() => jobs.value.filter((j: any) => j.plan_id && j.enabled).length)
const filteredPlans = computed(() => plans.value.filter((p: any) => {
  if (planFilter.value === 'enabled' && !p.enabled) return false
  if (planFilter.value === 'disabled' && p.enabled) return false
  const q = planKeyword.value.trim().toLowerCase()
  if (!q) return true
  const hay = [p.name, p.description, p.chain_name, ...(p.template_names || [])].filter(Boolean).join(' ').toLowerCase()
  return hay.includes(q)
}))
function planMore(cmd: string, row: any) {
  if (cmd === 'toggleExpand') toggleExpand(row)
  else if (cmd === 'run') runNow(row)
  else if (cmd === 'reports') viewReports(row)
  else if (cmd === 'toggle') toggle(row, !row.enabled)
  else if (cmd === 'remove') remove(row)
}

const tableRef = ref<any>(null)
const expandedKeys = ref<number[]>([])    // 默认全展开：一眼看到各计划关联任务
function onExpandChange(row: any, rows: any[]) { expandedKeys.value = rows.map((r: any) => r.id) }
function toggleExpand(row: any) { tableRef.value?.toggleRowExpansion(row, !expandedKeys.value.includes(row.id)) }

const jobRunning = ref<Record<number, boolean>>({})
async function toggleJob(row: any, v: boolean) {
  try {
    await http.put(`/scheduler/${row.id}`, { enabled: v })
    row.enabled = v
    ElMessage.success(v ? '已启用' : '已暂停（下次保存计划时会按计划配置恢复）')
  } catch { /* 拦截器已统一提示 */ }
}

async function runJob(row: any) {
  jobRunning.value = { ...jobRunning.value, [row.id]: true }
  try {
    const resp: any = await http.post(`/inspections/run/${row.template_id}?schedule_job_id=${row.id}`, null, { timeout: 600000 })
    if (resp?.status === 'completed') ElMessage.success('执行完成')
    else ElMessage.warning(`执行结束：${resp?.status || '未知'}`)
    load()
  } catch { /* 拦截器已统一提示 */ }
  finally { jobRunning.value = { ...jobRunning.value, [row.id]: false } }
}

async function removeJob(row: any) {
  try {
    await http.delete(`/scheduler/${row.id}`)
    ElMessage.success('已删除（不影响计划：保存计划时会自动重建编排）')
    load()
  } catch { /* 拦截器已统一提示 */ }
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
    target_type: row.target_type === 'chain' ? 'chain' : 'templates',
    chain_id: row.chain_id ?? null,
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
  if (f.target_type === 'chain') {
    if (!f.chain_id) { ElMessage.warning('请选择业务链'); return }
  } else if (!f.template_ids.length) { ElMessage.warning('请至少选择一个巡检模板'); return }
  const method = notifyChannels.value.join(',')
  const target = notifyChannels.value.includes('email') ? emailTargets.value.trim() : ''
  if (method && !target && notifyChannels.value.includes('email')) {
    ElMessage.warning('邮件渠道需要填写收件地址'); return
  }
  // 发送日判空须在 toDays 兑底之前对原始值按周期校验，避免清空选择被静默替换为默认值
  if (f.period_type === 'weekly' && !(Array.isArray(f.day_of_week) && f.day_of_week.length)) {
    ElMessage.warning('请至少选择一个发送日（每周）'); return
  }
  if (f.period_type === 'monthly' && !(Array.isArray(f.day_of_month) && f.day_of_month.length)) {
    ElMessage.warning('请至少选择一个发送日（每月）'); return
  }
  const body: ReportPlanForm = {
    name: f.name.trim(), description: f.description || '',
    target_type: f.target_type,
    template_ids: f.target_type === 'chain' ? [] : f.template_ids,
    chain_id: f.target_type === 'chain' ? f.chain_id : null,
    period_type: f.period_type, send_time: f.send_time,
    day_of_week: toDays(f.day_of_week, [0]), day_of_month: toDays(f.day_of_month, [1]),
    exec_lead_minutes: f.exec_lead_minutes ?? 60,
    notify_method: method, notify_target: target, enabled: f.enabled,
  }
  saving.value = true
  try {
    if (f.id) await http.put(`/report-plans/${f.id}`, body)
    else await http.post('/report-plans', body)
    ElMessage.success(f.id ? '计划已更新，执行编排已同步' : '计划已创建，巡检执行已自动编排')
    drawer.value = false
    load()
  } catch { /* 拦截器已统一提示 */ }
  finally { saving.value = false }
}

async function toggle(row: any, v: boolean) {
  try {
    await http.put(`/report-plans/${row.id}`, { enabled: v })
    row.enabled = v
    ElMessage.success(v ? '已启用（执行任务同步恢复）' : '已停用（执行任务与报告发送一并暂停）')
  } catch { /* 拦截器已统一提示 */ }
}

async function runNow(row: any) {
  runningId.value = row.id
  try {
    const res: any = await http.post(`/report-plans/${row.id}/run`)
    if (res.digest_id) {
      ElMessage.success(`已生成并发送（收件 ${res.sent_to?.length || 0} 路）`)
      router.push(`/reports/digest/${res.digest_id}`)
    } else ElMessage.warning(res.message || '未生成报告')
  } catch { /* 拦截器已统一提示 */ }
  finally { runningId.value = null }
}

function viewReports(row: any) { router.push({ path: '/reports', query: { plan: row.id } }) }

async function remove(row: any) {
  try {
    await ElMessageBox.confirm(
      `删除计划「${row.name}」？其自动编排的执行任务将被禁用，已生成的报告保留。`, '删除计划', { type: 'warning' })
  } catch { return /* 取消 */ }
  try {
    await http.delete(`/report-plans/${row.id}`)
    ElMessage.success('已删除')
    load()
  } catch { /* 删除失败由拦截器提示，不再被当作取消吞掉 */ }
}

onMounted(load)
</script>

<style scoped>
.plans-page { max-width: none; }
.mono { font-family:'IBM Plex Mono',ui-monospace,monospace;font-size:12px;color:var(--c-text-sub) }
.tip { font-size:12px;color:var(--c-text-muted);margin-left:6px }
.preview { margin-top:8px;padding:10px 12px;background:var(--c-soft-bg);border:1px dashed var(--c-border);border-radius:6px }
.warn-line { display:inline-flex; align-items:flex-start; gap:6px; color:var(--c-warning-text) }
.warn-line .el-icon { margin-top:3px; flex-shrink:0; }
.remind-link {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: 13px; color: var(--c-blue-deep); cursor: default;
}
.plan-name-cell { display: flex; align-items: center; flex-wrap: wrap; }
.plan-name { font-weight: 600; color: var(--c-heading); }
.plan-desc {
  margin-top: 3px; font-size: 12px; color: var(--c-text-muted);
  max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.object-tags { display: flex; align-items: center; flex-wrap: wrap; row-gap: 4px; }
.object-link { color: var(--c-blue-deep); font-size: 13px; font-weight: 500; }
.task-cell { display: flex; flex-direction: column; gap: 2px; line-height: 1.45; }
.task-count { font-size: 13px; font-weight: 600; color: var(--c-heading); }
.task-sub { font-size: 12px; color: var(--c-text-muted); }
.more-btn {
  width: 26px; height: 26px; display: inline-flex; align-items: center; justify-content: center;
  border: none; border-radius: 6px; background: transparent;
  color: var(--c-text-muted); cursor: pointer; transition: all .15s ease;
}
.more-btn:hover { color: var(--c-blue-deep); background: var(--c-blue-soft); }
.cell-ops { display: flex; align-items: center; gap: 4px; }
.cell-ops .el-button.is-link { padding: 0 2px; height: 26px; font-size: 13px; gap: 4px; }
.cell-ops .el-button.is-link .el-icon { margin-right: 2px; }
.pv-title { font-size:12px;font-weight: 600;color:var(--c-heading);margin-bottom:4px }
.pv-body { font-size:12px;color:var(--c-text-sub);line-height:1.7 }
</style>
