<template>
  <div class="page-container">
    <PageHeader title="巡检模板">
      <template #actions>
        <el-button type="primary" size="small" @click="$router.push('/templates/create')">
          <el-icon><Plus /></el-icon>新建模板
        </el-button>
      </template>
    </PageHeader>
    <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
      title="模板 = 目标主机组 + 巡检指标清单 + 告警阈值。启用模板后可点击「巡检预览」实时执行一次巡检，查看结果、试发通知并导出明细；保存巡检计划后系统会按发送时刻自动为该模板编排定时巡检。" />

    <el-table :data="templates" v-loading="loading" stripe style="width: 100%">
      <el-table-column prop="name" label="模板名称" min-width="180" />
      <el-table-column label="业务组" min-width="140" show-overflow-tooltip>
        <template #default="{ row }">
          <el-tag v-if="row.business_group" size="small" type="info">{{ row.business_group }}</el-tag>
          <span v-else style="color: var(--c-text-muted)">—</span>
        </template>
      </el-table-column>
      <el-table-column prop="description" label="描述" min-width="200" show-overflow-tooltip />
      <el-table-column label="主机组" min-width="200">
        <template #default="{ row }">
          <el-tag
            v-for="g in (row.host_group_names || [])"
            :key="g"
            size="small"
            style="margin-right: 4px; margin-bottom: 2px"
          >
            {{ g }}
          </el-tag>
          <span v-if="!row.host_group_names?.length" style="color: var(--c-text-muted)">—</span>
        </template>
      </el-table-column>
      <el-table-column label="指标数" width="80">
        <template #default="{ row }">
          {{ row.checks?.filter((c: CheckItem) => c.enabled !== false).length || 0 }}
        </template>
      </el-table-column>
      <el-table-column label="设备数" width="80">
        <template #default="{ row }">
          <span v-if="row.host_ids?.length">{{ row.host_ids.length }}</span>
          <span v-else-if="row.host_count">{{ row.host_count }}</span>
          <span v-else style="color: var(--c-text-muted)">全部</span>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="100" align="center">
        <template #default="{ row }">
          <el-switch
            :model-value="row.enabled"
            size="small"
            @change="toggleEnabled(row)"
            :loading="row._togglingEnabled"
          />
        </template>
      </el-table-column>
      <el-table-column prop="created_at" label="创建时间" width="160">
        <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="关联巡检计划" min-width="150">
        <template #default="{ row }">
          <template v-if="row.schedule_names?.length">
            <el-tag v-for="(name, i) in row.schedule_names" :key="i" size="small" type="info" style="margin:1px 2px">{{ name }}</el-tag>
          </template>
          <span v-else style="color:var(--c-text-muted);font-size:12px">—</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="124" fixed="right">
        <template #default="{ row }">
          <div class="cell-ops">
            <el-button size="small" link type="primary" @click="$router.push(`/templates/${row.id}/edit`)"><el-icon><EditPen /></el-icon>编辑</el-button>
            <el-dropdown trigger="click" @command="(cmd: string) => templateMore(cmd, row)">
              <button type="button" class="more-btn" aria-label="更多操作"><el-icon><MoreFilled /></el-icon></button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="preview" :disabled="!row.enabled">巡检预览</el-dropdown-item>
                  <el-dropdown-item command="once" :disabled="!row.enabled">定时单次</el-dropdown-item>
                  <el-dropdown-item command="copy">复制</el-dropdown-item>
                  <el-dropdown-item command="remove" divided>删除模板</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </template>
      </el-table-column>
    </el-table>
    <el-empty v-if="!loading && !templates.length" description="还没有巡检模板，点击右上角「新建模板」开始" />

    <TemplatePreviewDialog v-model="previewVisible" :template="previewTemplate" />

    <el-dialog v-model="onceVisible" title="单次定时巡检" :width="'min(420px, 94vw)'">
      <el-form label-width="88px" label-position="left">
        <el-form-item label="巡检模板">
          <span>{{ onceTemplate?.name }}</span>
        </el-form-item>
        <el-form-item label="执行时间" required>
          <el-date-picker
            v-model="onceRunAt"
            type="datetime"
            value-format="YYYY-MM-DDTHH:mm:ss"
            placeholder="选择未来执行时间"
            style="width:100%"
            :disabled-date="disablePastDate"
          />
        </el-form-item>
      </el-form>
      <div class="once-tip">到点执行一次巡检，完成后任务自动停用；可在「巡检计划 → 独立任务」查看执行结果。</div>
      <template #footer>
        <el-button size="small" @click="onceVisible = false">取消</el-button>
        <el-button size="small" type="primary" :loading="onceSaving" @click="saveOnceSchedule">确定</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, EditPen, MoreFilled } from '@element-plus/icons-vue'
