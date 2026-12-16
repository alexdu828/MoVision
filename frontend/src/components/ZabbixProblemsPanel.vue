<!-- Zabbix 当前问题面板（从 Reports.vue 完整提取，逻辑零变动） -->
<template>
  <el-card class="zbx-panel" style="margin-top:14px;margin-bottom:14px">
    <template #header>
      <div style="display:flex;justify-content:space-between;align-items:center">
        <div style="display:flex;align-items:center;gap:12px">
          <span style="font-weight: 600;font-size:16px;line-height:24px">Zabbix 当前问题</span>
          <span style="font-size:12px;color:var(--c-text-muted)">实时只读 · 直接取自 Zabbix 活跃告警</span>
        </div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <el-select v-model="selectedGroupIds" size="small" multiple collapse-tags
            collapse-tags-tooltip filterable clearable placeholder="选择主机组(空=全局)"
            style="width:280px;max-width:48vw" @change="loadProblems">
            <el-option v-for="g in problemGroups" :key="g.groupid"
              :label="`${g.name} (${g.problem_count})`" :value="g.groupid" />
          </el-select>
          <el-button size="small" :loading="problemsLoading" @click="loadProblems">
            <el-icon><Refresh /></el-icon> 刷新
          </el-button>
          <el-switch v-model="noiseFold" size="small" inline-prompt active-text="折叠噪音" inactive-text="全显" style="margin-left:2px" />
          <el-button size="small" @click="openNoiseConfig">
            <el-icon><Setting /></el-icon> 规则
          </el-button>
          <el-button size="small" type="primary" plain :loading="aiAllLoading"
            :disabled="aiAllLoading || !nonNoiseAggregated.length"
            title="仅对未被识别为噪音的真实告警做 AI 分析"
            @click="runAiAll" style="margin-left:2px">
            <el-icon><MagicStick /></el-icon> 全部分析（真实告警）
          </el-button>
          <el-button size="small" plain @click="aiDrawerVisible = true">
            <el-icon><Document /></el-icon> 查看汇总
          </el-button>
          <span v-if="aiAllLoading" style="font-size:12px;color:var(--c-purple)">分析中 {{ aiAllDone }}/{{ aiAllTotal }}</span>
        </div>
      </div>
    </template>

    <!-- AI 缓存策略配置条 -->
    <div class="ai-config-bar">
      <span class="ai-config-title">缓存策略</span>
      <label class="ai-config-item">
        <el-switch v-model="aiCacheConfig.autoTrigger" size="small" /><span>自动分析</span>
      </label>
      <label class="ai-config-item">
        <span>有效期</span>
        <el-select v-model.number="aiCacheConfig.ttlMinutes" size="small" style="width:92px">
          <el-option :value="5" label="5 分钟" /><el-option :value="10" label="10 分钟" />
          <el-option :value="30" label="30 分钟" /><el-option :value="60" label="60 分钟" />
        </el-select>
      </label>
      <label class="ai-config-item">
        <el-switch v-model="aiCacheConfig.persist" size="small" /><span>跨刷新保留</span>
      </label>
      <span class="ai-config-hint">AI 分析结果与过期时间可被配置</span>
    </div>

    <div v-if="problems.length" style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px;font-size:12px">
      <span>共 <b>{{ problemsTotal }}</b> 条活跃问题：</span>
      <span v-for="(cnt, k) in sevCounts" :key="k" :style="{color: sevColor(k), fontWeight:'600'}">
        {{ sevLabel(k) }} {{ cnt }}
      </span>
      <span v-if="noiseFold && noisyAggregated.length" style="color:var(--c-text-muted)">· 已折叠 {{ noisyAggregated.length }} 组疑似噪音</span>
    </div>

    <!-- 聚合表格 -->
    <el-table :data="noiseFold ? nonNoiseAggregated : aggregatedProblems" v-loading="problemsLoading"
      style="width:100%" empty-text="当前无活跃问题"
      :row-class-name="({ row }: any) => row.noise ? 'zbx-agg-row-noise' : ''">
      <el-table-column type="expand">
        <template #default="{ row }">
          <div style="padding:4px 8px 8px 48px">
            <div v-for="ev in row.events" :key="ev.eventid" style="display:flex;align-items:center;gap:12px;padding:4px 0;border-bottom:1px dashed var(--c-border);font-size:12px">
              <span style="font-family:'IBM Plex Mono',monospace;color:var(--c-text-sub)">{{ formatTs(ev.clock) }}</span>
              <span v-if="ev.acknowledged" style="color:var(--c-ok);font-weight:600">已确认</span>
              <span v-else style="color:var(--c-danger);font-weight:600">未确认</span>
              <span style="color:var(--c-text-muted)">event #{{ ev.eventid }}</span>
            </div>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="级别" width="100">
        <template #default="{ row }">
          <span :class="['zbx-sev','zbx-sev-'+row.severity]">{{ row.severity_label }}</span>
        </template>
      </el-table-column>
      <el-table-column label="问题描述" min-width="240">
        <template #default="{ row }">
          <span style="font-size:12px">{{ row.name }}</span>
          <span v-if="row.count >= 3" class="zbx-agg-hfbadge" style="margin-left:6px">高频</span>
          <span v-if="row.noise" class="zbx-agg-noisebadge" style="margin-left:4px">噪音</span>
        </template>
      </el-table-column>
      <el-table-column label="次数" width="70" align="center">
        <template #default="{ row }">
          <span style="font-weight: 600;font-size:14px;color:var(--c-heading)">×{{ row.count }}</span>
        </template>
      </el-table-column>
      <el-table-column label="影响主机" min-width="180">
        <template #default="{ row }">
          <span v-for="h in row.hosts" :key="h.hostid"
            style="display:inline-block;margin:0 4px 2px 0;padding:0 6px;height:20px;line-height:20px;border-radius: 0;font-size:12px;background:var(--c-tag-bg);color:var(--c-text-sub)">{{ h.name }}</span>
        </template>
      </el-table-column>
      <el-table-column label="发生时间" width="160">
        <template #default="{ row }">
          <div style="font-family:'IBM Plex Mono',monospace;font-size:12px;color:var(--c-text-sub)">
            <div>{{ formatTs(row.firstClock) }}</div>
            <div v-if="row.lastClock !== row.firstClock" style="color:var(--c-text-muted)">~ {{ formatTs(row.lastClock) }}</div>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="确认" width="80" align="center">
        <template #default="{ row }">
          <span style="font-size:12px;font-weight:600;font-family:'IBM Plex Mono',Menlo,monospace" :style="{ color: row.acknowledgedCount === row.count ? 'var(--c-ok)' : row.acknowledgedCount > 0 ? 'var(--c-warning-text)' : 'var(--c-danger)' }">
            {{ row.acknowledgedCount }}/{{ row.count }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="AI" width="110" align="center">
        <template #default="{ row }">
          <el-popover placement="left" :width="340" trigger="manual" :visible="aiVisible[row.name]">
            <div style="font-size:12px;line-height:1.7;color:var(--c-text-sub);white-space:pre-wrap;word-break:break-all">
              <template v-if="zabbixAiCache[row.name]">
                <span v-if="!zabbixAiCache[row.name].error" class="ai-badge" style="margin-right:6px">AI</span>
                <AiSuggestionCard :suggestion="zabbixAiCache[row.name].suggestion"
                  :detail="zabbixAiCache[row.name].detail" variant="inline" />
                <div v-if="!aiCacheConfig.autoTrigger && isStale(row.name)" class="ai-stale-hint">⏰ 已过期 · 点击刷新</div>
              </template>
              <span v-else-if="aiLoading[row.name]" style="color:var(--c-text-muted)">AI 分析中…</span>
              <span v-else style="color:var(--c-text-muted)">点击「AI 分析」获取该问题的处理建议</span>
            </div>
            <div style="margin-top:10px;text-align:right">
              <el-button size="small" link @click="aiVisible[row.name] = false">关闭</el-button>
              <el-button v-if="zabbixAiCache[row.name]" size="small" link type="primary"
                :loading="aiLoading[row.name]" @click="runAi(row)">
                <el-icon><Refresh /></el-icon> 刷新</el-button>
              <el-button size="small" type="primary" plain :loading="aiLoading[row.name]"
                @click="runAi(row)">{{ zabbixAiCache[row.name] ? '重新分析' : 'AI 分析' }}</el-button>
            </div>
            <template #reference>
              <el-button size="small" type="primary" plain :loading="aiLoading[row.name]"
                @click="toggleAi(row)">AI 分析</el-button>
            </template>
          </el-popover>
        </template>
      </el-table-column>
    </el-table>

    <!-- 噪音折叠区 -->
    <div v-if="noiseFold && noisyAggregated.length" class="zbx-noise-fold" @click="noiseExpanded = !noiseExpanded">
      <el-icon class="zbx-noise-ico"><WarningFilled /></el-icon>
      <span>已折叠 {{ noisyAggregated.length }} 组疑似噪音</span>
      <span class="zbx-noise-toggle"><template v-if="noiseExpanded">收起<el-icon><ArrowUp /></el-icon></template><template v-else>展开<el-icon><ArrowDown /></el-icon></template></span>
    </div>
    <div v-if="noiseFold && noiseExpanded" class="zbx-noise-detail">
      <div v-for="g in noisyAggregated" :key="g.name" class="zbx-noise-item">
        <div class="zbx-noise-head">
          <span :class="['zbx-sev','zbx-sev-'+g.severity]">{{ g.severity_label }}</span>
          <span class="zbx-noise-name" :title="g.name">{{ g.name }}</span>
          <span style="font-size:12px;color:var(--c-text-muted);flex:none">×{{ g.count }}</span>
        </div>
        <div v-if="g.hosts && g.hosts.length" class="zbx-noise-hosts">
          <span v-for="h in g.hosts" :key="h.hostid" class="zbx-noise-host">{{ h.name }}</span>
        </div>
      </div>
    </div>

    <!-- AI 汇总抽屉 -->
    <el-drawer v-model="aiDrawerVisible" title="AI 分析汇总" size="46%" direction="rtl" append-to-body>
      <template #header>
        <div style="display:flex;align-items:center;gap:10px">
          <span style="font-weight: 600;font-size:16px">AI 分析汇总</span>
          <span style="font-size:12px;color:var(--c-text-muted)">已分析 {{ aiAnalyzedCount }} / {{ nonNoiseAggregated.length }} 组真实告警{{ noisyAggregated.length ? `（已忽略噪音 ${noisyAggregated.length} 组）` : '' }}</span>
          <el-button size="small" plain type="primary" :loading="aiAllLoading"
            style="margin-left:auto" @click="runAiAll({ staleOnly: true })">
            <el-icon><Refresh /></el-icon> 刷新过期</el-button>
        </div>
      </template>
      <div v-if="aggregatedProblems.length" style="display:flex;flex-direction:column;gap:12px">
        <div v-for="g in nonNoiseAggregated" :key="g.name"
          style="border:1px solid var(--c-border);border-radius: 0;padding:12px 14px;background:var(--c-card)">
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">
            <span :class="['zbx-sev','zbx-sev-'+g.severity]">{{ g.severity_label }}</span>
            <span style="font-size:14px;font-weight:600;color:var(--c-heading);flex:1;word-break:break-all">{{ g.name }}</span>
            <span style="font-size:12px;color:var(--c-text-muted)">×{{ g.count }}</span>
            <el-button v-if="zabbixAiCache[g.name]" size="small" link type="primary"
              :loading="aiLoading[g.name]" @click="runAi(g)">
              <el-icon><Refresh /></el-icon> 刷新</el-button>
            <el-button v-else size="small" link type="primary" :loading="aiLoading[g.name]"
              @click="runAi(g)"><el-icon><MagicStick /></el-icon> AI 分析</el-button>
          </div>
          <div v-if="g.hosts && g.hosts.length" style="font-size:12px;color:var(--c-text-muted);margin-bottom:8px">
            影响主机：{{ g.hosts.map((h: any) => h.name).join('、') }}
          </div>
          <div style="font-size:12px;line-height:1.7;color:var(--c-text-sub);white-space:pre-wrap;word-break:break-all">
            <template v-if="zabbixAiCache[g.name]">
              <span v-if="!zabbixAiCache[g.name].error" class="ai-badge" style="margin-right:6px">AI</span>
              <AiSuggestionCard :suggestion="zabbixAiCache[g.name].suggestion"
                :detail="zabbixAiCache[g.name].detail" variant="card" />
              <div v-if="!aiCacheConfig.autoTrigger && isStale(g.name)" class="ai-stale-hint">⏰ 已过期 · 点击刷新</div>
            </template>
            <span v-else style="color:var(--c-text-muted)">未分析 · 点右上角「AI 分析」按钮按需分析</span>
          </div>
        </div>
      </div>
      <div v-else style="color:var(--c-text-muted);font-size:13px;text-align:center;margin-top:40px">暂无问题数据，请先刷新</div>
      <template #footer>
        <el-button size="small" :loading="aiAllLoading" :disabled="aiAllLoading || !nonNoiseAggregated.length"
          @click="runAiAll">全部分析（真实告警）</el-button>
      </template>
    </el-drawer>

    <!-- 噪音规则弹窗 -->
    <el-dialog v-model="noiseCfgVisible" title="噪音规则配置" :width="'min(520px, 94vw)'" append-to-body>
      <div style="font-size:12px;color:var(--c-text-muted);line-height:1.6;margin-bottom:12px">
        告警名称包含以下任意<strong>子串</strong>即判定为「噪音」。
      </div>
      <div style="display:flex;gap:8px;margin-bottom:12px">
        <el-input v-model="noiseInput" placeholder="输入子串，回车添加" @keyup.enter="addNoiseRule" style="flex:1" />
        <el-button type="primary" @click="addNoiseRule">添加</el-button>
      </div>
      <div>
        <el-tag v-for="(r, i) in noiseRulesDraft" :key="i" closable @close="removeNoiseRule(i)"
          style="margin:0 6px 6px 0">{{ r }}</el-tag>
        <span v-if="!noiseRulesDraft.length" style="color:var(--c-text-muted);font-size:12px">暂无规则</span>
      </div>
      <template #footer>
        <el-button @click="noiseCfgVisible = false">取消</el-button>
        <el-button type="primary" :loading="noiseSaving" @click="saveNoiseRules">保存</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, Setting, MagicStick, Document } from '@element-plus/icons-vue'
