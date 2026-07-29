<template>
  <div class="page-container">
    <h2 style="font-weight:700;font-size:16px;margin-bottom:14px">巡检报告</h2>

    <!-- 近期报告 KPI 卡片 (3列) -->
    <div v-if="recentCards.length" class="report-kpi-grid" style="display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:14px">
      <div
        v-for="(card, i) in recentCards"
        :key="i"
        class="report-kpi-card"
        @click="viewReport(card.id)"
        style="cursor:pointer"
      >
        <div class="score-ring">
          <svg class="score-ring-svg" viewBox="0 0 52 52">
            <circle class="score-ring-track" cx="26" cy="26" :r="RING_R" />
            <circle
              class="score-ring-prog"
              cx="26" cy="26" :r="RING_R"
              :stroke-dasharray="RING_C"
              :stroke-dashoffset="ringOffset(card.overall_score)"
              :style="{ stroke: ringColor(card.overall_score) }"
            />
          </svg>
          <span class="score-ring-num" :style="{ color: ringColor(card.overall_score) }">{{ card.overall_score == null ? '—' : card.overall_score }}</span>
        </div>
        <div style="flex:1;min-width:0">
          <div style="font-size:12px;font-weight:600;color:var(--c-heading);margin-bottom:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ card.template_name }}</div>
          <div style="font-size:10px;color:var(--c-text-muted);font-family:'JetBrains Mono',monospace;margin-bottom:6px">{{ formatDate(card.finished_at) }}</div>
          <div style="display:flex;gap:10px;font-size:10px">
            <span style="color:var(--c-text-sub)">{{ card.total_hosts || 0 }} 主机</span>
            <span :style="{color: ((card.warning_count||0)+(card.error_count||0)+(card.critical_count||0)+(card.total_issues||0)) ? 'var(--c-warning)' : 'var(--c-ok)',fontWeight:'600'}">{{ ((card.warning_count||0)+(card.error_count||0)+(card.critical_count||0)+(card.total_issues||0)) }} 问题</span>
            <span v-if="card.critical_count" style="color:var(--c-danger);font-weight:600">{{ card.critical_count }} 严重</span>
          </div>
        </div>
      </div>
    </div>

    <!-- 报告列表 -->
    <el-card class="report-table-card">
      <template #header>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <div style="display:flex;align-items:center;gap:12px">
            <span style="font-weight:700;font-size:13px">巡检报告列表</span>
            <el-button v-if="selectedIds.length" size="small" type="danger" @click="batchDelete" :loading="deleting" style="font-size:11px">
              <el-icon><Delete /></el-icon> 批量删除 ({{ selectedIds.length }})
            </el-button>
            <el-button v-if="selectedIds.length" size="small" type="primary" @click="batchExport" :loading="exporting" style="font-size:11px">
              <el-icon><Download /></el-icon> 批量导出 ({{ selectedIds.length }})
            </el-button>
          </div>
          <el-button size="small" @click="loadData">
            <el-icon><Refresh /></el-icon> 刷新
          </el-button>
        </div>
      </template>
      <el-table :data="allTasks" v-loading="loading" style="width:100%" @selection-change="(rows) => selectedIds = rows.map(r => r._id || r.id)">
        <el-table-column type="selection" width="42" />
        <el-table-column prop="template_name" label="任务名称" min-width="160">
          <template #default="{ row }">
            <span style="font-weight:500">{{ row.template_name }}</span>
          </template>
        </el-table-column>
        <el-table-column label="类型" width="80" align="center">
          <template #default="{ row }">
            <span :class="['src-tag','src-'+row._type]">{{ {daily:'日报',weekly:'周报',monthly:'月报',manual:'手动'}[row._type] }}</span>
          </template>
        </el-table-column>
        <el-table-column label="巡检时间" width="170">
          <template #default="{ row }">
            <span style="font-family:'JetBrains Mono',monospace;font-size:12px;color:var(--c-text-sub)">
              {{ row._isPeriodic ? (formatDate(row._time) + ' ~ ' + formatDate(row.date_end)) : formatDate(row._time) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="健康评分" width="140">
          <template #default="{ row }">
            <div style="display:flex;align-items:center;gap:8px">
              <div style="flex:1;height:5px;background:var(--c-tag-bg);border-radius:3px;overflow:hidden">
                <div :style="{width:(row.overall_score||0)+'%',height:'100%',background:scoreBarColor(row.overall_score),borderRadius:'3px'}"/>
              </div>
              <span :style="{color:scoreBarColor(row.overall_score),fontWeight:'700',fontSize:'12px',fontFamily:'JetBrains Mono,monospace'}">{{ row.overall_score ?? '—' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="巡检主机" width="90" align="center">
          <template #default="{ row }">
            <span style="font-family:'JetBrains Mono',monospace;font-size:12px;color:var(--c-text-sub)">{{ row.total_hosts || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="发现问题" width="90" align="center">
          <template #default="{ row }">
            <span :style="{color:(row.warning_count||0)+(row.error_count||0)+(row.critical_count||0)+(row.total_issues||0)?'var(--c-warning)':'var(--c-ok)',fontFamily:'JetBrains Mono,monospace',fontSize:'12px',fontWeight:'600'}">{{ (row.warning_count||0)+(row.error_count||0)+(row.critical_count||0)+(row.total_issues||0) || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="严重问题" width="90" align="center">
          <template #default="{ row }">
            <span :style="{color:row.critical_count?'var(--c-danger)':'var(--c-text-muted)',fontFamily:'JetBrains Mono,monospace',fontSize:'12px',fontWeight:'600'}">{{ row.critical_count || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="120" fixed="right">
          <template #default="{ row }">
            <div style="display:flex;gap:4px;align-items:center">
              <el-button size="small" @click="viewReport(row)" style="font-size:11px">查看</el-button>
              <el-dropdown trigger="click" @command="(cmd) => handleExport(row, cmd)">
                <el-button size="small" style="font-size:11px">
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
              <el-popconfirm title="确定删除此报告？" @confirm="deleteTask(row)">
                <template #reference>
                  <el-button size="small" type="danger" style="font-size:11px" :loading="row._deleting">
                    <el-icon><Delete /></el-icon>
                  </el-button>
                </template>
              </el-popconfirm>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- Zabbix 当前问题（只读实时面板，直接取自 Zabbix 活跃告警，与巡检采集解耦） -->
    <el-card class="report-table-card" style="margin-top:14px;margin-bottom:14px">
      <template #header>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <div style="display:flex;align-items:center;gap:12px">
            <span style="font-weight:700;font-size:13px">Zabbix 当前问题</span>
            <span style="font-size:11px;color:var(--c-text-muted)">实时只读 · 直接取自 Zabbix 活跃告警</span>
          </div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <el-select
              v-model="selectedGroupIds"
              size="small"
              multiple
              collapse-tags
              collapse-tags-tooltip
              filterable
              clearable
              placeholder="选择主机组(空=全局)"
              style="width:280px;max-width:48vw"
              @change="loadProblems"
            >
              <el-option
                v-for="g in problemGroups"
                :key="g.groupid"
                :label="`${g.name} (${g.problem_count})`"
                :value="g.groupid"
              />
            </el-select>
            <el-button size="small" :loading="problemsLoading" @click="loadProblems">
              <el-icon><Refresh /></el-icon> 刷新
            </el-button>
            <el-switch v-model="noiseFold" size="small" inline-prompt active-text="折叠噪音" inactive-text="全显" style="margin-left:2px" />
            <el-button size="small" @click="openNoiseConfig">
              <el-icon><Setting /></el-icon> 规则
            </el-button>
            <el-button size="small" type="primary" plain :loading="aiAllLoading" :disabled="aiAllLoading || !nonNoiseProblems.length" title="仅对未被识别为噪音的真实告警做 AI 分析；个别噪音如需分析，可在对应行点「AI 分析」按需处理" @click="runAiAll" style="margin-left:2px">
              <el-icon><MagicStick /></el-icon> 全部分析（真实告警）
            </el-button>
            <el-button size="small" plain @click="aiDrawerVisible = true">
              <el-icon><Document /></el-icon> 查看汇总
            </el-button>
            <span v-if="aiAllLoading" style="font-size:11px;color:var(--c-purple)">分析中 {{ aiAllDone }}/{{ aiAllTotal }}</span>
          </div>
        </div>
      </template>

      <!-- P5：AI 缓存策略可配置条 -->
      <div class="ai-config-bar">
        <span class="ai-config-title">缓存策略</span>
        <label class="ai-config-item">
          <el-switch v-model="aiCacheConfig.autoTrigger" size="small" />
          <span>自动分析</span>
        </label>
        <label class="ai-config-item">
          <span>有效期</span>
          <el-select v-model.number="aiCacheConfig.ttlMinutes" size="small" style="width:92px">
            <el-option :value="5" label="5 分钟" />
            <el-option :value="10" label="10 分钟" />
            <el-option :value="30" label="30 分钟" />
            <el-option :value="60" label="60 分钟" />
          </el-select>
        </label>
        <label class="ai-config-item">
          <el-switch v-model="aiCacheConfig.persist" size="small" />
          <span>跨刷新保留</span>
        </label>
        <span class="ai-config-hint">AI 分析结果与过期时间可被配置</span>
      </div>

      <div v-if="problems.length" style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px;font-size:11px">
        <span>共 <b>{{ problemsTotal }}</b> 条活跃问题：</span>
        <span v-for="(cnt, k) in sevCounts" :key="k" :style="{color: sevColor(k), fontWeight:'600'}">
          {{ sevLabel(k) }} {{ cnt }}
        </span>
        <span v-if="noiseFold && noisyProblems.length" style="color:var(--c-text-muted)">· 已折叠 {{ noisyProblems.length }} 条疑似噪音</span>
      </div>
      <!-- 聚合概览：按问题名 group by，高频置顶 -->
      <div v-if="aggregatedProblems.length" class="zbx-agg">
        <div class="zbx-agg-title">聚合概览（按问题名 · 高频置顶）</div>
        <div v-for="(g, i) in aggregatedProblems" :key="g.name" :class="['zbx-agg-row', { 'zbx-agg-hf': g.count >= 3, 'zbx-agg-noise': g.noise && noiseFold }]">
          <span class="zbx-agg-rank">{{ i + 1 }}</span>
          <span :class="['zbx-sev','zbx-sev-'+g.severity]">{{ sevLabel(g.severity) }}</span>
          <span class="zbx-agg-name" :title="g.name">{{ g.name }}</span>
          <span class="zbx-agg-cnt">×{{ g.count }}</span>
          <span v-if="g.count >= 3" class="zbx-agg-hfbadge">高频</span>
          <span v-if="g.noise" class="zbx-agg-noisebadge">噪音</span>
          <span class="zbx-agg-host">{{ g.hostCount }} 台主机</span>
        </div>
      </div>
      <!-- 折叠的疑似噪音（降权，默认收起） -->
      <div v-if="noiseFold && noisyProblems.length" class="zbx-noise-fold" @click="noiseExpanded = !noiseExpanded">
        <span class="zbx-noise-ico">⚠️</span>
        <span>已折叠 {{ noisyProblems.length }} 条疑似噪音（规则可在「规则」中配置）</span>
        <span class="zbx-noise-toggle">{{ noiseExpanded ? '收起 ▲' : '展开 ▼' }}</span>
      </div>
      <div v-if="noiseFold && noiseExpanded" class="zbx-noise-detail">
        <div v-for="p in noisyProblems" :key="p.eventid" class="zbx-noise-item">
          <span :class="['zbx-sev','zbx-sev-'+p.severity]">{{ p.severity_label }}</span>
          <span class="zbx-noise-name" :title="p.name">{{ p.name }}</span>
          <span v-for="h in p.hosts" :key="h.hostid" class="zbx-noise-host">{{ h.name }}</span>
        </div>
      </div>
      <el-table :data="visibleProblems" v-loading="problemsLoading" style="width:100%" empty-text="当前无活跃问题">
        <el-table-column label="级别" width="110">
          <template #default="{ row }">
            <span :class="['zbx-sev','zbx-sev-'+row.severity]">{{ row.severity_label }}</span>
          </template>
        </el-table-column>
        <el-table-column label="问题描述" min-width="260">
          <template #default="{ row }"><span style="font-size:12px">{{ row.name }}</span></template>
        </el-table-column>
        <el-table-column label="影响主机" min-width="160">
          <template #default="{ row }">
            <span v-for="h in row.hosts" :key="h.hostid" style="display:inline-block;margin:0 4px 2px 0;padding:1px 6px;border-radius:4px;font-size:10px;background:var(--c-tag-bg);color:var(--c-text-sub)">{{ h.name }}</span>
          </template>
        </el-table-column>
        <el-table-column label="发生时间" width="150">
          <template #default="{ row }"><span style="font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--c-text-sub)">{{ formatTs(row.clock) }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="90" align="center">
          <template #default="{ row }">
            <span v-if="row.acknowledged" style="color:var(--c-ok);font-size:11px;font-weight:600">已确认</span>
            <span v-else style="color:var(--c-danger);font-size:11px;font-weight:600">未确认</span>
          </template>
        </el-table-column>
        <el-table-column label="AI" width="110" align="center">
          <template #default="{ row }">
            <el-popover
              placement="left"
              :width="340"
              trigger="manual"
              :visible="aiVisible[String(row.eventid)]"
            >
              <div style="font-size:12px;line-height:1.7;color:var(--c-text-sub);white-space:pre-wrap;word-break:break-all">
                <template v-if="zabbixAiCache[String(row.eventid)]">
                  <span class="ai-badge" style="margin-right:6px">AI</span>
                  <AiSuggestionCard
                    :suggestion="zabbixAiCache[String(row.eventid)].suggestion"
                    :detail="zabbixAiCache[String(row.eventid)].detail"
                    variant="inline"
                  />
                  <div v-if="!aiCacheConfig.autoTrigger && isStale(String(row.eventid))" class="ai-stale-hint">⏰ 已过期 · 点击刷新</div>
                </template>
                <span v-else-if="aiLoading[String(row.eventid)]" style="color:var(--c-text-muted)">AI 分析中…</span>
                <span v-else style="color:var(--c-text-muted)">点击「AI 分析」获取该问题的处理建议</span>
              </div>
              <div style="margin-top:10px;text-align:right">
                <el-button size="small" link @click="aiVisible[String(row.eventid)] = false">关闭</el-button>
                <el-button
                  v-if="zabbixAiCache[String(row.eventid)]"
                  size="small" link type="primary"
                  :loading="aiLoading[String(row.eventid)]"
                  title="忽略缓存过期，重新分析"
                  @click="runAi(row, { force: true })"
                ><el-icon><Refresh /></el-icon> 刷新</el-button>
                <el-button
                  size="small" type="primary" plain
                  :loading="aiLoading[String(row.eventid)]"
                  @click="runAi(row)"
                >{{ zabbixAiCache[String(row.eventid)] ? '重新分析' : 'AI 分析' }}</el-button>
              </div>
              <template #reference>
                <el-button
                  size="small" type="primary" plain
                  :loading="aiLoading[String(row.eventid)]"
                  @click="toggleAi(row)"
                >AI 分析</el-button>
              </template>
            </el-popover>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- Zabbix 当前问题 · AI 分析汇总抽屉：列出每条问题的 AI 建议（来自会话缓存 zabbixAiCache） -->
    <el-drawer v-model="aiDrawerVisible" title="AI 分析汇总" size="46%" direction="rtl" append-to-body>
      <template #header>
        <div style="display:flex;align-items:center;gap:10px">
          <span style="font-weight:700;font-size:14px">AI 分析汇总</span>
          <span style="font-size:12px;color:var(--c-text-muted)">已分析 {{ aiAnalyzedCount }} / {{ nonNoiseProblems.length }} 条真实告警{{ noisyProblems.length ? `（已忽略噪音 ${noisyProblems.length} 条）` : '' }}</span>
          <el-button
            size="small" plain type="primary"
            :loading="aiAllLoading"
            title="仅重新分析已过期的条目"
            style="margin-left:auto"
            @click="runAiAll({ staleOnly: true })"
          ><el-icon><Refresh /></el-icon> 刷新过期</el-button>
        </div>
      </template>
      <div v-if="problems.length" style="display:flex;flex-direction:column;gap:12px">
        <div
          v-for="p in problems" :key="p.eventid"
          style="border:1px solid var(--c-border);border-radius:8px;padding:12px 14px;background:var(--c-card)"
        >
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">
            <span :class="['zbx-sev','zbx-sev-'+p.severity]">{{ p.severity_label }}</span>
            <span style="font-size:13px;font-weight:600;color:var(--c-heading);flex:1;word-break:break-all">{{ p.name }}</span>
            <el-button
              v-if="zabbixAiCache[String(p.eventid)]"
              size="small" link type="primary"
              :loading="aiLoading[String(p.eventid)]"
              title="忽略缓存过期，重新分析"
              @click="runAi(p, { force: true })"
            ><el-icon><Refresh /></el-icon> 刷新</el-button>
            <el-button
              v-else
              size="small" link type="primary"
              :loading="aiLoading[String(p.eventid)]"
              title="对该告警做 AI 分析（按需）"
              @click="runAi(p)"
            ><el-icon><MagicStick /></el-icon> AI 分析</el-button>
          </div>
          <div v-if="p.hosts && p.hosts.length" style="font-size:11px;color:var(--c-text-muted);margin-bottom:8px">
            影响主机：{{ p.hosts.map((h:any)=>h.name).join('、') }}
          </div>
          <div style="font-size:12px;line-height:1.7;color:var(--c-text-sub);white-space:pre-wrap;word-break:break-all">
            <template v-if="zabbixAiCache[String(p.eventid)]">
              <span class="ai-badge" style="margin-right:6px">AI</span>
              <AiSuggestionCard
                :suggestion="zabbixAiCache[String(p.eventid)].suggestion"
                :detail="zabbixAiCache[String(p.eventid)].detail"
                variant="card"
              />
              <div v-if="!aiCacheConfig.autoTrigger && isStale(String(p.eventid))" class="ai-stale-hint">⏰ 已过期 · 点击刷新</div>
            </template>
            <span v-else style="color:var(--c-text-muted)">未分析 · 点右上角「AI 分析」按钮按需分析</span>
          </div>
        </div>
      </div>
      <div v-else style="color:var(--c-text-muted);font-size:13px;text-align:center;margin-top:40px">暂无问题数据，请先刷新</div>
      <template #footer>
        <div style="display:flex;justify-content:flex-end;gap:8px">
          <el-button size="small" :loading="aiAllLoading" :disabled="aiAllLoading || !nonNoiseProblems.length" @click="runAiAll">全部分析（真实告警）</el-button>
        </div>
      </template>
    </el-drawer>

    <!-- Zabbix 噪音规则配置弹窗 -->
    <el-dialog v-model="noiseCfgVisible" title="噪音规则配置" width="520px" append-to-body>
      <div style="font-size:12px;color:var(--c-text-muted);line-height:1.6;margin-bottom:12px">
        告警名称包含以下任意<strong>子串</strong>即判定为「噪音」（可折叠/降权）。例如「虚拟机未运行」通常对应测试/POC 机故意关机。
      </div>
      <div style="display:flex;gap:8px;margin-bottom:12px">
        <el-input v-model="noiseInput" placeholder="输入子串，回车添加" @keyup.enter="addNoiseRule" style="flex:1" />
        <el-button type="primary" @click="addNoiseRule">添加</el-button>
      </div>
      <div>
        <el-tag
          v-for="(r, i) in noiseRulesDraft" :key="i"
          closable @close="removeNoiseRule(i)"
          style="margin:0 6px 6px 0"
        >{{ r }}</el-tag>
        <span v-if="!noiseRulesDraft.length" style="color:var(--c-text-muted);font-size:12px">暂无规则（所有告警均按真实告警展示）</span>
      </div>
      <template #footer>
        <el-button @click="noiseCfgVisible = false">取消</el-button>
        <el-button type="primary" :loading="noiseSaving" @click="saveNoiseRules">保存</el-button>
      </template>
    </el-dialog>

    <!-- 近期巡检发现问题详情 -->
    <el-card v-if="recentIssues.length" class="report-table-card" style="margin-top:14px">
      <template #header>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <span style="font-weight:700;font-size:13px">近期巡检发现问题详情</span>
          <div style="display:flex;gap:6px">
            <span :class="['filter-chip', { active: issueFilter === '' }]" @click="issueFilter = ''">全部</span>
            <span :class="['filter-chip', 'chip-critical', { active: issueFilter === 'critical' }]" @click="issueFilter = issueFilter === 'critical' ? '' : 'critical'">严重</span>
            <span :class="['filter-chip', 'chip-error', { active: issueFilter === 'error' }]" @click="issueFilter = issueFilter === 'error' ? '' : 'error'">错误</span>
            <span :class="['filter-chip', 'chip-warning', { active: issueFilter === 'warning' }]" @click="issueFilter = issueFilter === 'warning' ? '' : 'warning'">警告</span>
          </div>
        </div>
      </template>
      <el-table :data="filteredIssues" style="width:100%">
        <el-table-column label="级别" width="80">
          <template #default="{ row }">
            <span :class="['issue-level', 'level-' + row.severity]">{{ row.severity_label }}</span>
          </template>
        </el-table-column>
        <el-table-column label="问题描述" min-width="240">
          <template #default="{ row }">{{ row.description }}</template>
        </el-table-column>
        <el-table-column prop="host_name" label="影响主机" width="140" />
        <el-table-column prop="task_name" label="来源任务" width="160">
          <template #default="{ row }">
            <el-button link size="small" @click="viewReport(row.task_id)" style="font-size:12px">{{ row.task_name }}</el-button>
          </template>
        </el-table-column>
        <el-table-column label="告警次数" width="92" align="center">
          <template #default="{ row }">
            <span v-if="row.alert_count >= 3" style="display:inline-block;margin-right:4px;padding:1px 6px;border-radius:4px;font-size:10px;font-weight:600;background:var(--sev-dis-bg);color:var(--c-danger);border:1px solid var(--sev-dis-bd)">高频</span>
            <span :style="{color:row.alert_count>1?'var(--c-danger)':'var(--c-text-sub)',fontWeight:'600',fontFamily:'JetBrains Mono,monospace'}">{{ row.alert_count }}</span>
          </template>
        </el-table-column>
        <el-table-column label="处理建议" min-width="260">
          <template #default="{ row }">
            <div>
              <span style="font-size:12px;color:var(--c-text-sub)">{{ row.suggestion }}</span>
              <span v-if="row.suggestion_source === 'ai'" class="ai-tag">AI建议</span>
              <span v-else-if="row.suggestion_source === 'template'" class="ai-tag ai-tag-tpl">模板</span>
            </div>
            <div v-if="row.source !== 'zabbix'" class="ai-suggest-line">
              <template v-if="row.ai_suggestion">
                <span class="ai-badge">AI</span>
                <span class="ai-suggest-text">{{ row.ai_suggestion }}</span>
              </template>
              <span v-else class="ai-suggest-empty">AI 暂不可用</span>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { previewWithAuth, downloadWithAuth } from '@/utils/download'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowDown, Delete, Download, Refresh, Setting, MagicStick, Document } from '@element-plus/icons-vue'
import http from '@/api/http'
import { reportAPI, noiseRuleAPI } from '@/api'
import { zabbixAiCache, aiCacheConfig, isStale } from '@/store/zabbixAiCache'
import AiSuggestionCard from '@/components/AiSuggestionCard.vue'

const allTasks = ref<any[]>([])
const recentIssues = ref<any[]>([])
const loading = ref(false)
const issueFilter = ref('')
const selectedIds = ref<number[]>([])
const deleting = ref(false)
const exporting = ref(false)

// Zabbix 当前问题只读面板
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
  if (n >= 2) return 'var(--c-warning)'
  return 'var(--c-ok)'
}
// 噪音识别：规则来自后端配置（子串匹配），默认兜底为常见测试机噪音
const NOISE_RULES_DEFAULT = ['虚拟机未运行', 'VMware Tools 未运行']
const noiseRules = ref<string[]>([])
function isNoise(name: string) {
  const rules = noiseRules.value.length ? noiseRules.value : NOISE_RULES_DEFAULT
  return rules.some((p) => (name || '').includes(p))
}
// 噪音规则配置弹窗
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
function openNoiseConfig() {
  noiseRulesDraft.value = [...noiseRules.value]
  noiseCfgVisible.value = true
}
function addNoiseRule() {
  const v = noiseInput.value.trim()
  if (v && !noiseRulesDraft.value.includes(v)) noiseRulesDraft.value.push(v)
  noiseInput.value = ''
}
function removeNoiseRule(i: number) {
  noiseRulesDraft.value.splice(i, 1)
}
async function saveNoiseRules() {
  noiseSaving.value = true
  try {
    const r: any = await noiseRuleAPI.put(noiseRulesDraft.value)
    noiseRules.value = Array.isArray(r.rules) ? r.rules : [...noiseRulesDraft.value]
    noiseCfgVisible.value = false
  } catch (e) { console.error('saveNoiseRules failed', e) }
  finally { noiseSaving.value = false }
}
// 噪音折叠/降权开关（默认开启，避免 24 连发「虚拟机未运行」淹没真实告警）
const noiseFold = ref(true)
const noiseExpanded = ref(false)
const visibleProblems = computed(() =>
  noiseFold.value ? problems.value.filter((p) => !isNoise(p.name)) : problems.value
)
const noisyProblems = computed(() => problems.value.filter((p) => isNoise(p.name)))
// 非噪音（真实）告警：批量「全部分析」仅作用于此集合，避免把噪音（如「虚拟机未运行」）
// 也送进 AI 浪费额度；个别噪音如需分析，仍可逐条点「AI 分析」按钮按需处理。
const nonNoiseProblems = computed(() => problems.value.filter((p) => !isNoise(p.name)))
const sevCounts = computed(() => {
  const src = noiseFold.value ? visibleProblems.value : problems.value
  const c: Record<number, number> = {}
  for (const p of src) c[p.severity] = (c[p.severity] || 0) + 1
  return c
})
// 聚合概览：按问题名 group by，统计出现次数 + 受影响主机数（主机名并集），高频置顶；噪音降权置底
const aggregatedProblems = computed(() => {
  const groups: Record<string, { name: string; severity: number; count: number; hosts: Set<string> }> = {}
  for (const p of problems.value) {
    const key = p.name
    if (!groups[key]) groups[key] = { name: p.name, severity: Number(p.severity), count: 0, hosts: new Set<string>() }
    groups[key].count += 1
    for (const h of (p.hosts || [])) { if (h && h.name) groups[key].hosts.add(h.name) }
  }
  return Object.values(groups)
    .map((g) => ({ name: g.name, severity: g.severity, count: g.count, hostCount: g.hosts.size, noise: isNoise(g.name) }))
    .sort((a, b) => {
      if (a.noise !== b.noise) return a.noise ? 1 : -1
      return b.count - a.count
    })
})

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
      selectedGroupIds.value.length ? selectedGroupIds.value : undefined,
      100,
    )
    problems.value = data.items || []
    problemsTotal.value = data.total || 0
    maybeAutoTrigger()
  } catch (e) { console.error('loadProblems failed', e) }
  finally { problemsLoading.value = false }
}

// Zabbix 当前问题：按需 AI 分析（点击「AI 分析」按钮才触发，惰性调用，不开页/不点不耗 AI 额度）
// 已分析的建议写入模块级 zabbixAiCache，跨路由切换/组件重建仍保留（会话内不重算）
const aiLoading = ref<Record<string, boolean>>({})
const aiVisible = ref<Record<string, boolean>>({})
// 「全部分析」批量进度
const aiAllLoading = ref(false)
const aiAllDone = ref(0)
const aiAllTotal = ref(0)
const aiDrawerVisible = ref(false)
const aiAnalyzedCount = computed(() => nonNoiseProblems.value.filter((p: any) => zabbixAiCache[String(p.eventid)]).length)

function toggleAi(row: any) {
  const id = String(row.eventid)
  aiVisible.value[id] = !aiVisible.value[id]
  // 首次展开且尚未分析过 → 自动触发一次 AI（仍属「点击才触发」范畴）
  if (aiVisible.value[id] && !zabbixAiCache[id] && !aiLoading.value[id]) {
    runAi(row)
  }
}
// 单条 AI 分析：写入会话缓存并打上 ts 时间戳（供 TTL 判定）。
// 默认始终重新计算（保持 P4「手动点击即重算」语义）；opts.force 预留给刷新按钮语义标注。
// 并发守卫：同一 key 正在分析时直接返回，避免重复触发。
async function runAi(row: any, opts?: { force?: boolean }) {
  void opts
  const id = String(row.eventid)
  if (aiLoading.value[id]) return
  aiLoading.value[id] = true
  try {
    const r: any = await reportAPI.analyzeZabbixProblem({
      eventid: row.eventid,
      name: row.name,
      severity_label: row.severity_label,
      hosts: row.hosts || [],
    })
    cacheAiSuccess(id, r)
  } catch (e: any) {
    cacheAiError(id, e)
  } finally {
    aiLoading.value[id] = false
  }
}

// 「全部分析」：仅对「非噪音」的告警逐条调 AI（噪音按规则识别，不送 AI，避免浪费额度）。
// 仍走惰性单条端点，不新增后端接口，带进度。如需分析个别噪音，可在列表逐条点「AI 分析」按需处理。
// opts.staleOnly=true 时仅重新分析已过期条目（供抽屉「刷新过期」使用）。
async function runAiAll(opts?: { staleOnly?: boolean }) {
  const skippedNoise = problems.value.length - nonNoiseProblems.value.length
  const todo = nonNoiseProblems.value.filter((p: any) => {
    const id = String(p.eventid)
    if (opts?.staleOnly) return isStale(id)
    return !zabbixAiCache[id]
  })
  if (!todo.length) {
    if (opts?.staleOnly) {
      ElMessage.info('真实告警中无过期的分析结果')
    } else {
      ElMessage.info(skippedNoise ? `所有真实告警均已分析（已跳过 ${skippedNoise} 条噪音）` : '所有问题均已分析')
    }
    if (!opts?.staleOnly) aiDrawerVisible.value = true
    return
  }
  aiAllLoading.value = true
  aiAllTotal.value = todo.length
  aiAllDone.value = 0
  for (const p of todo) {
    const id = String(p.eventid)
    aiLoading.value[id] = true
    try {
      const r: any = await reportAPI.analyzeZabbixProblem({
        eventid: p.eventid,
        name: p.name,
        severity_label: p.severity_label,
        hosts: p.hosts || [],
      })
      cacheAiSuccess(id, r)
    } catch (e: any) {
      cacheAiError(id, e)
    } finally {
      aiLoading.value[id] = false
      aiAllDone.value++
    }
  }
  aiAllLoading.value = false
  const msg = `已完成 ${aiAllTotal.value} 条真实告警的 AI 分析`
  ElMessage.success(skippedNoise ? `${msg}（已跳过 ${skippedNoise} 条噪音）` : msg)
  aiDrawerVisible.value = true
}

// 成功/失败结果统一写入缓存并打 ts（保证 TTL 时间戳一致，detail 缺失时置 null 保持 P4 契约）
function cacheAiSuccess(id: string, r: any) {
  zabbixAiCache[id] = {
    suggestion: (r && r.suggestion) || 'AI 未返回有效建议',
    detail: (r && r.detail) || null,
    ts: Date.now(),
  }
}
function cacheAiError(id: string, e: any) {
  const detail = e && e.response && e.response.data && e.response.data.detail
  zabbixAiCache[id] = {
    suggestion: (typeof detail === 'string' && detail) ? detail : 'AI 分析失败，请检查系统设置中的 AI 模型配置',
    detail: null,
    ts: Date.now(),
  }
}

// 自动触发门控：autoTrigger 开启时，对每个「已过期」的【真实（非噪音）】告警 fire-and-forget 触发 AI。
// 噪音（如「虚拟机未运行」）不自动送 AI，避免浪费额度；如需分析个别噪音，可逐条点「AI 分析」按需处理。
// 默认 autoTrigger=false → 完全不自动调接口（与 P4 手动行为兼容）；并发守卫避免重复触发。
function maybeAutoTrigger() {
  if (!aiCacheConfig.autoTrigger) return
  for (const p of nonNoiseProblems.value) {
    const id = String(p.eventid)
    if (aiLoading.value[id]) continue
    if (isStale(id)) runAi(p)
  }
}
// 触发时机：自动分析开关被打开 / 打开抽屉（仅当开启时生效）
watch(() => aiCacheConfig.autoTrigger, (v) => { if (v) maybeAutoTrigger() })
watch(aiDrawerVisible, (v) => { if (v) maybeAutoTrigger() })

function formatTs(ts?: number) {
  if (!ts) return ''
  const d = new Date(ts * 1000)
  const p = (n: number) => n.toString().padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

const recentCards = computed(() => allTasks.value.slice(0, 3).map((t: any) => ({
  ...t,
  issues: (t.warning_count||0)+(t.error_count||0)+(t.critical_count||0)+(t.total_issues||0)
})))

const filteredIssues = computed(() =>
  issueFilter.value ? recentIssues.value.filter((i:any) => i.severity === issueFilter.value) : recentIssues.value
)

async function loadData() {
  loading.value = true
  try {
    const [inspections, periodic] = await Promise.all([
      http.get('/inspections/tasks?limit=15'),
      http.get('/periodic-reports/tasks?limit=10'),
    ])
    const inspectionRows = (inspections || []).map((t: any) => ({
      ...t, _type: t.trigger_type ? (t.trigger_type.startsWith('scheduled_') ? t.trigger_type.slice(10) : 'manual') : 'manual',
      _time: t.started_at, _id: t.id, _isPeriodic: false,
    }))
    const periodicRows = (periodic || []).map((t: any) => ({
      template_name: {daily:'日报',weekly:'周报',monthly:'月报'}[t.period_type] || t.period_type,
      overall_score: t.avg_score, total_hosts: t.total_hosts,
      total_checks: t.total_tasks,
      healthy_count: Math.max(0,(t.total_checks||0)-(t.total_issues||0)),
      warning_count: t.total_issues||0, error_count: 0, critical_count: 0,
      total_issues: t.total_issues||0,
      _type: t.period_type, _time: t.date_start, _id: t.id, _isPeriodic: true,
      period_type: t.period_type, date_end: t.date_end, created_at: t.created_at,
    }))
    allTasks.value = [...inspectionRows, ...periodicRows].sort((a,b) =>
      new Date(b._time||b.created_at||0).getTime() - new Date(a._time||a.created_at||0).getTime()
    )
    // 近期问题
    recentIssues.value = await http.get('/reports/recent-issues?limit=30')
  } catch (e) {
    console.error('Failed to load reports:', e)
  } finally { loading.value = false }
}

function formatDate(t?: string) {
  if (!t) return ''
  const d = new Date(t)
  return (d.getMonth()+1).toString().padStart(2,'0')+'-'+d.getDate().toString().padStart(2,'0')+' '+d.getHours().toString().padStart(2,'0')+':'+d.getMinutes().toString().padStart(2,'0')
}

function scoreBarColor(v: any) {
  const n = Number(v) || 0
  if (n >= 90) return 'var(--c-ok)'
  if (n >= 70) return 'var(--c-warning)'
  return 'var(--c-danger)'
}

// 卡片分数圆环（3 档：≥90 绿 / ≥70 黄 / <70 红，与 scoreBarColor 一致）
const RING_R = 22
const RING_C = 2 * Math.PI * RING_R
function ringOffset(v: any) {
  const n = Math.min(100, Math.max(0, Number(v) || 0))
  return RING_C * (1 - n / 100)
}
function ringColor(v: any) {
  const n = Number(v) || 0
  if (n >= 90) return 'var(--c-ok)'
  if (n >= 70) return 'var(--c-warning)'
  return 'var(--c-danger)'
}

function viewReport(row: any) {
  const token = localStorage.getItem('patrol_token')||''
  if (row._isPeriodic)
    previewWithAuth('/reports/periodic/'+row._id+'?fmt=html&period='+(row.period_type||'daily'), token)
  else
    previewWithAuth('/reports/export/'+row._id+'?fmt=html', token)
}

function handleExport(row: any, fmt: string) {
  const token = localStorage.getItem('patrol_token')||''
  const path = row._isPeriodic
    ? '/reports/periodic/'+row._id+'?fmt='+fmt+'&period='+(row.period_type||'daily')
    : '/reports/export/'+row._id+'?fmt='+fmt
  // 直接下载，文件名由服务端按「任务名称_报告类型_日期」规则下发
  downloadWithAuth(path, token, '')
}

async function batchExport() {
  try {
    exporting.value = true
    const token = localStorage.getItem('patrol_token')||''
    const items = allTasks.value
      .filter((t: any) => selectedIds.value.includes(t._id))
      .map((t: any) => ({
        kind: t._isPeriodic ? 'periodic' : 'task',
        id: t._id,
        period: t._isPeriodic ? (t.period_type || 'daily') : undefined,
      }))
    if (!items.length) { ElMessage.warning('请先勾选要导出的报告'); return }
    await downloadWithAuth('/reports/export-batch', token, '', 'POST', { items })
    ElMessage.success('已导出 '+items.length+' 份报告（HTML + PDF 压缩包）')
  } catch (e) {
    ElMessage.error('批量导出失败')
  } finally {
    exporting.value = false
  }
}

async function deleteTask(row: any) {
  try {
    if (row._isPeriodic) await http.delete('/periodic-reports/tasks/'+row._id)
    else await http.delete('/reports/task/'+row._id)
    allTasks.value = allTasks.value.filter((t:any) => t._id !== row._id)
    ElMessage.success('已删除')
  } catch { ElMessage.error('删除失败') }
}

async function batchDelete() {
  try {
    await ElMessageBox.confirm('确认删除选中的 '+selectedIds.value.length+' 条记录？', '批量删除', { type: 'warning' })
    deleting.value = true
    const tasks = allTasks.value.filter((t:any) => selectedIds.value.includes(t._id || t.id))
    const periodicIds = tasks.filter((t:any) => t._isPeriodic).map((t:any) => t._id)
    const inspectionIds = tasks.filter((t:any) => !t._isPeriodic).map((t:any) => t._id)
    if (periodicIds.length) await http.post('/periodic-reports/tasks/batch', periodicIds)
    for (const id of inspectionIds) { try { await http.delete('/reports/task/'+id) } catch {} }
    allTasks.value = allTasks.value.filter((t:any) => !selectedIds.value.includes(t._id || t.id))
    selectedIds.value = []
    ElMessage.success('已删除 '+tasks.length+' 条')
  } catch {} finally { deleting.value = false }
}

onMounted(() => { loadData(); loadProblems(); loadNoiseRules(); loadProblemGroups() })
</script>




<style scoped>
.report-kpi-card {
  background: var(--c-card);
  border: 1px solid var(--c-border);
  border-radius: 8px;
  padding: 16px 18px;
  display: flex;
  gap: 16px;
  align-items: center;
  transition: box-shadow 0.15s;
}
.report-kpi-card:hover {
  box-shadow: 0 2px 8px rgba(0,0,0,0.06);
}
.score-ring {
  position: relative;
  width: 64px;
  height: 64px;
  flex-shrink: 0;
}
.score-ring-svg {
  width: 64px;
  height: 64px;
  transform: rotate(-90deg);
}
.score-ring-track {
  fill: none;
  stroke: var(--c-tag-bg);
  stroke-width: 4;
}
.score-ring-prog {
  fill: none;
  stroke-width: 4;
  stroke-linecap: round;
  transition: stroke-dashoffset .5s ease, stroke .3s ease;
}
.score-ring-num {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-family: 'JetBrains Mono', monospace;
  font-weight: 700;
  font-size: 13px;
  line-height: 1;
}
.tab-toggle { display:inline-block;padding:2px 8px;border-radius:8px;font-size:10px;cursor:pointer;border:1px solid var(--c-border);color:var(--c-text-sub) } .tab-toggle:hover { background:var(--c-blue-soft);color:var(--c-blue) } .tab-toggle.active { background:var(--c-blue);color:var(--c-sidebar) }
.report-table-card {
  border: 1px solid var(--c-border) !important;
  border-radius: 10px !important;
}

.issue-level {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 10px;
  font-weight: 600;
  font-family: 'JetBrains Mono', monospace;
}
.level-critical {
  background: var(--sev-dis-bg); color: var(--sev-dis-fg); border: 1px solid var(--sev-dis-bd);
}
.level-error {
  background: var(--sev-dis-bg); color: var(--sev-dis-fg); border: 1px solid var(--sev-dis-bd);
}
.filter-chip { display:inline-block;padding:2px 10px;border-radius:10px;font-size:10px;font-weight:600;cursor:pointer;border:1px solid var(--c-border);color:var(--c-text-sub);transition:all 0.15s } .filter-chip:hover { opacity:0.8 } .filter-chip.active { color:var(--c-sidebar);border-color:transparent } .filter-chip.active.chip-critical { background:var(--c-danger) } .filter-chip.active.chip-error { background:var(--c-danger) } .filter-chip.active.chip-warning { background:var(--c-warning) } .filter-chip:not(.active):hover { background:var(--c-soft-bg) }
.level-warning {
  background: var(--sev-warn-bg); color: var(--sev-warn-fg); border: 1px solid var(--sev-warn-bd);
}
.ai-tag { display:inline-block;margin-left:6px;padding:0 5px;border-radius:3px;font-size:9px;font-weight:600;background:var(--c-purple-soft);color:var(--c-purple);border:1px solid var(--c-purple);vertical-align:middle } .ai-tag-tpl { background:var(--c-soft-bg);color:var(--c-text-sub);border-color:var(--c-border) }

/* AI 一句式建议区（近期巡检发现问题详情）：左侧浅色「AI」徽标 + 右侧建议文本 */
.ai-suggest-line { margin-top:4px; display:flex; align-items:center; gap:6px; font-size:11px; line-height:1.4; }
.ai-badge { flex:none; display:inline-block; padding:0 5px; border-radius:3px; font-size:9px; font-weight:600; background:var(--c-purple-soft); color:var(--c-purple); border:1px solid var(--c-purple); vertical-align:middle; }
.ai-suggest-text { color:var(--c-text-sub); }
.ai-suggest-empty { color:var(--c-text-muted); font-style:italic; }

.src-tag { display:inline-block;padding:1px 8px;border-radius:4px;font-size:10px;font-weight:600 }
.src-daily { background:var(--c-ok-soft);color:var(--c-ok) }
.src-weekly { background:var(--c-blue-soft);color:var(--c-blue) }
.src-monthly { background:var(--c-purple-soft);color:var(--c-purple) }
.src-manual { background:var(--c-soft-bg);color:var(--c-text-sub) }

/* Zabbix 当前问题只读面板：严重级别配色 */
.zbx-sev { display:inline-block;padding:2px 8px;border-radius:4px;font-size:10px;font-weight:600;font-family:'JetBrains Mono',monospace }
.zbx-sev-0 { background:var(--c-soft-bg);color:var(--c-text-sub);border:1px solid var(--c-border) }
.zbx-sev-1 { background:var(--sev-info-bg);color:var(--sev-info-fg);border:1px solid var(--sev-info-bd) }
.zbx-sev-2 { background:var(--sev-warn-bg);color:var(--sev-warn-fg);border:1px solid var(--sev-warn-bd) }
.zbx-sev-3 { background:var(--sev-high-bg);color:var(--sev-high-fg);border:1px solid var(--sev-high-bd) }
.zbx-sev-4 { background:var(--sev-dis-bg);color:var(--sev-dis-fg);border:1px solid var(--sev-dis-bd) }
.zbx-sev-5 { background:var(--sev-crit-bg);color:var(--sev-crit-fg);border:1px solid var(--sev-crit-bd);font-weight:700 }

/* Zabbix 当前问题聚合概览 */
.zbx-agg { margin-bottom:10px;padding:8px 10px;background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius:8px }
.zbx-agg-title { font-size:11px;font-weight:600;color:var(--c-text-sub);margin-bottom:6px }
.zbx-agg-row { display:flex;align-items:center;gap:8px;padding:3px 0;font-size:12px;border-bottom:1px dashed var(--c-border) }
.zbx-agg-row:last-child { border-bottom:none }
.zbx-agg-rank { flex:none;width:18px;height:18px;line-height:18px;text-align:center;border-radius:50%;background:var(--c-soft-bg);color:var(--c-text-sub);font-size:10px;font-weight:700;font-family:'JetBrains Mono',monospace }
.zbx-agg-name { flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--c-text);font-weight:500 }
.zbx-agg-cnt { flex:none;font-family:'JetBrains Mono',monospace;font-weight:700;color:var(--c-danger);font-size:12px }
.zbx-agg-host { flex:none;font-size:10px;color:var(--c-text-muted) }
.zbx-agg-hfbadge { flex:none;padding:0 5px;border-radius:3px;font-size:9px;font-weight:600;background:var(--c-danger-soft);color:var(--c-danger);border:1px solid var(--c-danger) }
.zbx-agg-hf { background:var(--c-danger-soft) }
.zbx-agg-hf .zbx-agg-name { color:var(--c-danger) }
/* 噪音折叠/降权 */
.zbx-agg-noise { opacity:0.55 }
.zbx-agg-noise .zbx-agg-name { color:var(--c-text-sub) }
.zbx-agg-noisebadge { flex:none;padding:0 5px;border-radius:3px;font-size:9px;font-weight:600;background:var(--c-soft-bg);color:var(--c-text-sub);border:1px solid var(--c-border) }
.zbx-noise-fold { display:flex;align-items:center;gap:6px;margin:0 0 8px;padding:6px 10px;background:var(--c-soft-bg);border:1px dashed var(--c-border);border-radius:8px;font-size:11px;color:var(--c-text-sub);cursor:pointer }
.zbx-noise-fold:hover { background:var(--c-hover-bg) }
.zbx-noise-ico { font-size:12px }
.zbx-noise-toggle { margin-left:auto;color:var(--c-blue);font-weight:600 }
.zbx-noise-detail { margin-bottom:8px;padding:4px 10px;background:var(--c-soft-bg);border:1px dashed var(--c-border);border-radius:8px }
.zbx-noise-item { display:flex;align-items:center;gap:6px;padding:2px 0;font-size:11px;color:var(--c-text-sub) }
.zbx-noise-name { flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap }
.zbx-noise-host { font-size:10px;background:var(--c-soft-bg);color:var(--c-text-sub);padding:0 5px;border-radius:3px }

/* P5：AI 缓存策略可配置条（半透明/玻璃拟态，与现有浅色卡片 UI 一致） */
.ai-config-bar {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  margin: 0 0 12px;
  padding: 8px 12px;
  background: rgba(124, 58, 237, 0.04);
  border: 1px solid rgba(124, 58, 237, 0.14);
  border-radius: 8px;
  font-size: 12px;
  color: var(--c-text-sub);
}
.ai-config-title { font-weight: 700; color: var(--c-purple); font-size: 12px; }
.ai-config-item { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
.ai-config-hint { margin-left: auto; font-size: 11px; color: var(--c-text-muted); }
.ai-stale-hint {
  display: inline-block;
  margin-top: 6px;
  padding: 1px 8px;
  border-radius: 8px;
  font-size: 11px;
  font-weight: 600;
  color: var(--c-warning);
  background: var(--c-warn-soft);
  border: 1px solid var(--c-warning);
}

/* 移动端轻量响应式：KPI 卡片与列表不溢出，可滚动 */
@media (max-width: 768px) {
  .page-container { padding: 0 8px; }
  .report-kpi-grid { grid-template-columns: 1fr !important; }
  .report-table-card :deep(.el-table) { width: 100% !important; }
}
</style>