import { templateAPI } from '@/api/templates'
import { scheduleAPI } from '@/api/inspections'
import type { CheckItem, InspectionTemplate } from '@/api/types'
import TemplatePreviewDialog from '@/components/TemplatePreviewDialog.vue'

type TemplateRow = InspectionTemplate & { _togglingEnabled?: boolean }

const previewVisible = ref(false)
const previewTemplate = ref<{ id: number; name: string; checks?: CheckItem[] } | null>(null)

const onceVisible = ref(false)
const onceSaving = ref(false)
const onceRunAt = ref('')
const onceTemplate = ref<TemplateRow | null>(null)

function disablePastDate(date: Date) {
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  return date.getTime() < today.getTime()
}

function openOnce(row: TemplateRow) {
  onceTemplate.value = row
  onceRunAt.value = ''
  onceVisible.value = true
}

async function saveOnceSchedule() {
  if (!onceTemplate.value) return
  if (!onceRunAt.value) {
    ElMessage.warning('请选择执行时间')
    return
  }
  if (new Date(onceRunAt.value).getTime() <= Date.now()) {
    ElMessage.warning('执行时间必须晚于当前时间')
    return
  }
  onceSaving.value = true
  try {
    await scheduleAPI.create({
      name: `${onceTemplate.value.name}·单次巡检`,
      template_id: onceTemplate.value.id,
      schedule_type: 'once',
      run_at: onceRunAt.value,
      enabled: true,
    })
    ElMessage.success('单次定时任务已创建')
    onceVisible.value = false
  } catch {
    // 错误已在拦截器处理
  } finally {
    onceSaving.value = false
  }
}

function openPreview(row: TemplateRow) {
  previewTemplate.value = { id: row.id, name: row.name, checks: row.checks }
  previewVisible.value = true
}

function templateMore(cmd: string, row: TemplateRow) {
  if (cmd === 'preview') openPreview(row)
  else if (cmd === 'once') openOnce(row)
  else if (cmd === 'copy') copyTemplate(row)
  else if (cmd === 'remove') removeTemplate(row)
}

const loading = ref(false)
const templates = ref<TemplateRow[]>([])

function formatTime(t?: string) {
  if (!t) return '—'
  return new Date(t).toLocaleString('zh-CN', { month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit' })
}

async function loadTemplates() {
  loading.value = true
  try {
    templates.value = await templateAPI.list()
  } finally {
    loading.value = false
  }
}


async function copyTemplate(template: TemplateRow) {
  try {
    await templateAPI.copy(template.id)
    ElMessage.success('已复制')
    await loadTemplates()
  } catch {
    // 错误已在拦截器处理
  }
}

async function toggleEnabled(row: TemplateRow) {
  row._togglingEnabled = true
  const newVal = !row.enabled
  try {
    await templateAPI.update(row.id, { enabled: newVal })
    row.enabled = newVal
    ElMessage.success(newVal ? '已启用' : '已禁用')
  } catch {
    // 恢复开关状态，错误已在拦截器处理
  } finally {
    row._togglingEnabled = false
  }
}

async function removeTemplate(template: TemplateRow) {
  try {
    await ElMessageBox.confirm(
      `删除模板「${template.name}」？被巡检计划或启用中的调度任务引用时需先解除，历史巡检记录保留。`, '删除模板', { type: 'warning' })
  } catch { return /* 取消 */ }
  try {
    const res = await templateAPI.delete(template.id)
    ElMessage.success(res?.message || '已删除')
    await loadTemplates()
  } catch {
    // 错误已在拦截器处理
  }
}

onMounted(loadTemplates)
</script>

<style scoped>
.more-btn {
  width: 26px; height: 26px; display: inline-flex; align-items: center; justify-content: center;
  border: none; border-radius: 0; background: transparent;
  color: var(--c-text-muted); cursor: pointer; transition: all .15s ease;
}
.more-btn:hover { color: var(--c-blue-deep); background: var(--c-blue-soft); }
.cell-ops { display: flex; align-items: center; gap: 4px; }
.cell-ops .el-button.is-link { padding: 0 2px; height: 26px; font-size: 13px; gap: 4px; }
.cell-ops .el-button.is-link .el-icon { margin-right: 2px; }
.once-tip { font-size:12px; color:var(--c-text-muted); line-height:1.5; }
</style>