import { reportAPI, noiseRuleAPI } from '@/api'
import { zabbixAiCache, aiCacheConfig, isStale } from '@/store/zabbixAiCache'
import AiSuggestionCard from '@/components/AiSuggestionCard.vue'
import { useTimeFormat } from '@/composables/useTimeFormat'

const { formatTs } = useTimeFormat()

// ─── 数据 ───
const problems = ref<any[]>([])
const problemsTotal = ref(0)
const problemsLoading = ref(false)
const selectedGroupIds = ref<number[]>([])
const problemGroups = ref<{ groupid: number; name: string; problem_count: number }[]>([])

const sevLabelMap: Record<number, string> = { 0: '未分类', 1: '信息', 2: '警告', 3: '一般严重', 4: '严重', 5: '灾难' }
function sevLabel(s: any) { return sevLabelMap[Number(s)] || '未知' }
function sevColor(s: any) {
  const n = Number(s)
  if (n >= 4) return 'var(--c-danger)'
  if (n >= 3) return 'var(--sev-high-fg)'
  if (n >= 2) return 'var(--c-warning-text)'
  return 'var(--c-ok)'
}

// ─── 噪音 ───
const NOISE_RULES_DEFAULT = ['虚拟机未运行', 'VMware Tools 未运行']
const noiseRules = ref<string[]>([])
function isNoise(name: string) {
  const rules = noiseRules.value.length ? noiseRules.value : NOISE_RULES_DEFAULT
  return rules.some((p) => (name || '').includes(p))
}
const noiseCfgVisible = ref(false)
const noiseInput = ref('')
const noiseRulesDraft = ref<string[]>([])
const noiseSaving = ref(false)
async function loadNoiseRules() {
  try {
    const r: any = await noiseRuleAPI.get()
    if (Array.isArray(r.rules)) noiseRules.value = r.rules
  } catch (e) { console.error('loadNoiseRules failed', e) }
}
function openNoiseConfig() { noiseRulesDraft.value = [...noiseRules.value]; noiseCfgVisible.value = true }
function addNoiseRule() {
  const v = noiseInput.value.trim()
  if (v && !noiseRulesDraft.value.includes(v)) noiseRulesDraft.value.push(v)
  noiseInput.value = ''
}
function removeNoiseRule(i: number) { noiseRulesDraft.value.splice(i, 1) }
async function saveNoiseRules() {
  noiseSaving.value = true
  try {
    const r: any = await noiseRuleAPI.put(noiseRulesDraft.value)
    noiseRules.value = Array.isArray(r.rules) ? r.rules : [...noiseRulesDraft.value]
    noiseCfgVisible.value = false
  } catch (e) { console.error('saveNoiseRules failed', e) }
  finally { noiseSaving.value = false }
}

