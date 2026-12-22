<!-- 分类分析卡片（自 Reports 抽屉 / DigestReport 详情页收敛）：
     维度行两段式排版 + 单开手风琴行内详情，状态与样式自含。
     props.categoryJson 为后端 category_json；无有效维度（total_checks>0）时整体不渲染。 -->
<template>
  <div v-if="Object.keys(activeCategories).length"
    :class="[variant === 'panel' ? 'panel section' : 'ca-plain', 'ca-' + variant]"
    :style="variant === 'panel' ? undefined : { marginTop: '16px' }">
    <div v-if="variant === 'panel'" class="panel-title-row">
      <h3 class="panel-title">分类分析</h3>
      <span class="panel-note">点击维度行展开详情</span>
    </div>
    <div v-else class="ca-title">分类分析</div>
    <div class="category-list">
      <div v-for="(cat, key) in activeCategories" :key="key" class="category-row"
        :class="{ 'is-open': expandedCatKey === String(key) }"
        :aria-expanded="expandedCatKey === String(key) ? 'true' : 'false'"
        @click="toggleCat(String(key))">
        <div class="cr-top">
          <span class="cat-icon">{{ catIcons[String(key)] || '📊' }}</span>
          <span class="cat-name">{{ cat.label }}</span>
          <span class="cr-spacer"></span>
          <span class="cat-score" :style="{ color: scoreColor(cat.score) }">{{ cat.score }}<em>分</em></span>
          <span class="cat-status" :class="{ 'st-ok': scoreBand(cat.score) === 'ok', 'st-warn': scoreBand(cat.score) === 'warn', 'st-crit': scoreBand(cat.score) === 'err' }">{{ scoreLevel(cat.score) }}</span>
          <span class="cat-arrow">▸</span>
        </div>
        <div class="cr-bar" v-if="(cat.healthy + cat.warning + cat.error + cat.critical + (cat.unknown || 0)) > 0">
          <div class="cr-bar-seg seg-ok" :style="{ flexGrow: cat.healthy || 0 }"></div>
          <div class="cr-bar-seg seg-warn" :style="{ flexGrow: cat.warning || 0 }"></div>
          <div class="cr-bar-seg seg-err" :style="{ flexGrow: cat.error || 0 }"></div>
          <div class="cr-bar-seg seg-crit" :style="{ flexGrow: cat.critical || 0 }"></div>
          <div class="cr-bar-seg seg-unk" :style="{ flexGrow: cat.unknown || 0 }"></div>
        </div>
        <div class="cr-counts">
          <span class="cr-count"><i class="cr-dot c-ok"></i>{{ cat.healthy }} 健康</span>
          <span class="cr-count"><i class="cr-dot c-warn"></i>{{ cat.warning }} 告警</span>
          <span class="cr-count"><i class="cr-dot c-err"></i>{{ cat.error }} 错误</span>
          <span class="cr-count"><i class="cr-dot c-crit"></i>{{ cat.critical }} 严重</span>
          <span v-if="cat.unknown" class="cr-count"><i class="cr-dot c-unk"></i>{{ cat.unknown }} 未知</span>
        </div>
      </div>
    </div>
    <!-- v1.9.2：分类详情行内下方展开（单开手风琴，替代原右侧抽屉） -->
    <div v-if="catDetail" class="cat-detail">
      <div class="ds-head">
        <span class="ds-score" :style="{ color: scoreColor(catDetail.score) }">{{ catDetail.score }}<em>分</em></span>
        <span class="ds-label">{{ catDetail.label }}</span>
        <span class="ds-spacer"></span>
        <span class="ds-pill p-ok">{{ catDetail.healthy }} 健康</span>
        <span class="ds-pill p-warn">{{ catDetail.warning }} 告警</span>
        <span class="ds-pill p-err">{{ catDetail.error }} 错误</span>
        <span class="ds-pill p-crit">{{ catDetail.critical }} 严重</span>
        <span v-if="catDetail.unknown" class="ds-pill p-unk">{{ catDetail.unknown }} 未知</span>
      </div>
      <div v-if="catDetail.host_stats?.length" style="margin-top:14px">
        <h4 style="font-size:13px;font-weight: 600;margin-bottom:8px">关注主机</h4>
        <div v-for="h in catDetail.host_stats" :key="h.host" class="drawer-host-row">
          <span style="font-weight:600;font-size:12px">{{ h.host }}</span>
          <span :style="{ color: scoreColor(h.score), fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace', marginLeft: 'auto' }">{{ h.score }}</span>
          <div v-if="h.issues?.length" style="font-size:12px;color:var(--c-text-sub);margin-top:2px">
            <span v-for="(iss, i) in h.issues.slice(0, 3)" :key="i" style="display:block">{{ iss }}</span>
          </div>
        </div>
      </div>
      <div v-if="catDetail.top_issues?.length" style="margin-top:14px">
        <h4 style="font-size:13px;font-weight: 600;margin-bottom:8px">突出问题</h4>
        <div v-for="iss in catDetail.top_issues" :key="iss.host + iss.check" class="drawer-issue-row">
          <span :class="'di-sev di-' + iss.severity" />
          <span style="font-weight: 400">{{ iss.host }}</span>
          <span style="color:var(--c-text-sub)">{{ iss.check }}</span>
          <span style="font-family:'IBM Plex Mono',monospace;margin-left:auto">{{ iss.value }}{{ iss.unit }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { useScoreColor } from '@/composables/useScoreColor'

export interface CategoryStat {
  label: string
  score: number
  total_checks: number
  healthy: number
  warning: number
  error: number
  critical: number
  unknown?: number
  host_stats?: { host: string; score: number; issues?: string[] }[]
  top_issues?: { host: string; check: string; severity: string; value: string | number; unit?: string }[]
}

const props = withDefaults(defineProps<{
  /** 后端 category_json（维度 key → 统计）；null/空时不渲染 */
  categoryJson?: Record<string, CategoryStat> | null
  /** panel：详情页卡片面板（h3 标题 + 提示）；plain：抽屉内联标题（默认） */
  variant?: 'panel' | 'plain'
}>(), { categoryJson: null, variant: 'plain' })

const { scoreColor, scoreLevel, scoreBand } = useScoreColor()

const catIcons: Record<string, string> = { availability: '🟢', performance: '⚡', capacity: '💾', hardware: '🖥', alert: '🔔', infra: '⚡', service: '🔧', compute: '⚡', storage: '💾', network: '🌐', custom: '📊' }
const activeCategories = computed<Record<string, CategoryStat>>(() => {
  const cj = props.categoryJson
  if (!cj) return {}
  return Object.fromEntries(Object.entries(cj).filter(([, v]) => v.total_checks > 0))
})

const expandedCatKey = ref<string | null>(null)
function toggleCat(key: string) {
  expandedCatKey.value = expandedCatKey.value === key ? null : key
}
const catDetail = computed(() =>
  expandedCatKey.value && activeCategories.value[expandedCatKey.value]
    ? activeCategories.value[expandedCatKey.value]
    : null)

// 数据切换（如抽屉换报告）时收起展开态，等价原 openDrawer 中的 expandedCatKey 重置
watch(() => props.categoryJson, () => { expandedCatKey.value = null })
</script>

<style scoped>
/* panel 变体：与 DigestReport 详情页 .panel/.section 同值 */
.panel { background:var(--c-card);border:1px solid var(--c-border);border-radius: 0;padding:14px 16px }
.section { margin-top:16px;margin-bottom:16px }
.panel-title-row { display:flex;align-items:baseline;gap:8px;margin-bottom:12px }
.panel-title { margin:0;font-size:14px;font-weight: 500;color:var(--c-heading) }
.panel-note { font-size:12px;color:var(--c-text-muted) }
/* plain 变体：与 Reports 抽屉内联标题同值 */
.ca-title { font-size:13px;font-weight: 600;margin-bottom:8px;color:var(--c-heading) }

/* plain（抽屉）基础值与 Reports 原样式同值；panel（详情页）与 DigestReport 原样式同值 */
.ca-plain .category-row { margin-bottom:6px }
.ca-plain .cat-icon { font-size:16px }
.ca-plain .drawer-host-row { padding:8px 0 }
.ca-plain .drawer-issue-row { padding:6px 0 }
.ca-plain .cat-detail .drawer-host-row { padding:9px 2px }
.ca-plain .cat-detail .drawer-host-row > div { padding-left:initial }
.ca-plain .cat-detail .drawer-issue-row { gap:8px; padding:7px 0 }

.category-list { display:flex;flex-direction:column;gap:6px }
.category-row { display:flex;align-items:center;gap:8px;padding:10px 14px;border:1px solid var(--c-border);border-radius: 0;cursor:pointer;transition:all 0.15s }
.category-row:hover { border-color:var(--c-blue);background:var(--c-blue-soft) }
.cat-icon { font-size:18px;flex-shrink:0 }
.cat-name { font-weight:600;font-size:13px;min-width:70px }
.cat-score { font-weight: 600;font-family:'IBM Plex Mono',monospace;font-size:14px;min-width:45px }
.cat-status { display:inline-block;height:24px;line-height:24px;font-size:12px;font-weight:400;letter-spacing:0.32px;padding:0 8px;border-radius: 0;white-space:nowrap }
.st-ok { background:var(--c-ok-soft);color:var(--c-ok) }
.st-warn { background:var(--c-warn-soft);color:var(--c-text) }
.st-err { background:var(--c-danger-soft);color:var(--c-danger) }
.st-crit { background:var(--c-danger-soft);color:var(--c-danger) }
.cat-arrow { color:var(--c-text-muted);font-size:14px;flex-shrink:0 }

.drawer-host-row { padding:10px 0;border-bottom:1px solid var(--c-border) }
.drawer-host-row:last-child { border-bottom:none }
.drawer-issue-row { display:flex;align-items:center;gap:6px;padding:8px 0;font-size:12px;border-bottom:1px solid var(--c-border) }
.drawer-issue-row:last-child { border-bottom:none }
.di-sev { display:inline-block;width:8px;height:8px;border-radius:50%;flex-shrink:0 }
.di-warning { background:var(--c-warning) }
.di-error { background:var(--c-danger) }
.di-critical { background:var(--c-danger) }

/* v1.9.2 分类行内展开 */
.cat-detail { margin:-2px 0 10px; padding:14px; background:var(--c-soft-bg); border:1px solid var(--c-border); border-radius: 0; }
.category-row.is-open { border-color:var(--c-blue); background:var(--c-blue-soft) }
.category-row .cat-arrow { transition:transform 0.15s ease; display:inline-block }
.category-row.is-open .cat-arrow { transform:rotate(90deg) }

/* v1.9.3 分类分析：两段式行排版 + 行式详情头，杜绝单行拥挤 */
.category-row { display:block; gap:0; padding:11px 14px; }
.cat-name { min-width:0; font-size:14px; color:var(--c-heading); white-space:nowrap; }
.cat-score { min-width:0; font-size:16px; font-weight: 600; }
.cat-score em { font-style:normal; font-size:12px; color:var(--c-text-muted); margin-left:1px; }
.cr-top { display:flex; align-items:center; gap:10px; }
.cr-spacer { flex:1; }
.cat-status { flex-shrink:0; }
.cat-arrow { flex-shrink:0; }
.cr-bar { display:flex; gap:2px; height:6px; border-radius: 0; overflow:hidden; background:var(--c-tag-bg); margin:10px 0 7px; }
.cr-bar-seg { height:100%; min-width:0; }
.seg-ok { background:var(--c-ok); } .seg-warn { background:var(--c-warning); }
.seg-err { background:var(--c-danger); } .seg-crit { background:var(--c-danger); }
.seg-unk { background:var(--c-text-muted); }
.cr-counts { display:flex; gap:14px; flex-wrap:wrap; font-size:12px; color:var(--c-text-sub); font-family:'IBM Plex Mono',monospace; }
.cr-count { display:inline-flex; align-items:center; gap:5px; }
.cr-dot { width:7px; height:7px; border-radius:50%; display:inline-block; }
.c-ok{background:var(--c-ok)} .c-warn{background:var(--c-warning)} .c-err{background:var(--c-danger)} .c-crit{background:var(--c-danger)}
.c-unk{background:var(--c-text-muted)}
.ds-head { display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:11px 14px; background:var(--c-soft-bg); border:1px solid var(--c-border); border-radius: 0; }
.ds-score { font-size:24px; font-weight:600; font-family:'IBM Plex Sans','MiSans',sans-serif; line-height:28px; }
.ds-score em { font-style:normal; font-size:12px; color:var(--c-text-muted); }
.ds-label { font-size:13px; font-weight:600; color:var(--c-text-sub); }
.ds-spacer { flex:1; }
.ds-pill { display:inline-block; height:24px; line-height:24px; font-size:12px; font-weight:400; padding:0 8px; border-radius: 0; white-space:nowrap; font-family:'IBM Plex Mono',Menlo,monospace; }
.p-ok{color:var(--c-ok-deep);background:var(--c-ok-soft)} .p-warn{color:var(--c-text);background:var(--c-warn-soft)}
.p-err{color:var(--c-danger);background:var(--c-danger-soft)} .p-crit{color:var(--c-danger);background:var(--c-danger-soft)}
.p-unk{color:var(--c-text-sub);background:var(--c-tag-bg)}
/* 明细行：主机行 flex（分数贴右）+ 问题行省略号防挤 */
.cat-detail .drawer-host-row { display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; padding:9px 0; }
.cat-detail .drawer-host-row > div { flex-basis:100%; padding-left:0; }
.cat-detail .drawer-issue-row { display:flex; align-items:center; gap:8px; flex-wrap:wrap; padding:7px 0; }
.cat-detail .drawer-issue-row > span:nth-child(2) { white-space:nowrap; }
.cat-detail .drawer-issue-row > span:nth-child(3) { flex:1; min-width:140px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.cat-detail .drawer-issue-row > span:last-child { white-space:nowrap; }
@media (max-width:640px){ .cr-counts { gap:10px; } }
</style>
