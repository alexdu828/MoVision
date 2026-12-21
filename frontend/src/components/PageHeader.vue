<template>
  <div class="page-head">
    <div class="page-head-text">
      <div class="page-crumb">
        <span class="crumb-root">运维监控</span>
        <span class="crumb-sep">/</span>
        <span class="crumb-cur">{{ crumb || title }}</span>
      </div>
      <h1 class="page-title">{{ title }}</h1>
      <p v-if="desc" class="page-desc">{{ desc }}</p>
    </div>
    <div v-if="$slots.actions" class="page-head-actions">
      <slot name="actions" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const props = defineProps<{ title: string; desc?: string }>()
const route = useRoute()
const crumb = computed(() => (route.meta?.title as string | undefined) || '')
</script>

<style scoped>
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px 24px;
  flex-wrap: wrap;
  margin-bottom: 18px;
}
.page-head-text { min-width: 0; }
.page-crumb {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
  font-size: 12px;
  line-height: 18px;
  color: var(--c-text-muted);
}
.crumb-sep { color: var(--c-text-muted); }
.crumb-cur { color: var(--c-text-muted); }
.page-title {
  margin: 0;
  font-family: 'IBM Plex Sans', 'MiSans', -apple-system, 'PingFang SC', 'Microsoft YaHei', sans-serif;
  font-size: 26px;
  font-weight: 500;
  color: var(--c-heading);
  letter-spacing: 0;
  line-height: 34px;
}
.page-desc {
  margin: 8px 0 0;
  max-width: 820px;
  font-size: 13px;
  line-height: 21px;
  color: var(--c-text-sub);
}
.page-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding-top: 24px;
}
@media (max-width: 768px) {
  .page-head-actions { padding-top: 0; }
  .page-title { font-size: 22px; line-height: 30px; }
}
</style>