// ─── 噪音折叠 ───
const noiseFold = ref(true)
const noiseExpanded = ref(false)

// ─── 聚合 ───
interface GroupHost { hostid: number; name: string }
interface GroupEvent { eventid: string; clock: number; acknowledged: boolean; hosts: any[] }
interface AggregatedGroup {
  name: string; severity: number; severity_label: string; count: number
  hosts: GroupHost[]
  events: GroupEvent[]
  firstClock: number; lastClock: number; acknowledgedCount: number; noise: boolean
}
// 聚合中间态：hosts 以 Map 按 hostid 去重，最终输出转为数组
interface GroupAccumulator extends Omit<AggregatedGroup, 'hosts' | 'noise'> {
  hosts: Map<number, GroupHost>
}
const aggregatedProblems = computed<AggregatedGroup[]>(() => {
  const groups: Record<string, GroupAccumulator> = {}
  for (const p of problems.value) {
    const key = p.name
    if (!groups[key]) groups[key] = {
      name: p.name, severity: Number(p.severity), severity_label: p.severity_label,
      count: 0, hosts: new Map(), events: [], firstClock: p.clock, lastClock: p.clock, acknowledgedCount: 0,
    }
    const g = groups[key]
    g.count += 1
    for (const h of (p.hosts || [])) { if (h && h.name) g.hosts.set(h.hostid, { hostid: h.hostid, name: h.name }) }
    g.events.push({ eventid: String(p.eventid), clock: p.clock, acknowledged: !!p.acknowledged, hosts: p.hosts || [] })
    if (p.clock < g.firstClock) g.firstClock = p.clock
    if (p.clock > g.lastClock) g.lastClock = p.clock
    if (p.acknowledged) g.acknowledgedCount += 1
  }
  return Object.values(groups)
    .map((g): AggregatedGroup => ({
      name: g.name, severity: g.severity, severity_label: g.severity_label, count: g.count,
      hosts: Array.from(g.hosts.values()),
      events: g.events.sort((a, b) => a.clock - b.clock),
      firstClock: g.firstClock, lastClock: g.lastClock,
      acknowledgedCount: g.acknowledgedCount, noise: isNoise(g.name),
    }))
    .sort((a, b) => a.noise !== b.noise ? (a.noise ? 1 : -1) : b.count - a.count)
})
const nonNoiseAggregated = computed(() => aggregatedProblems.value.filter((g) => !g.noise))
const noisyAggregated = computed(() => aggregatedProblems.value.filter((g) => g.noise))
const sevCounts = computed(() => {
  const src = noiseFold.value ? nonNoiseAggregated.value : aggregatedProblems.value
  const c: Record<number, number> = {}
  for (const g of src) c[g.severity] = (c[g.severity] || 0) + 1
  return c
})

