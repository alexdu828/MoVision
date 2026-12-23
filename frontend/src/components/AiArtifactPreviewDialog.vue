<template>
  <el-dialog
    :model-value="visible"
    :title="title"
    width="min(960px, 94vw)"
    top="5vh"
    append-to-body
    destroy-on-close
    class="artifact-preview-dialog"
    @update:model-value="$emit('update:visible', $event)"
  >
    <div class="artifact-preview-body">
      <div v-if="loading" class="artifact-preview-state" v-loading="true">正在加载预览…</div>
      <div v-else-if="error" class="artifact-preview-state is-error">{{ error }}</div>
      <iframe
        v-else
        class="artifact-preview-frame"
        :srcdoc="html"
        sandbox=""
        referrerpolicy="no-referrer"
        title="文件安全预览"
      />
    </div>
    <template #footer>
      <el-button size="small" @click="$emit('update:visible', false)">关闭</el-button>
      <el-button size="small" type="primary" :disabled="!artifact" @click="artifact && $emit('download', artifact)">下载</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { ArtifactRef } from '@/api/types'

const props = defineProps<{
  visible: boolean
  artifact: ArtifactRef | null
  html: string
  loading?: boolean
  error?: string
}>()

defineEmits<{
  (e: 'update:visible', value: boolean): void
  (e: 'download', artifact: ArtifactRef): void
}>()

const title = computed(() => props.artifact?.filename ? `文件预览 · ${props.artifact.filename}` : '文件预览')
</script>

<style scoped>
.artifact-preview-body {
  height: min(68vh, 720px);
  min-height: 320px;
  border: 1px solid var(--el-border-color-light);
  border-radius: 6px;
  overflow: hidden;
  background: #f6f7f9;
}
.artifact-preview-state {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
  text-align: center;
}
.artifact-preview-state.is-error { color: var(--el-color-danger); }
.artifact-preview-frame {
  display: block;
  width: 100%;
  height: 100%;
  border: 0;
  background: #fff;
}
</style>
