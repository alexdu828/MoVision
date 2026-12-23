<!-- 计划关联执行任务表（v1.6.2）：行内展开与独立任务抽屉共用 -->
<template>
  <el-table :data="jobs" size="small" stripe style="width:100%">
    <el-table-column label="执行任务" min-width="170">
      <template #default="{ row }">
        <span style="font-weight: 400">{{ row.name }}</span>
        <div v-if="!row.plan_id" class="mono sub">模板：{{ row.template_name || '模板已删除' }}</div>
      </template>
    </el-table-column>
    <el-table-column label="调度" width="150">
      <template #default="{ row }">
        <span style="font-size:12px">{{ cronText(row) }}</span>
        <div class="mono sub">{{ row.cron_expression || row.schedule_type }}</div>
      </template>
    </el-table-column>
    <el-table-column label="上次执行" width="120">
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
      <template #default="{ row }"><span class="mono" style="font-size:12px">{{ row.enabled ? fmtShort(row.next_run_at) : '—' }}</span></template>
    </el-table-column>
    <el-table-column label="启用" width="55" align="center">
      <template #default="{ row }">
        <el-switch :model-value="row.enabled" size="small" @change="(v: boolean) => emit('toggle', row, v)" />
      </template>
    </el-table-column>
    <el-table-column label="操作" width="170">
      <template #default="{ row }">
        <el-button size="small" link type="primary" :loading="running[row.id]" @click="emit('run', row)">执行</el-button>
        <el-button size="small" link @click="emit('history', row)">历史</el-button>
        <el-popconfirm title="删除该执行任务？" @confirm="emit('remove', row)">
          <template #reference><el-button size="small" link type="danger">删除</el-button></template>
        </el-popconfirm>
      </template>
    </el-table-column>
  </el-table>
</template>

<script setup lang="ts">
import { useTimeFormat } from '@/composables/useTimeFormat'
import type { ScheduleJob } from '@/api/types'

defineProps<{
  jobs: ScheduleJob[]
  running: Record<number, boolean>
}>()
const emit = defineEmits<{
  (e: 'toggle', row: ScheduleJob, v: boolean): void
  (e: 'run', row: ScheduleJob): void
  (e: 'history', row: ScheduleJob): void
  (e: 'remove', row: ScheduleJob): void
}>()

const { formatShort: fmtShort } = useTimeFormat()

// cron → 人话（与 Plans 抽屉旧实现一致）
function cronText(row: ScheduleJob) {
  if (row.schedule_type === 'once') {
    return row.run_at ? `单次 ${fmtShort(row.run_at)}` : '单次未设置时间'
  }
  const c = row.cron_expression || ''
  const m = c.match(/^(\d+)\s+(\d+)\s+(\S+)\s+\*\s+(\S+)$/)
  if (m && row.schedule_type === 'cron') {
    const [, mm, hh, dom, dow] = m
    const t = `${hh.padStart(2, '0')}:${mm.padStart(2, '0')}`
    // 生产方 plan_service 对 weekly/monthly 生成逗号列表（"1,15" / "wed,fri"），逐项映射
    if (dom !== '*' && dow === '*') {
      const days = dom.split(',').map((d: string) => +d).filter((n: number) => !Number.isNaN(n))
      if (days.length) return `每月${days.join('、')}日 ${t}`
    }
    if (dow !== '*' && dom === '*') {
      const map: Record<string, string> = { mon: '一', tue: '二', wed: '三', thu: '四', fri: '五', sat: '六', sun: '日' }
      const days = dow.split(',').map((d: string) => map[d.trim()] || d.trim())
      return `每周${days.join('、')} ${t}`
    }
    if (dom === '*' && dow === '*') return `每天 ${t}`
  }
  return c || row.schedule_type || '—'
}
</script>

<style scoped>
.mono { font-family:'IBM Plex Mono',ui-monospace,monospace }
.sub { font-size:12px;color:var(--c-text-muted) }
</style>