// ─── 加载 ───
async function loadProblemGroups() {
  try {
    const r: any = await reportAPI.getZabbixProblemGroups()
    if (Array.isArray(r.items)) problemGroups.value = r.items
  } catch (e) { console.error('loadProblemGroups failed', e) }
}
async function loadProblems() {
  problemsLoading.value = true
  try {
    const data: any = await reportAPI.getZabbixProblems(
      selectedGroupIds.value.length ? selectedGroupIds.value : undefined, 100)
    problems.value = data.items || []
    problemsTotal.value = data.total || 0
    maybeAutoTrigger()
  } catch (e) { console.error('loadProblems failed', e) }
  finally { problemsLoading.value = false }
}

// ─── AI ───
const aiLoading = ref<Record<string, boolean>>({})
const aiVisible = ref<Record<string, boolean>>({})
const aiAllLoading = ref(false)
const aiAllDone = ref(0)
const aiAllTotal = ref(0)
const aiDrawerVisible = ref(false)
const aiAnalyzedCount = computed(() => nonNoiseAggregated.value.filter((g) => zabbixAiCache[g.name] && !zabbixAiCache[g.name].error).length)

function toggleAi(row: any) {
  const id = row.name
  aiVisible.value[id] = !aiVisible.value[id]
  if (aiVisible.value[id] && !zabbixAiCache[id] && !aiLoading.value[id]) runAi(row)
}

