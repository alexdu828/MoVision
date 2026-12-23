<template>
  <div class="artifact-card" :class="{ 'is-compact': compact }">
    <div class="artifact-icon" :class="'fmt-' + artifact.format">{{ formatLabel }}</div>
    <div class="artifact-main">
      <div class="artifact-name" :title="artifact.filename">{{ artifact.filename }}</div>
      <div class="artifact-meta">
        <span>{{ formatLabel }} 文件</span>
        <span>{{ sizeText }}</span>
        <span class="artifact-status" :class="'is-' + artifact.status">{{ statusText }}</span>
        <span v-if="expiresText">有效期至 {{ expiresText }}</span>
      </div>
      <div v-if="warnings.length" class="artifact-warn">{{ warnings.join('；') }}</div>
    </div>
    <div class="artifact-actions">
      <el-button size="small" text type="primary" :disabled="!isReady" @click="$emit('preview', artifact)">预览</el-button>
      <el-button size="small" text :disabled="!isReady" @click="$emit('download', artifact)">下载</el-button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { ArtifactRef } from '@/api/types'

const props = defineProps<{
  artifact: ArtifactRef
  compact?: boolean
}>()

defineEmits<{
  (e: 'preview', artifact: ArtifactRef): void
  (e: 'download', artifact: ArtifactRef): void
}>()

const formatLabel = computed(() => {
  const fmt = (props.artifact.format || '').toLowerCase()
  if (fmt === 'md' || fmt === 'markdown') return 'MD'
  if (fmt === 'html' || fmt === 'htm') return 'HTML'
  if (fmt === 'pdf') return 'PDF'
  if (fmt === 'docx' || fmt === 'word') return 'DOCX'
  if (fmt === 'xlsx' || fmt === 'excel') return 'XLSX'
  return fmt.toUpperCase() || 'FILE'
})
const isReady = computed(() => (props.artifact.status || 'ready') === 'ready')
const statusText = computed(() => {
  if (props.artifact.status === 'expired') return '已过期'
  if (props.artifact.status === 'failed') return '生成失败'
  return '可用'
})
const warnings = computed(() => (props.artifact.warnings || []).filter(Boolean))
const sizeText = computed(() => {
  const bytes = Number(props.artifact.size_bytes || 0)
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
})
function formatDate(value?: string) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}
const expiresText = computed(() => formatDate(props.artifact.expires_at))
</script>

<style scoped>
.artifact-card {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
  background: var(--el-bg-color);
}
.artifact-card + .artifact-card { margin-top: 8px; }
.artifact-card.is-compact { padding: 8px 10px; }
.artifact-icon {
  flex: 0 0 auto;
  width: 38px;
  height: 38px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 7px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: .2px;
  color: #fff;
  background: #64748b;
}
.artifact-icon.fmt-md { background: #3b82f6; }
.artifact-icon.fmt-html { background: #f97316; }
.artifact-icon.fmt-pdf { background: #dc2626; }
.artifact-icon.fmt-docx { background: #2563eb; }
.artifact-icon.fmt-xlsx { background: #16a34a; }
.artifact-main { min-width: 0; flex: 1; }
.artifact-name {
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--el-text-color-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.artifact-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin-top: 3px;
  font-size: 11px;
  color: var(--el-text-color-secondary);
}
.artifact-status { color: var(--el-color-success); }
.artifact-status.is-expired,
.artifact-status.is-failed { color: var(--el-color-danger); }
.artifact-warn {
  margin-top: 4px;
  font-size: 11px;
  line-height: 1.45;
  color: var(--el-color-warning-dark-2);
}
.artifact-actions {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 2px;
}
.artifact-actions .el-button + .el-button { margin-left: 0; }
</style>
