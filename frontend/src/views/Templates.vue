<template>
  <div class="page-container">
    <!-- 工具栏 -->
    <div class="toolbar card-margin" style="display: flex; justify-content: space-between">
      <h2>巡检模板</h2>
      <el-button type="primary" @click="$router.push('/templates/create')">
        <el-icon><Plus /></el-icon>新建模板
      </el-button>
    </div>

    <el-table :data="templates" v-loading="loading" stripe style="width: 100%">
      <el-table-column prop="name" label="模板名称" min-width="180" />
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
          {{ row.checks?.filter((c: any) => c.enabled !== false).length || 0 }}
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
          <span v-else style="color:var(--c-text-muted);font-size:11px">—</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="210" fixed="right">
        <template #default="{ row }">
          <div class="cell-ops">
            <el-button type="success" link :loading="runningRow === row.id" :disabled="!row.enabled"
              :title="row.enabled ? '立即执行一次巡检' : '模板已禁用，启用后可执行'"
              @click="runTemplate(row)">
              巡检
            </el-button>
            <el-button type="primary" link @click="$router.push(`/templates/${row.id}/edit`)">
              编辑
            </el-button>
            <el-button type="warning" link @click="copyTemplate(row)">
              复制
            </el-button>
            <el-popconfirm
              title="确定删除此模板？"
              @confirm="deleteTemplate(row)"
            >
              <template #reference>
                <el-button type="danger" link>删除</el-button>
              </template>
            </el-popconfirm>
          </div>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import { templateAPI, inspectionAPI } from '@/api'
import { useRouter } from 'vue-router'

const router = useRouter()
const runningRow = ref<number | null>(null)

async function runTemplate(row: any) {
  runningRow.value = row.id
  try {
    const task: any = await inspectionAPI.run(row.id)
    ElMessage.success(`「${row.name}」巡检完成，评分 ${task?.overall_score ?? '—'}`)
    if (task?.id) router.push(`/tasks/${task.id}`)
  } catch { /* 拦截器已提示 */ }
  finally { runningRow.value = null }
}

const loading = ref(false)
const templates = ref<any[]>([])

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


async function copyTemplate(template: any) {
  try {
    await templateAPI.copy(template.id)
    ElMessage.success('已复制')
    await loadTemplates()
  } catch {
    // 错误已在拦截器处理
  }
}

async function toggleEnabled(row: any) {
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

async function deleteTemplate(template: any) {
  try {
    await templateAPI.delete(template.id)
    ElMessage.success('已删除')
    await loadTemplates()
  } catch {
    // 错误已在拦截器处理
  }
}

onMounted(loadTemplates)
</script>