async function runAi(row: any) {
  const id = row.name
  if (aiLoading.value[id]) return
  aiLoading.value[id] = true
  try {
    const r: any = await reportAPI.analyzeZabbixProblem({
      name: row.name, severity_label: row.severity_label, hosts: row.hosts || [], count: row.count || 1,
    })
    cacheAiSuccess(id, r)
  } catch (e: any) { cacheAiError(id, e) }
  finally { aiLoading.value[id] = false }
}

async function runAiAll(opts?: { staleOnly?: boolean }) {
  const skippedNoise = noisyAggregated.value.length
  const todo = nonNoiseAggregated.value.filter((g) => {
    const id = g.name
    if (opts?.staleOnly) return isStale(id)
    return !zabbixAiCache[id] || !!zabbixAiCache[id].error
  })
  if (!todo.length) {
    if (opts?.staleOnly) ElMessage.info('真实告警中无过期的分析结果')
    else ElMessage.info(skippedNoise ? `所有真实告警均已分析（已跳过 ${skippedNoise} 组噪音）` : '所有问题均已分析')
    if (!opts?.staleOnly) aiDrawerVisible.value = true
    return
  }
  aiAllLoading.value = true; aiAllTotal.value = todo.length; aiAllDone.value = 0
  let failedCount = 0
  for (const g of todo) {
    const id = g.name; aiLoading.value[id] = true
    try {
      const r: any = await reportAPI.analyzeZabbixProblem({
        name: g.name, severity_label: g.severity_label, hosts: g.hosts || [], count: g.count || 1,
      })
      cacheAiSuccess(id, r)
    } catch (e: any) { cacheAiError(id, e); failedCount++ }
    finally { aiLoading.value[id] = false; aiAllDone.value++ }
  }
  aiAllLoading.value = false
  const noiseSuffix = skippedNoise ? `（已跳过 ${skippedNoise} 组噪音）` : ''
  if (failedCount) {
    ElMessage.warning(`AI 分析完成：成功 ${aiAllTotal.value - failedCount} 组，失败 ${failedCount} 组${noiseSuffix}`)
  } else {
    ElMessage.success(`已完成 ${aiAllTotal.value} 组真实告警的 AI 分析${noiseSuffix}`)
  }
  aiDrawerVisible.value = true
}

