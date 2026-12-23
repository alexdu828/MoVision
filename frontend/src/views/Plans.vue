<!-- 巡检计划页（v1.11.0）：任务 × 汇总周期多选 × 收件人 × 任务分组；保存后自动编排执行任务 -->
<template>
  <div class="page-container plans-page">
    <PageHeader title="巡检计划" desc="按巡检对象创建任务：每个任务单独设置执行节奏、汇总周期与通知方式，结果汇总为任务报告并完成一次 AI 整体分析；任务分组仅用于归类管理。">
      <template #actions>
        <el-button v-if="orphanJobs.length" size="small" plain @click="openTasks()">独立任务（{{ orphanJobs.length }}）</el-button>
        <el-button type="primary" size="small" @click="openCreate">
          <el-icon><Plus /></el-icon>新建任务
        </el-button>
      </template>
    </PageHeader>

    <!-- 统计条：任务分组 / 任务 / 启用任务 / 执行任务 -->
    <div class="stat-strip">
      <div class="stat-strip-item">
        <div class="stat-strip-value">{{ groups.length }}</div>
        <div class="stat-strip-label">任务分组</div>
      </div>
      <div class="stat-strip-item">
        <div class="stat-strip-value">{{ plans.length }}</div>
        <div class="stat-strip-label">任务</div>
      </div>
      <div class="stat-strip-item">
        <div class="stat-strip-value">{{ plansEnabledCount }}</div>
        <div class="stat-strip-label">启用任务</div>
      </div>
      <div class="stat-strip-item">
        <div class="stat-strip-value">{{ planJobsCount }}</div>
        <div class="stat-strip-label">执行任务</div>
      </div>
      <div class="stat-strip-aside">
        <el-tooltip content="任务到点自动执行并汇总报告；停用任务后，其执行任务同步暂停，下次保存时按任务配置恢复。" placement="top">
          <span class="remind-link"><el-icon><Bell /></el-icon>任务到期提醒</span>
        </el-tooltip>
      </div>
    </div>

    <!-- 任务列表卡片 -->
    <div class="panel-card">
      <div class="panel-card-head">
        <div class="panel-card-title">
          <h2>任务列表</h2>
          <span>{{ filteredPlans.length }} 个任务</span>
        </div>
        <div class="panel-card-tools">
          <el-input v-model="planKeyword" size="small" clearable placeholder="搜索任务、巡检对象或业务链" style="width:230px">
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

      <!-- 分组过滤 chips：分组是纯组织概念，仅用于筛选展示 -->
      <div class="seg-group group-chips">
        <button type="button" class="seg-btn" :class="{ 'is-active': groupFilter === 'all' }" @click="groupFilter = 'all'">全部 <small>{{ plans.length }}</small></button>
        <button type="button" class="seg-btn" :class="{ 'is-active': groupFilter === 'none' }" @click="groupFilter = 'none'">未分组 <small>{{ ungroupedCount }}</small></button>
        <button v-for="g in groups" :key="g.id" type="button" class="seg-btn" :class="{ 'is-active': groupFilter === g.id }" @click="groupFilter = g.id">{{ g.name }} <small>{{ g.task_count }}</small></button>
        <el-button size="small" plain @click="openGroups">分组管理</el-button>
      </div>

      <el-table :data="filteredPlans" v-loading="loading" style="width:100%" row-key="id">
        <el-table-column label="任务" min-width="240">
          <template #default="{ row }">
            <div class="plan-name-cell">
              <span class="plan-name">{{ row.name }}</span>
              <el-tag v-if="!row.enabled" size="small" type="warning" style="margin-left:4px">已停用</el-tag>
            </div>
            <div v-if="row.description" class="plan-desc">{{ row.description }}</div>
          </template>
        </el-table-column>
        <!-- 分组列：从任务名内联标签拆出独立成列，表头漏斗可按分组筛选 -->
        <el-table-column label="分组" column-key="group" min-width="120" :filters="groupFilterOptions" :filter-method="matchGroupFilter">
          <template #default="{ row }">
            <el-tag v-if="row.group_name" size="small" type="info">{{ row.group_name }}</el-tag>
            <span v-else class="task-sub">未分组</span>
          </template>
        </el-table-column>
        <el-table-column label="巡检对象" min-width="250">
          <template #default="{ row }">
            <template v-if="row.target_type === 'chain'">
              <el-tag size="small" type="warning" style="margin-right:6px">业务链</el-tag>
              <span class="object-link">{{ row.chain_name || '已删除业务链' }}</span>
            </template>
            <template v-else-if="row.target_type === 'all'">
              <el-tag size="small" type="success" style="margin-right:6px">全站</el-tag>
              <span>全部启用模板（动态）</span>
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
        <el-table-column label="执行任务" min-width="250">
          <template #default="{ row }">
            <div class="task-cell">
              <span class="task-count">{{ row.target_type === 'chain' ? '发送时现场巡检' : row.target_type === 'all' ? '由每日采集任务负责' : (tasksOf(row.id).length ? tasksOf(row.id).length + ' 个执行任务' : '未编排执行任务') }}</span>
              <span class="task-sub" v-if="periodsOf(row).length">{{ periodsLine(row) }} 发送</span>
              <span v-if="row.target_type === 'chain'" class="task-sub">到点执行业务链巡检并汇总{{ row.notify_method ? ' · 通知 ' + row.notify_method.split(',').map(chName).join(' / ') : '' }}</span>
              <span v-else-if="row.target_type === 'all'" class="task-sub">动态解析全部启用模板，汇总时只读已采集结果{{ row.notify_method ? ' · 通知 ' + row.notify_method.split(',').map(chName).join(' / ') : '' }}</span>
              <span v-else class="task-sub">提前 {{ row.exec_lead_minutes }} 分钟执行巡检{{ row.notify_method ? ' · 通知 ' + row.notify_method.split(',').map(chName).join(' / ') : '' }}</span>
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
                    <el-dropdown-item command="run" :disabled="runningId === row.id">立即发送</el-dropdown-item>
                    <el-dropdown-item v-if="row.target_type !== 'chain'" command="collect" :disabled="runningId === row.id">立即采集</el-dropdown-item>
                    <el-dropdown-item v-if="hasLegacyTime(row)" command="align">对齐默认发送时间</el-dropdown-item>
                    <el-dropdown-item command="reports">查看报告</el-dropdown-item>
                    <el-dropdown-item command="toggle">{{ row.enabled ? '停用任务' : '启用任务' }}</el-dropdown-item>
                    <el-dropdown-item command="remove" divided>删除任务</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && !plans.length" description="还没有任务，点击右上角「新建任务」开始" :image-size="72" style="padding: 24px 0" />
      <el-empty v-else-if="!loading && plans.length && !filteredPlans.length" description="没有符合筛选条件的任务" :image-size="60" style="padding: 24px 0" />
    </div>

    <!-- 编辑抽屉 -->
    <el-drawer v-model="drawer" :title="form.id ? '编辑任务' : '新建任务'" :size="'min(520px, 96vw)'" direction="rtl">
      <el-form label-width="96px" label-position="left">
        <el-form-item label="任务名称" required>
          <el-input v-model="form.name" maxlength="200" placeholder="如：核心交易系统日报" />
        </el-form-item>
        <el-form-item label="任务分组">
          <el-select v-model="form.group_id" clearable filterable placeholder="不分组" style="width:100%">
            <el-option v-for="g in groups" :key="g.id" :label="g.name" :value="g.id" />
          </el-select>
          <div class="tip" style="margin-left:0;margin-top:4px">仅用于归类管理任务，可在「分组管理」中增改删</div>
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="1" maxlength="500" />
        </el-form-item>
        <el-form-item label="巡检对象" required>
          <el-radio-group v-model="form.target_type">
            <el-radio value="templates">设备模板组</el-radio>
            <el-radio value="all">全部启用模板</el-radio>
            <el-radio value="chain">业务链</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="form.target_type === 'chain'" label="业务链" required>
          <el-select v-model="form.chain_id" filterable clearable style="width:100%" placeholder="选择本任务要巡检的业务链" :loading="chainsLoading">
            <el-option v-for="c in chains" :key="c.id" :label="c.name" :value="c.id">
              <span>{{ c.name }}</span>
              <el-tag v-if="c.critical" size="small" type="danger" style="float:right;margin-top:4px">核心</el-tag>
              <span style="float:right;color:var(--c-text-muted);font-size:12px;margin-right:6px">{{ c.node_count }} 节点</span>
            </el-option>
          </el-select>
          <div v-if="!chainsLoading && !chains.length" class="tip" style="margin-left:0;margin-top:4px">暂无业务链，请先在「业务视图」创建</div>
        </el-form-item>
        <el-form-item v-else-if="form.target_type === 'all'" label="巡检对象">
          <div class="tip" style="margin-left:0">动态覆盖全部启用模板；由全局采集任务在每日采集时刻采集，发送时只汇总窗口内已有结果。</div>
        </el-form-item>
        <el-form-item v-else label="关联模板" required>
          <el-select v-model="form.template_ids" multiple filterable style="width:100%" placeholder="选择本任务要汇总的巡检模板">
            <el-option v-for="t in templates" :key="t.id" :label="t.name" :value="t.id" :disabled="!t.enabled">
              <span>{{ t.name }}</span>
              <span v-if="!t.enabled" style="float:right;color:var(--c-text-muted);font-size:12px">已禁用</span>
              <span v-else-if="sharedMap[t.id]" style="float:right;color:var(--c-warning-text);font-size:12px">也在「{{ sharedMap[t.id] }}」</span>
            </el-option>
          </el-select>
        </el-form-item>
        <el-form-item label="汇总周期" required>
          <el-checkbox-group v-model="periodTypes">
            <el-checkbox value="daily">每日</el-checkbox>
            <el-checkbox value="weekly">每周</el-checkbox>
            <el-checkbox value="monthly">每月</el-checkbox>
          </el-checkbox-group>
          <div class="tip" style="margin-left:0;margin-top:4px">可多选，各周期到点分别汇总发送一份报告</div>
        </el-form-item>
        <el-form-item v-if="periodTypes.includes('daily')" label="每日">
          <el-time-picker v-model="periodCfg.daily.send_time" format="HH:mm" value-format="HH:mm" :clearable="false" style="width:140px" />
          <span class="tip">每天的发送时刻</span>
        </el-form-item>
        <el-form-item v-if="periodTypes.includes('weekly')" label="每周">
          <el-select v-model="periodCfg.weekly.days" multiple style="width:210px" placeholder="每周发送日，可多选">
            <el-option v-for="(n, i) in DOW_NAMES" :key="i" :value="i" :label="n" />
          </el-select>
          <el-time-picker v-model="periodCfg.weekly.send_time" format="HH:mm" value-format="HH:mm" :clearable="false" style="width:140px;margin-left:8px" />
        </el-form-item>
        <el-form-item v-if="periodTypes.includes('monthly')" label="每月">
          <el-select v-model="periodCfg.monthly.days" multiple style="width:210px" placeholder="每月发送日，可多选">
            <el-option v-for="d in 28" :key="d" :value="d" :label="`${d} 号`" />
          </el-select>
          <el-time-picker v-model="periodCfg.monthly.send_time" format="HH:mm" value-format="HH:mm" :clearable="false" style="width:140px;margin-left:8px" />
        </el-form-item>
        <el-form-item v-if="form.target_type === 'templates'" label="执行提前量">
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
        <el-form-item v-if="notifyChannels.includes('wechat')" label="企业微信 Webhook">
          <el-input v-model="wechatWebhook" placeholder="留空使用全局配置；也可填写本任务专用群机器人地址" />
        </el-form-item>
        <el-form-item v-if="notifyChannels.includes('dingtalk')" label="钉钉 Webhook">
          <el-input v-model="dingtalkWebhook" placeholder="留空使用全局配置；也可填写本任务专用群机器人地址" />
        </el-form-item>
        <el-form-item v-if="notifyChannels.includes('email')" label="日报明细附件">
          <el-checkbox v-model="form.attach_detail_excel">日报邮件附带明细 Excel</el-checkbox>
          <div class="tip" style="margin-left:0;margin-top:4px">仅每日周期生效，周报/月报始终只发汇总正文；附件含摘要、设备×指标明细（业务链按评分/非评分分表）、异常明细、覆盖与未知。</div>
        </el-form-item>
        <el-form-item label="启用任务">
          <el-switch v-model="form.enabled" />
        </el-form-item>

        <div class="preview">
          <div class="pv-title">⚙ 保存后自动编排</div>
          <div v-if="form.target_type === 'chain'" class="pv-body">
            <template v-if="form.chain_id">
              {{ periodsPreviewText }}到点现场执行业务巡检「{{ selectedChainName }}」（链状态判定 + 根因分析，无独立执行任务），随后汇总生成业务报告并发送。
            </template>
            <span v-else style="color:var(--c-text-muted)">尚未选择业务链</span>
          </div>
          <div v-else-if="form.target_type === 'all'" class="pv-body">
            {{ periodsPreviewText }}动态汇总全部启用模板，报告发送前只读取窗口内已采集结果（不内联巡检）。
          </div>
          <div v-else-if="form.template_ids.length" class="pv-body">
            {{ periodsPreviewText }}将巡检 {{ form.template_ids.length }} 个模板：
            <span class="mono">{{ execTimes({ periods: formPeriods, template_ids: form.template_ids, exec_lead_minutes: form.exec_lead_minutes }) }}</span>
            起依次执行（间隔 2 分钟错峰），各周期到点分别汇总生成任务报告并发送。
          </div>
          <div v-else class="pv-body" style="color:var(--c-text-muted)">尚未选择模板</div>
        </div>
      </el-form>
      <template #footer>
        <el-button @click="drawer = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-drawer>

    <!-- 分组管理对话框（v1.11.0）：纯组织概念，组内有任务时禁止删除 -->
    <el-dialog v-model="groupsVisible" title="任务分组" :width="'min(600px, 94vw)'">
      <p class="tip" style="margin:0 0 10px">分组仅用于归类管理任务，不影响执行与报告发送；组内还有任务时不能删除（需先将任务移出分组）。</p>
      <div class="group-add">
        <el-input v-model="newGroupName" size="small" placeholder="分组名称" maxlength="100" style="width:150px" @keyup.enter="addGroup" />
        <el-input v-model="newGroupDesc" size="small" placeholder="描述（可选）" maxlength="500" style="flex:1" @keyup.enter="addGroup" />
        <el-button size="small" type="primary" :loading="groupSaving" @click="addGroup">添加</el-button>
      </div>
      <el-table :data="groups" size="small" style="width:100%;margin-top:10px">
        <el-table-column label="名称" min-width="130">
          <template #default="{ row }">
            <el-input v-if="editingGroupId === row.id" v-model="editGroupName" size="small" maxlength="100" />
            <span v-else style="font-weight:600">{{ row.name }}</span>
          </template>
        </el-table-column>
        <el-table-column label="描述" min-width="130">
          <template #default="{ row }">
            <el-input v-if="editingGroupId === row.id" v-model="editGroupDesc" size="small" maxlength="500" />
            <span v-else class="task-sub">{{ row.description || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="任务数" width="70" align="center">
          <template #default="{ row }">{{ row.task_count }}</template>
        </el-table-column>
        <el-table-column label="操作" width="120">
          <template #default="{ row }">
            <template v-if="editingGroupId === row.id">
              <el-button size="small" link type="primary" @click="saveGroup(row)">保存</el-button>
              <el-button size="small" link @click="editingGroupId = 0">取消</el-button>
            </template>
            <template v-else>
              <el-button size="small" link type="primary" @click="startEditGroup(row)">编辑</el-button>
              <el-tooltip :content="row.task_count ? `组内还有 ${row.task_count} 个任务，请先将其移出分组` : '删除分组'" placement="top">
                <span style="margin-left:8px">
                  <el-button size="small" link type="danger" :disabled="row.task_count > 0" @click="removeGroup(row)">删除</el-button>
                </span>
              </el-tooltip>
            </template>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!groups.length" :image-size="40" description="还没有分组" />
    </el-dialog>

    <!-- 独立任务抽屉（手工/存量执行任务兜底管理） -->
    <el-drawer v-model="tasksVisible" title="独立执行任务（手工/存量）" :size="'min(720px, 96vw)'" direction="rtl">
      <div class="tasks-tip">未归属任何任务的手工/存量执行任务。建议尽快迁移：新建任务并关联对应模板后，删除这里的旧任务。</div>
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
      </el-table>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, WarningFilled, Search, Refresh, EditPen, MoreFilled, VideoPlay, Document, Bell } from '@element-plus/icons-vue'
import http from '@/api/http'
import { inspectionAPI } from '@/api/inspections'
import { bizAPI } from '@/api/business'
import type {
  BizChainListItem, ReportPlan, ReportPlanForm, PlanGroup, PlanTargetType,
  PeriodConfig, PlanPeriodType, InspectionTemplate, InspectionTask, ScheduleJob,
} from '@/api/types'

type PlanJob = ScheduleJob
interface PeriodRow {
  periods?: PeriodConfig[]
  template_ids?: number[]
  exec_lead_minutes?: number
}
interface PlanRunDigest { digest_id: number; sent_to?: string[]; status?: string; period_type?: string }
interface PlanRunResponse { digests?: PlanRunDigest[]; message?: string }
import PlanTasksTable from '@/components/PlanTasksTable.vue'
import { useTimeFormat } from '@/composables/useTimeFormat'

const router = useRouter()
const { formatShort: fmtShort } = useTimeFormat()
const planKeyword = ref('')
const planFilter = ref<'all' | 'enabled' | 'disabled'>('all')
const groupFilter = ref<'all' | 'none' | number>('all')
const loading = ref(false)
const saving = ref(false)
const runningId = ref<number | null>(null)
const plans = ref<ReportPlan[]>([])
const templates = ref<InspectionTemplate[]>([])
const groups = ref<PlanGroup[]>([])
const drawer = ref(false)
const wechatWebhook = ref('')
const dingtalkWebhook = ref('')

const emptyForm = () => ({
  id: 0, name: '', description: '', template_ids: [] as number[],
  target_type: 'templates' as PlanTargetType, chain_id: null as number | null,
  group_id: null as number | null,
  exec_lead_minutes: 60, notify_method: 'email', notify_target: '',
  attach_detail_excel: true, enabled: true,
})
const form = ref(emptyForm())

// ─── 汇总周期多选（v1.11.0）：每类型一份配置，保存时按 daily>weekly>monthly 组装 periods ───
const PERIOD_ORDER: PlanPeriodType[] = ['daily', 'weekly', 'monthly']
const DOW = ['一', '二', '三', '四', '五', '六', '日']
const DOW_NAMES = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
const periodTypes = ref<PlanPeriodType[]>(['daily'])
const defaultCfg = () => ({
  daily: { send_time: '08:00', days: [] as number[] },
  weekly: { send_time: '08:00', days: [] as number[] },
  monthly: { send_time: '08:00', days: [1] as number[] },
})
const periodCfg = ref(defaultCfg())
const formPeriods = computed<PeriodConfig[]>(() =>
  PERIOD_ORDER.filter(t => periodTypes.value.includes(t))
    .map(t => ({ type: t, send_time: periodCfg.value[t].send_time || '08:00', days: [...periodCfg.value[t].days] })))
// 有效周期 = 后端 periods 首个（normalize_periods 已按 daily>weekly>monthly 排序）
function effectivePeriod(row: PeriodRow): PeriodConfig {
  return row?.periods?.[0] || { type: 'daily', send_time: '08:00', days: [] }
}
function effectiveSendTime(row: PeriodRow): string { return effectivePeriod(row).send_time || '08:00' }
function hasLegacyTime(row: ReportPlan): boolean { return (row.periods || []).some((p) => p.send_time === '18:30') }
// 周期调度（不含类型前缀）：daily→"18:30"、weekly→"周三、五 09:00"、monthly→"1号 10:00"
function periodSchedule(p: PeriodConfig): string {
  if (p.type === 'weekly') return (p.days || []).map(d => DOW[d]).join('、') + ' ' + (p.send_time || '')
  if (p.type === 'monthly') return (p.days || []).join('、') + '号 ' + (p.send_time || '')
  return p.send_time || ''
}
function periodLabel(p: PeriodConfig): string {
  if (p.type === 'weekly') return '每周' + periodSchedule(p)
  if (p.type === 'monthly') return '每月' + periodSchedule(p)
  return '每日 ' + periodSchedule(p)
}
// 报表类型标签（执行任务列用）：daily→日报、weekly→周报、monthly→月报，便于区分各周期时刻
function reportTypeLabel(t: string): string { return t === 'weekly' ? '周报' : t === 'monthly' ? '月报' : '日报' }
function periodsOf(row: PeriodRow): PeriodConfig[] { return Array.isArray(row?.periods) ? row.periods : [] }
// 执行任务列周期行：每个周期带 日报/周报/月报 前缀，如「日报 18:30 · 周报 周三、五 09:00 · 月报 1号 10:00」
function periodsLine(row: PeriodRow): string {
  return periodsOf(row).map(p => reportTypeLabel(p.type) + ' ' + periodSchedule(p)).join(' · ')
}
const periodsPreviewText = computed(() => {
  const ps = formPeriods.value
  if (!ps.length) return '尚未选择汇总周期（至少选择 1 个）；'
  return ps.map(periodLabel).join('、') + ' 汇总；'
})

// 与后端 plan_service.exec_cron_for 同口径的预览计算（按最高频周期的发送时刻 - 提前量 + 2*idx，回绕取当日时刻）
function execTimes(row: PeriodRow): string {
  const n = Array.isArray(row.template_ids) ? row.template_ids.length : 1
  const [h, m] = effectiveSendTime(row).split(':').map(Number)
  const send = h * 60 + m
  const lead = row.exec_lead_minutes ?? 60
  const maxOffset = Math.max(0, lead - 1)
  const fmt = (t: number) => `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`
  const times = Array.from({ length: Math.min(n, 4) }, (_, i) => {
    const raw = send - lead + Math.min(i * 2, maxOffset)
    return fmt(((raw % 1440) + 1440) % 1440)
  })
  return times.join(' / ') + (n > 4 ? ` …共${n}个` : '')
}

// 业务链列表（chain 任务选择器；与 load 同口径分段捕获）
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

const chName = (m: string) => ({ email: '邮件', wechat: '企微', dingtalk: '钉钉' } as Record<string, string>)[m] || m

// 模板 → 其他任务的引用映射（编辑提示用；排除自身）
const sharedMap = computed(() => {
  const map: Record<number, string> = {}
  for (const p of plans.value) {
    for (const tid of p.template_ids || []) {
      if (p.id !== form.value.id) map[tid] = map[tid] ? `${map[tid]}、${p.name}` : p.name
    }
  }
  return map
})

async function loadGroups() {
  try { groups.value = (await http.get<unknown, PlanGroup[]>('/plan-groups')) || [] } catch { /* 保留已加载数据 */ }
}

async function load() {
  loading.value = true
  // 分段捕获：任一请求失败保留其余已加载数据，不再清空 plans（错误 toast 由拦截器统一弹）
  try {
    plans.value = await http.get<unknown, ReportPlan[]>('/report-plans')
  } catch { /* 保留已加载数据 */ }
  loadGroups()
  try {
    const tpls = await http.get<unknown, InspectionTemplate[] | { items?: InspectionTemplate[] }>('/templates')
    templates.value = Array.isArray(tpls) ? tpls : (tpls.items || [])
  } catch { /* 保留已加载数据 */ }
  loadChains()
  try {
    jobs.value = await http.get<unknown, PlanJob[]>('/scheduler')
  } catch { /* 保留已加载数据 */ }
  finally { loading.value = false }
}

// ─── 执行任务：行内展开（v1.6.2）+ 独立任务抽屉 ───
const jobs = ref<PlanJob[]>([])
const tasksVisible = ref(false)           // 仅独立任务抽屉使用
function tasksOf(pid: number) { return jobs.value.filter((j) => j.plan_id === pid) }
const orphanJobs = computed(() => jobs.value.filter((j) => !j.plan_id))
function openTasks() { tasksVisible.value = true }

const plansEnabledCount = computed(() => plans.value.filter((p) => p.enabled).length)
const planJobsCount = computed(() => jobs.value.filter((j) => j.plan_id).length)
const planJobsEnabled = computed(() => jobs.value.filter((j) => j.plan_id && j.enabled).length)
const ungroupedCount = computed(() => plans.value.filter((p) => !p.group_id).length)
const filteredPlans = computed(() => plans.value.filter((p) => {
  if (planFilter.value === 'enabled' && !p.enabled) return false
  if (planFilter.value === 'disabled' && p.enabled) return false
  if (groupFilter.value !== 'all') {
    if (groupFilter.value === 'none') { if (p.group_id) return false }
    else if (p.group_id !== groupFilter.value) return false
  }
  const q = planKeyword.value.trim().toLowerCase()
  if (!q) return true
  const hay = [p.name, p.description, p.group_name, p.chain_name, ...(p.template_names || [])].filter(Boolean).join(' ').toLowerCase()
  return hay.includes(q)
}))
// 分组列表头筛选：选项 = 未分组 + 各分组，按 group_id 匹配（与顶部分组 chips 相互独立、可叠加）
const GROUP_NONE = '__none__'
const groupFilterOptions = computed(() => [
  { text: '未分组', value: GROUP_NONE },
  ...groups.value.map((g) => ({ text: g.name, value: g.id })),
])
function matchGroupFilter(value: string | number | null, row: ReportPlan): boolean {
  if (value === GROUP_NONE) return !row.group_id
  return row.group_id === value
}
function planMore(cmd: string, row: ReportPlan) {
  if (cmd === 'run') runNow(row)
  else if (cmd === 'collect') collectNow(row)
  else if (cmd === 'align') alignDefaults(row)
  else if (cmd === 'reports') viewReports(row)
  else if (cmd === 'toggle') toggle(row, !row.enabled)
  else if (cmd === 'remove') remove(row)
}

const jobRunning = ref<Record<number, boolean>>({})
async function toggleJob(row: PlanJob, v: boolean) {
  try {
    await http.put(`/scheduler/${row.id}`, { enabled: v })
    row.enabled = v
    ElMessage.success(v ? '已启用' : '已暂停（下次保存任务时会按任务配置恢复）')
  } catch { /* 拦截器已统一提示 */ }
}

let plansAlive = true
onBeforeUnmount(() => { plansAlive = false })

async function runJob(row: PlanJob) {
  if (!row.template_id) { ElMessage.warning('该执行任务未关联巡检模板'); return }
  jobRunning.value = { ...jobRunning.value, [row.id]: true }
  try {
    // M9：后端建任务后立即返回 running，需轮询任务详情直到终态（与巡检预览一致）
    const created = await http.post<unknown, InspectionTask>(`/inspections/run/${row.template_id}?schedule_job_id=${row.id}`, null)
    if (!created?.id) { ElMessage.error('未返回巡检任务'); return }
    let current = created
    let guard = 0
    while (['pending', 'running'].includes(current.status) && guard < 600) {
      await new Promise((r) => setTimeout(r, 1000))
      if (!plansAlive) return
      guard += 1
      const detail = await inspectionAPI.getTaskDetail(created.id)
      current = detail.task
    }
    if (current.status === 'completed') ElMessage.success('执行完成')
    else if (current.status === 'failed' || current.status === 'cancelled') {
      ElMessage.error(`执行失败：${current.error_message || (current.status === 'cancelled' ? '任务已取消' : '请查看执行历史')}`)
    } else ElMessage.warning(`执行超时：${current.status || '未知'}`)
  } catch { /* 拦截器已统一提示 */ }
  finally {
    jobRunning.value = { ...jobRunning.value, [row.id]: false }
    if (plansAlive) load()
  }
}

async function removeJob(row: PlanJob) {
  try {
    await http.delete(`/scheduler/${row.id}`)
    ElMessage.success('已删除（不影响任务：保存任务时会自动重建编排）')
    load()
  } catch { /* 拦截器已统一提示 */ }
}

const histVisible = ref(false)
const histLoading = ref(false)
const histName = ref('')
const histTasks = ref<InspectionTask[]>([])
async function showHistory(row: PlanJob) {
  histName.value = row.name
  histVisible.value = true
  histLoading.value = true
  try {
    histTasks.value = await inspectionAPI.listTasks({ schedule_job_id: row.id, limit: 20 })
  } catch { histTasks.value = [] }
  finally { histLoading.value = false }
}

function openCreate() {
  form.value = emptyForm()
  periodTypes.value = ['daily']
  periodCfg.value = defaultCfg()
  notifyChannels.value = ['email']
  emailTargets.value = ''
  wechatWebhook.value = ''
  dingtalkWebhook.value = ''
  drawer.value = true
}

function openEdit(row: ReportPlan) {
  form.value = {
    ...emptyForm(), ...row,
    target_type: row.target_type === 'chain' ? 'chain' : row.target_type === 'all' ? 'all' : 'templates',
    chain_id: row.chain_id ?? null,
    group_id: row.group_id ?? null,
    attach_detail_excel: row.attach_detail_excel !== false,
  }
  // 拆解 periods → 勾选状态 + 各类型独立配置（后端保证每类型至多一条）
  const ps: PeriodConfig[] = Array.isArray(row.periods) ? row.periods : []
  periodTypes.value = PERIOD_ORDER.filter(t => ps.some(p => p?.type === t))
  const pick = (t: PlanPeriodType, defDays: number[]) => {
    const p = ps.find(x => x?.type === t)
    return p
      ? { send_time: p.send_time || '08:00', days: Array.isArray(p.days) && p.days.length ? [...p.days] : [...defDays] }
      : { send_time: '08:00', days: [...defDays] }
  }
  periodCfg.value = { daily: pick('daily', []), weekly: pick('weekly', [0]), monthly: pick('monthly', [1]) }
  notifyChannels.value = (row.notify_method || '').split(',').filter(Boolean)
  emailTargets.value = notifyChannels.value.includes('email') ? row.notify_target : ''
  wechatWebhook.value = row.wechat_webhook || ''
  dingtalkWebhook.value = row.dingtalk_webhook || ''
  drawer.value = true
}

async function save() {
  const f = form.value
  if (!f.name.trim()) { ElMessage.warning('请填写任务名称'); return }
  if (f.target_type === 'chain') {
    if (!f.chain_id) { ElMessage.warning('请选择业务链'); return }
  } else if (f.target_type === 'templates' && !f.template_ids.length) { ElMessage.warning('请至少选择一个巡检模板'); return }
  const periods = formPeriods.value
  if (!periods.length) { ElMessage.warning('请至少选择一个汇总周期'); return }
  if (periodTypes.value.includes('weekly') && !periodCfg.value.weekly.days.length) {
    ElMessage.warning('请至少选择一个每周发送日'); return
  }
  if (periodTypes.value.includes('monthly') && !periodCfg.value.monthly.days.length) {
    ElMessage.warning('请至少选择一个每月发送日'); return }
  const method = notifyChannels.value.join(',')
  const target = notifyChannels.value.includes('email') ? emailTargets.value.trim() : ''
  if (method && !target && notifyChannels.value.includes('email')) {
    ElMessage.warning('邮件渠道需要填写收件地址'); return
  }
  const body: ReportPlanForm = {
    name: f.name.trim(), description: f.description || '',
    target_type: f.target_type,
    template_ids: f.target_type === 'templates' ? f.template_ids : [],
    chain_id: f.target_type === 'chain' ? f.chain_id : null,
    group_id: f.group_id ?? null, periods,
    exec_lead_minutes: f.exec_lead_minutes ?? 60,
    notify_method: method, notify_target: target,
    wechat_webhook: notifyChannels.value.includes('wechat') ? wechatWebhook.value.trim() : '',
    dingtalk_webhook: notifyChannels.value.includes('dingtalk') ? dingtalkWebhook.value.trim() : '',
    attach_detail_excel: f.attach_detail_excel !== false, enabled: f.enabled,
  }
  saving.value = true
  try {
    if (f.id) await http.put(`/report-plans/${f.id}`, body)
    else await http.post('/report-plans', body)
    ElMessage.success(f.id
      ? '任务已更新，执行编排已同步'
      : (f.target_type === 'chain' ? '任务已创建，报告发送已排期' : f.target_type === 'all' ? '任务已创建，报告发送已排期' : '任务已创建，巡检执行已自动编排'))
    drawer.value = false
    load()
  } catch { /* 拦截器已统一提示 */ }
  finally { saving.value = false }
}

async function toggle(row: ReportPlan, v: boolean) {
  try {
    await http.put(`/report-plans/${row.id}`, { enabled: v })
    row.enabled = v
    const chain = row.target_type === 'chain'
    ElMessage.success(v ? (chain ? '已启用（报告发送已恢复）' : '已启用（执行任务同步恢复）')
      : (chain ? '已停用（报告发送已暂停）' : '已停用（执行任务与报告发送一并暂停）'))
  } catch { /* 拦截器已统一提示 */ }
}

async function runNow(row: ReportPlan) {
  runningId.value = row.id
  try {
    // v1.11.0：多周期任务一次为每个已选周期各生成一份报告，跳转第一份
    const res = await http.post<unknown, PlanRunResponse>(`/report-plans/${row.id}/run`)
    const list = res?.digests || []
    if (list.length) {
      const d0 = list[0]
      const failedCount = list.filter((d) => d.status === 'send_failed').length
      const sentCount = list.reduce((n, d) => n + (d.sent_to?.length || 0), 0)
      if (failedCount) {
        ElMessage.warning(`已生成 ${list.length} 份报告，${failedCount} 份投递失败（下次触发将自动补发）`)
      } else if (sentCount) {
        ElMessage.success(list.length > 1
          ? `已生成 ${list.length} 份报告（收件 ${sentCount} 路）`
          : `已生成并发送（收件 ${sentCount} 路）`)
      } else {
        ElMessage.success(list.length > 1
          ? `已生成 ${list.length} 份报告（未配置通知渠道，仅保存）`
          : '已生成报告（未配置通知渠道，仅保存）')
      }
      router.push(`/reports/digest/${d0.digest_id}`)
    } else ElMessage.warning(res?.message || '未生成报告')
  } catch { /* 拦截器已统一提示 */ }
  finally { runningId.value = null }
}

async function collectNow(row: ReportPlan) {
  runningId.value = row.id
  try {
    const res = await http.post<unknown, { message?: string; task_ids?: number[] }>(`/report-plans/${row.id}/collect`)
    ElMessage.success(res?.message || `采集完成（${res?.task_ids?.length || 0} 个任务）`)
  } catch { /* 拦截器已统一提示 */ }
  finally { runningId.value = null }
}

async function alignDefaults(row: ReportPlan) {
  try {
    const res = await http.post<unknown, { message?: string; changed?: number }>(`/report-plans/${row.id}/align-defaults`)
    ElMessage.success(res?.message || '已对齐')
    load()
  } catch { /* 拦截器已统一提示 */ }
}

function viewReports(row: ReportPlan) { router.push({ path: '/reports', query: { plan: row.id } }) }

async function remove(row: ReportPlan) {
  try {
    await ElMessageBox.confirm(
      `删除任务「${row.name}」？其自动编排的执行任务将被禁用，已生成的报告保留。`, '删除任务', { type: 'warning' })
  } catch { return /* 取消 */ }
  try {
    await http.delete(`/report-plans/${row.id}`)
    ElMessage.success('已删除')
    load()
  } catch { /* 删除失败由拦截器提示，不再被当作取消吞掉 */ }
}

// ─── 分组管理（v1.11.0）：增改删；组内有任务时后端 409，前端删除按钮置灰 ───
const groupsVisible = ref(false)
const groupSaving = ref(false)
const newGroupName = ref('')
const newGroupDesc = ref('')
const editingGroupId = ref(0)
const editGroupName = ref('')
const editGroupDesc = ref('')

function openGroups() { groupsVisible.value = true; loadGroups() }

async function addGroup() {
  const name = newGroupName.value.trim()
  if (!name) { ElMessage.warning('请填写分组名称'); return }
  groupSaving.value = true
  try {
    await http.post('/plan-groups', { name, description: newGroupDesc.value.trim() })
    newGroupName.value = ''; newGroupDesc.value = ''
    ElMessage.success('分组已添加')
    await loadGroups(); load()
  } catch { /* 拦截器已统一提示 */ }
  finally { groupSaving.value = false }
}

function startEditGroup(row: PlanGroup) {
  editingGroupId.value = row.id
  editGroupName.value = row.name
  editGroupDesc.value = row.description || ''
}

async function saveGroup(row: PlanGroup) {
  const name = editGroupName.value.trim()
  if (!name) { ElMessage.warning('请填写分组名称'); return }
  try {
    await http.put(`/plan-groups/${row.id}`, { name, description: editGroupDesc.value.trim() })
    editingGroupId.value = 0
    ElMessage.success('分组已更新')
    await loadGroups(); load()
  } catch { /* 拦截器已统一提示 */ }
}

async function removeGroup(row: PlanGroup) {
  try {
    await http.delete(`/plan-groups/${row.id}`)
    ElMessage.success('分组已删除')
    await loadGroups(); load()
  } catch { /* 拦截器已统一提示（组内有任务时后端返回 409） */ }
}

onMounted(load)
</script>

<style scoped>
.plans-page { max-width: none; }
.mono { font-family:'IBM Plex Mono',ui-monospace,monospace;font-size:12px;color:var(--c-text-sub) }
.tip { font-size:12px;color:var(--c-text-muted);margin-left:6px }
.preview { margin-top:8px;padding:10px 12px;background:var(--c-soft-bg);border:1px dashed var(--c-border);border-radius:0 }
.remind-link {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: 13px; color: var(--c-blue-deep); cursor: default;
}
/* 分组过滤行：与卡片头内容对齐（左右 20px），并与头部分隔线留出间距，避免贴边/贴线 */
.group-chips { margin: 0 0 10px; padding: 12px 20px 0; flex-wrap: wrap; }
.group-add { display: flex; gap: 8px; align-items: center; }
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
  border: none; border-radius: 0; background: transparent;
  color: var(--c-text-muted); cursor: pointer; transition: all .15s ease;
}
.more-btn:hover { color: var(--c-blue-deep); background: var(--c-blue-soft); }
.cell-ops { display: flex; align-items: center; gap: 4px; }
.cell-ops .el-button.is-link { padding: 0 2px; height: 26px; font-size: 13px; gap: 4px; }
.cell-ops .el-button.is-link .el-icon { margin-right: 2px; }
.pv-title { font-size:12px;font-weight: 600;color:var(--c-heading);margin-bottom:4px }
.pv-body { font-size:12px;color:var(--c-text-sub);line-height:1.7 }
</style>