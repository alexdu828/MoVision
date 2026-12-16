<!-- 统一页头（P1）：标题 + 可选说明 + 右侧动作区
  用法：
    <PageHeader title="巡检报告" />
    <PageHeader title="用户管理" desc="说明文字">
      <template #actions> ...主操作按钮... </template>
    </PageHeader>
-->
<template>
  <div class="page-head">
    <div class="page-head-text">
      <h1 class="page-title">{{ title }}</h1>
      <p v-if="desc" class="page-desc">{{ desc }}</p>
    </div>
    <div v-if="$slots.actions" class="page-head-actions">
      <slot name="actions" />
    </div>
  </div>
</template>

<script setup lang="ts">
defineProps<{ title: string; desc?: string }>()
</script>

<style scoped>
.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.page-head-text { min-width: 0; }
.page-title {
  margin: 0;
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 20px;  /* OD: 页标题 20px/600 */
  font-weight: 600;
  color: var(--c-heading);
  letter-spacing: 0;
  line-height: 28px;
}
.page-desc {
  margin: 4px 0 0;
  font-size: 14px;  /* OD: 描述 14px #525252 */
  line-height: 21px;
  letter-spacing: 0.16px;
  color: var(--c-text-sub);
}
.page-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
</style>