function cacheAiSuccess(id: string, r: any) {
  zabbixAiCache[id] = { suggestion: (r && r.suggestion) || 'AI 未返回有效建议', detail: (r && r.detail) || null, ts: Date.now() }
}
function cacheAiError(id: string, e: any) {
  const detail = e && e.response && e.response.data && e.response.data.detail
  zabbixAiCache[id] = { suggestion: (typeof detail === 'string' && detail) ? detail : 'AI 分析失败，请检查系统设置中的 AI 模型配置', detail: null, ts: Date.now(), error: true }
}

function maybeAutoTrigger() {
  if (!aiCacheConfig.autoTrigger) return
  for (const g of nonNoiseAggregated.value) {
    const id = g.name
    if (aiLoading.value[id]) continue
    if (isStale(id)) runAi(g)
  }
}
watch(() => aiCacheConfig.autoTrigger, (v) => { if (v) maybeAutoTrigger() })
watch(aiDrawerVisible, (v) => { if (v) maybeAutoTrigger() })

onMounted(() => { loadProblems(); loadNoiseRules(); loadProblemGroups() })
</script>

<style scoped>
.zbx-panel { border: 1px solid var(--c-border) !important; border-radius: 0 !important; }
.zbx-sev { display:inline-block;height:22px;line-height:20px;padding:0 8px;border-radius: 0;font-size:12px;font-weight:400;font-family:'IBM Plex Mono',Menlo,monospace;letter-spacing:0.32px }
.zbx-sev-0 { background:var(--c-soft-bg);color:var(--c-text-sub);border:1px solid var(--c-border) }
.zbx-sev-1 { background:var(--sev-info-bg);color:var(--sev-info-fg);border:1px solid var(--sev-info-bd) }
.zbx-sev-2 { background:var(--sev-warn-bg);color:var(--sev-warn-fg);border:1px solid var(--sev-warn-bd) }
.zbx-sev-3 { background:var(--sev-high-bg);color:var(--sev-high-fg);border:1px solid var(--sev-high-bd) }
.zbx-sev-4 { background:var(--sev-dis-bg);color:var(--sev-dis-fg);border:1px solid var(--sev-dis-bd) }
.zbx-sev-5 { background:var(--sev-crit-bg);color:var(--sev-crit-fg);border:1px solid var(--sev-crit-bd);font-weight: 600 }
.zbx-agg-hfbadge { display:inline-block;height:20px;line-height:20px;padding:0 6px;border-radius: 0;font-size:12px;font-weight:400;background:var(--c-danger-soft);color:var(--c-danger) }
.zbx-agg-noisebadge { display:inline-block;height:20px;line-height:20px;padding:0 6px;border-radius: 0;font-size:12px;font-weight:400;background:var(--c-tag-bg);color:var(--c-text-sub) }
:deep(.zbx-agg-row-noise) { opacity:0.6 }
.zbx-noise-fold { display:flex;align-items:center;gap:6px;margin:8px 0;padding:8px 12px;background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius: 0;font-size:12px;color:var(--c-text-sub);cursor:pointer }
.zbx-noise-fold:hover { background:var(--c-hover-bg) }
.zbx-noise-ico { font-size:14px;color:var(--c-warning-text) }
.zbx-noise-toggle { margin-left:auto;display:inline-flex;align-items:center;gap:4px;color:var(--c-blue-deep);font-weight:400 }
.zbx-noise-detail { margin-bottom:8px;padding:6px 10px;background:var(--c-soft-bg);border:1px dashed var(--c-border);border-radius: 0 }
.zbx-noise-item { padding:4px 0;font-size:12px;color:var(--c-text-sub);border-bottom:1px dashed var(--c-border) }
.zbx-noise-item:last-child { border-bottom:none }
.zbx-noise-head { display:flex;align-items:center;gap:6px }
.zbx-noise-name { flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap }
.zbx-noise-hosts { display:flex;flex-wrap:wrap;gap:4px;margin-top:4px }
.zbx-noise-host { font-size:12px;background:var(--c-card);color:var(--c-text-sub);padding:0 6px;height:20px;line-height:18px;border-radius: 0;border:1px solid var(--c-border) }
.ai-config-bar { display:flex;align-items:center;gap:16px;flex-wrap:wrap;margin:0 0 12px;padding:8px 12px;background:var(--c-purple-soft);border:1px solid var(--c-border);border-left:3px solid var(--c-purple);border-radius: 0;font-size:12px;color:var(--c-text-sub) }
.ai-config-title { font-weight: 600;color:var(--c-purple);font-size:12px }
.ai-config-item { display:inline-flex;align-items:center;gap:6px;cursor:pointer }
.ai-config-hint { margin-left:auto;font-size:12px;color:var(--c-text-muted) }
.ai-stale-hint { display:inline-block;margin-top:6px;height:24px;line-height:24px;padding:0 8px;border-radius: 0;font-size:12px;font-weight:400;color:var(--c-text);background:var(--c-warn-soft) }
.ai-badge { margin-right:6px;vertical-align:middle }
</style>
