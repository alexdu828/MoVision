<template>
  <div class="page-container">
    <h2 class="card-margin">巡检记录</h2>

    <el-card shadow="hover" class="card-margin">
      <el-table :data="tasks" v-loading="loading" stripe style="width: 100%">
        <el-table-column prop="template_name" label="模板" min-width="140" />
        <el-table-column label="触发方式" width="90">
          <template #default="{ row }">
            <el-tag :type="row.trigger_type === 'scheduled' ? 'success' : 'info'" size="small">
              {{ row.trigger_type === 'scheduled' ? '定时' : '手动' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="结果分布" min-width="240">
          <template #default="{ row }">
            <el-progress
              :percentage="calcPercent(row)"
              :color="progressColors"
              :stroke-width="18"
              :text-inside="true"
              style="width: 200px"
            />
          </template>
        </el-table-column>
        <el-table-column prop="overall_score" label="评分" width="70" />
        <el-table-column label="状态" width="80">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">
              {{ statusLabel(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="耗时" width="80">
          <template #default="{ row }">
            {{ row.duration_seconds ? row.duration_seconds.toFixed(1) + 's' : '—' }}
          </template>
        </el-table-column>
        <el-table-column prop="started_at" label="执行时间" width="160">
          <template #default="{ row }">{{ formatTime(row.started_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="160" fixed="right">
          <template #default="{ row }">
            <el-button type="primary" link @click="openReport(row.id)">查看报告</el-button>
            <el-dropdown trigger="click" @command="(cmd) => exportReport(row, cmd)">
              <el-button type="primary" link>
                导出 <el-icon><ArrowDown /></el-icon>
              </el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="html">HTML</el-dropdown-item>
                  <el-dropdown-item command="pdf">PDF</el-dropdown-item>
                  <el-dropdown-item command="json">JSON</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { previewWithAuth } from '@/utils/download'
import { inspectionAPI, reportAPI } from '@/api'

const loading = ref(false)
const tasks = ref<any[]>([])

const progressColors = [
  { color: '#f56c6c', percentage: 30 },
  { color: '#e6a23c', percentage: 70 },
  { color: '#67c23a', percentage: 100 },
]

function calcPercent(task: any) {
  const total = task.total_checks || 1
  return Math.round((task.healthy_count / total) * 100)
}

function statusType(s: string) {
  return { running: 'warning', completed: 'success', failed: 'danger' }[s] || 'info'
}
function statusLabel(s: string) {
  return { running: '执行中', completed: '已完成', failed: '失败' }[s] || s
}
function formatTime(t?: string) {
  if (!t) return '—'
  return new Date(t).toLocaleString('zh-CN', { month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit' })
}

async function exportReport(task: any) {
  const token = localStorage.getItem('patrol_token') || ''
  const url = `/api/v1/reports/export/${task.id}?fmt=html`
  previewWithAuth(url, token)
}


function openUrl(url: string) {
  const a = document.createElement('a')
  a.href = url
  a.target = '_blank'
  a.rel = 'noopener'
  a.click()
}

onMounted(async () => {
  loading.value = true
  try {
    tasks.value = await inspectionAPI.listTasks({ limit: 50 })
  } finally {
    loading.value = false
  }
})
</script>
