<template>
  <div class="page-container faults-page">
    <PageHeader title="故障分析" desc="统一归集巡检报告问题与 Zabbix 活跃告警，支持筛选、AI 分析与处置跟踪。">
      <template #actions>
        <span v-if="updatedAtText" class="updated-at">更新于 {{ updatedAtText }}</span>
        <el-button size="small" :loading="loading" @click="loadAll"><el-icon><Refresh /></el-icon>刷新</el-button>
      </template>
    </PageHeader>

    <div class="stat-strip">
      <div class="stat-strip-group">
        <div class="stat-strip-item" title="巡检问题 + Zabbix 按问题名聚合后的组数">
          <div class="stat-strip-value">{{ unifiedAll.length }}</div>
          <div class="stat-strip-label">问题项</div>
        </div>
        <div class="stat-strip-item">
          <div class="stat-strip-value">{{ patrolRows.length }}</div>
          <div class="stat-strip-label">巡检报告问题</div>
        </div>
        <div class="stat-strip-item" title="Zabbix 原始活跃问题条数；表格按问题名聚合展示">
          <div class="stat-strip-value">{{ zabbixActiveCount }}</div>
          <div class="stat-strip-label">Zabbix 活跃告警</div>
        </div>
        <div class="stat-strip-item">
          <div class="stat-strip-value" :class="{ 'is-danger': highRiskCount > 0 }">{{ highRiskCount }}</div>
          <div class="stat-strip-label">严重 / 高风险</div>
        </div>
      </div>
      <div class="stat-strip-group is-resolved">
        <div class="stat-strip-item">
          <div class="stat-strip-value">{{ resolvedStats.total }}</div>
          <div class="stat-strip-label">已处理故障</div>
        </div>
        <div class="stat-strip-item">
          <div class="stat-strip-value">{{ averageMttrText }}</div>
          <div class="stat-strip-label">平均 MTTR</div>
        </div>
      </div>
      <div class="stat-strip-aside">
        <el-tooltip content="问题项按 Zabbix 问题名聚合；Zabbix 活跃告警为原始条数；已处理故障按当前时间范围合并巡检处置记录与 Zabbix 自动恢复历史；平均 MTTR 为已知恢复时长均值。" placement="top">
          <button type="button" class="stat-info-btn" aria-label="统计口径说明"><el-icon><QuestionFilled /></el-icon></button>
        </el-tooltip>
      </div>
    </div>

    <el-alert v-if="loadErrors.length" type="warning" :closable="false" show-icon class="source-warn"
      :title="loadErrors.join('；')" />

    <div class="panel-card">
      <div class="problem-tabbar">
        <el-tabs v-model="activeTab">
          <el-tab-pane name="active">
            <template #label><span>现有问题 <small>{{ unifiedAll.length }}</small></span></template>
          </el-tab-pane>
          <el-tab-pane name="resolved">
            <template #label><span>已处理故障 <small>{{ resolvedTotal }}</small></span></template>
          </el-tab-pane>
        </el-tabs>
      </div>

      <div class="panel-card-head fault-panel-head">
        <div class="panel-card-title">
          <h2>问题清单</h2>
          <span v-if="activeTab === 'active'">显示 {{ pagedRows.length }} / 共 {{ filteredRows.length }} 项（总 {{ unifiedAll.length }} 项）</span>
          <span v-else>显示 {{ resolvedItems.length }} / 共 {{ resolvedTotal }} 项</span>
          <template v-if="activeTab === 'active' && selectedRows.length">
            <span class="sel-info">已选 {{ selectedRows.length }} 条</span>
          </template>
        </div>
      </div>

      <div v-if="activeTab === 'active'" class="fault-toolbar">
        <div class="toolbar-filters">
          <el-input v-model="keyword" size="small" clearable placeholder="搜索问题、主机或指标" class="toolbar-search">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-select v-model="levelFilter" size="small" style="width:132px">
            <el-option label="全部级别" value="all" />
            <el-option label="严重" value="crit" />
            <el-option label="错误 / 较高" value="high" />
            <el-option label="警告" value="warn" />
            <el-option label="信息" value="info" />
          </el-select>
          <div class="seg-group">
            <button type="button" class="seg-btn" :class="{ 'is-active': sourceFilter === 'all' }" @click="sourceFilter = 'all'">全部 <small>{{ unifiedAll.length }}</small></button>
            <button type="button" class="seg-btn" :class="{ 'is-active': sourceFilter === 'patrol' }" @click="sourceFilter = 'patrol'">巡检报告 <small>{{ patrolRows.length }}</small></button>
            <button type="button" class="seg-btn" :class="{ 'is-active': sourceFilter === 'zabbix' }" @click="sourceFilter = 'zabbix'">Zabbix <small>{{ zabbixActiveCount }}</small></button>
          </div>
          <el-select v-model="selectedGroupIds" size="small" multiple collapse-tags collapse-tags-tooltip
            filterable clearable placeholder="选择主机组(空=全局)" style="width:168px" @change="onGroupChange">
            <el-option v-for="g in problemGroups" :key="g.groupid"
              :label="`${g.name} (${g.problem_count})`" :value="g.groupid" />
          </el-select>
          <el-checkbox v-model="showNoise" size="small" class="noise-toggle">显示噪音（{{ noisyGroups.length }}）</el-checkbox>
        </div>
        <div class="toolbar-actions">
          <el-popover v-model:visible="settingsOpen" placement="bottom-end" :width="300" trigger="click">
            <template #reference>
              <el-button size="small"><el-icon><Setting /></el-icon> 设置</el-button>
            </template>
            <div class="settings-popover">
              <div class="settings-title">AI 分析缓存</div>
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
              <div class="settings-divider" />
              <el-button size="small" @click="openNoiseConfig"><el-icon><Setting /></el-icon> 噪音规则配置</el-button>
              <div class="settings-hint">自动分析会处理加载到的 Zabbix 真实告警并跳过噪音；缓存结果在有效期内复用。</div>
            </div>
          </el-popover>
          <span class="ai-count-hint"
            :title="`当前筛选结果中非噪音 Zabbix 告警：已分析 ${aiAnalyzedCount} 组，未分析 ${aiUnanalyzedCount} 组`">
            已分析 {{ aiAnalyzedCount }} · 未分析 {{ aiUnanalyzedCount }}
          </span>
          <el-button size="small" type="primary" plain :loading="aiAllLoading"
            :disabled="aiAllLoading || !aiAllTargets.length"
            :title="`仅分析当前筛选结果中未被识别为噪音的 ${aiAllTargets.length} 组 Zabbix 告警`"
            @click="runAiAll()">
            <el-icon><MagicStick /></el-icon> 批量分析 Zabbix
          </el-button>
          <el-button v-if="filteredPatrolRows.length" size="small" plain :disabled="!filteredPatrolRows.length"
            :title="`勾选当前筛选结果中的全部 ${filteredPatrolRows.length} 条巡检问题，便于批量处置`"
            @click="selectFilteredPatrol">
            <el-icon><Select /></el-icon> 选择巡检问题（{{ filteredPatrolRows.length }}）
          </el-button>
          <el-select v-model="summaryFormats" size="small" multiple collapse-tags collapse-tags-tooltip
            :multiple-limit="4" style="width:150px" placeholder="输出格式">
            <el-option label="Markdown" value="md" />
            <el-option label="HTML" value="html" />
            <el-option label="PDF" value="pdf" />
            <el-option label="Word" value="docx" />
            <el-option label="Excel" value="xlsx" />
          </el-select>
          <el-button size="small" plain type="primary" :disabled="!summaryTargetRows.length"
            :title="selectedRows.length ? `对已选的 ${selectedRows.length} 条问题进行整体分析` : `对当前筛选的 ${filteredRows.length} 条问题进行整体分析`"
            @click="openSummary">
            <el-icon><MagicStick /></el-icon> 汇总分析（{{ summaryTargetRows.length }}）
          </el-button>
        </div>
      </div>
      <div v-else class="fault-toolbar">
        <div class="toolbar-filters">
          <el-input v-model="resolvedKeyword" size="small" clearable placeholder="搜索已处理故障或主机" class="toolbar-search" />
          <el-select v-model="resolvedLevelFilter" size="small" style="width:132px">
            <el-option label="全部级别" value="all" />
            <el-option label="严重" value="crit" />
            <el-option label="错误 / 较高" value="high" />
            <el-option label="警告" value="warn" />
            <el-option label="信息" value="info" />
          </el-select>
          <el-select v-model="resolvedDays" size="small" style="width:118px">
            <el-option :value="7" label="近 7 天" />
            <el-option :value="30" label="近 30 天" />
            <el-option :value="90" label="近 90 天" />
            <el-option :value="180" label="近 180 天" />
          </el-select>
          <div class="seg-group">
            <button type="button" class="seg-btn" :class="{ 'is-active': resolvedSource === 'all' }" @click="resolvedSource = 'all'">全部</button>
            <button type="button" class="seg-btn" :class="{ 'is-active': resolvedSource === 'patrol' }" @click="resolvedSource = 'patrol'">巡检处置</button>
            <button type="button" class="seg-btn" :class="{ 'is-active': resolvedSource === 'zabbix' }" @click="resolvedSource = 'zabbix'">Zabbix 恢复</button>
          </div>
          <el-select v-model="selectedGroupIds" size="small" multiple collapse-tags collapse-tags-tooltip
            filterable clearable placeholder="选择主机组(空=全局)" style="width:168px" @change="onGroupChange">
            <el-option v-for="g in problemGroups" :key="g.groupid"
              :label="`${g.name} (${g.problem_count})`" :value="g.groupid" />
          </el-select>
        </div>
        <div class="toolbar-actions">
          <span v-if="resolvedSync.last_synced_at" class="resolved-window-note">同步于 {{ resolvedSync.last_synced_at }}</span>
          <span v-else-if="!resolvedSync.backfill_done" class="resolved-window-note">Zabbix 历史尚未同步</span>
          <el-button size="small" :loading="syncLoading" @click="triggerZabbixSync">
            <el-icon><Refresh /></el-icon>{{ resolvedSync.backfill_done ? '立即同步' : '同步历史' }}
          </el-button>
        </div>
      </div>

      <div v-if="aiAllLoading" class="ai-progress-bar">
        <span>AI 分析中 {{ aiAllDone }}/{{ aiAllTotal }}</span>
        <el-progress :percentage="aiProgressPercent" :stroke-width="4" :show-text="false" />
        <el-button size="small" link type="danger" @click="cancelAiAll">停止分析</el-button>
      </div>

      <div v-if="activeTab === 'active' && selectedRows.length" class="selection-bar">
        <span class="selection-hint">已选 {{ selectedRows.length }} 条{{ selectedPatrolRows.length ? `（巡检问题 ${selectedPatrolRows.length} 条可批量处置）` : '' }}；汇总分析仅分析已选问题</span>
        <el-button v-if="selectedPatrolRows.length && canOperate" size="small" type="primary" plain @click="openBatchDispose">
          批量处置（{{ selectedPatrolRows.length }}）
        </el-button>
        <el-button size="small" link type="primary" @click="clearSelection">清空选择</el-button>
      </div>

      <div v-if="activeTab === 'active'" class="fault-table-wrap">
        <el-table ref="tableRef" :data="pagedRows" v-loading="tableLoading" style="width:100%" row-key="key"
          :default-sort="{ prop: 'timeValue', order: 'descending' }" @selection-change="onSelectionChange"
          @row-click="onActiveRowClick" row-class-name="fault-row-clickable">
        <template #empty>
          <div class="fault-empty">
            <template v-if="!unifiedAll.length">当前没有问题，系统运行良好</template>
            <template v-else>
              <div>没有符合当前筛选条件的问题<template v-if="!showNoise && noisyGroups.length">，另有 {{ noisyGroups.length }} 组噪音已折叠</template></div>
              <div class="fault-empty-actions">
                <el-button v-if="!showNoise && noisyGroups.length" link type="primary" size="small" @click="showNoise = true">显示噪音</el-button>
                <el-button link type="primary" size="small" @click="resetActiveFilters">清空筛选</el-button>
              </div>
            </template>
          </div>
        </template>
        <el-table-column type="selection" width="40" reserve-selection />
        <el-table-column type="expand" width="40">
          <template #default="{ row }">
            <div class="issue-detail">
              <template v-if="row.source === 'patrol'">
                <div class="detail-grid">
                  <div><span class="detail-label">巡检模板</span><span>{{ row.raw.task_name || '—' }}</span></div>
                  <div><span class="detail-label">主机 / 指标</span><span>{{ row.raw.host_name }} · {{ row.raw.check_name }}</span></div>
                  <div><span class="detail-label">当前值</span><span class="mono">{{ row.raw.current_value }}</span></div>
                  <div><span class="detail-label">发生时间</span><span>{{ row.raw.triggered_at || '—' }}</span></div>
                  <div><span class="detail-label">持续时长</span><span>{{ row.raw.duration_hours != null ? row.raw.duration_hours + ' 小时' : '—' }}</span></div>
                  <div><span class="detail-label">当前状态</span><span>{{ row.raw.is_resolved ? '已恢复' : '未恢复' }}</span></div>
                </div>
                <div class="detail-suggest">
                  <span v-if="row.raw.suggestion_source === 'ai'" class="ai-badge">AI</span>
                  <span class="detail-label">处理建议</span>
                  <span>{{ row.raw.ai_suggestion || row.raw.suggestion || '暂无建议' }}</span>
                </div>
                <div class="detail-grid">
                  <div><span class="detail-label">处置状态</span>
                    <span class="fault-status" :class="'fs-' + (row.raw.fault_status || 'pending')">{{ faultStatusLabel(row.raw.fault_status) }}</span>
                  </div>
                  <div v-if="row.raw.fault_owner"><span class="detail-label">处置人</span><span>{{ row.raw.fault_owner }}</span></div>
                  <div v-if="row.raw.fault_disposed_at"><span class="detail-label">登记时间</span><span class="mono">{{ row.raw.fault_disposed_at }}</span></div>
                </div>
                <div v-if="row.raw.fault_action" class="detail-suggest">
                  <span class="detail-label">已登记措施</span><span>{{ row.raw.fault_action }}</span>
                </div>
                <div class="detail-actions">
                  <el-button size="small" @click="router.push('/reports')">查看巡检报告</el-button>
                  <el-button v-if="row.raw.fault_case_id" size="small" type="primary" plain @click="openDispose(row)">
                    {{ row.raw.fault_status === 'disposing' || row.raw.fault_status === 'pending_recovery' ? '更新处置' : '登记处置' }}
                  </el-button>
                </div>
              </template>

              <template v-else>
                <div class="detail-meta">
                  <div class="meta-item"><span class="meta-label">首次发生</span><span class="meta-value mono">{{ formatTs(row.raw.firstClock) }}</span></div>
                  <div class="meta-item"><span class="meta-label">最近发生</span><span class="meta-value mono">{{ formatTs(row.raw.lastClock) }}</span></div>
                  <div class="meta-item"><span class="meta-label">确认情况</span><span class="meta-value">{{ row.raw.acknowledgedCount }}/{{ row.raw.count }} 已确认</span></div>
                  <div class="meta-item"><span class="meta-label">重复次数</span><span class="meta-value">×{{ row.raw.count }}</span></div>
                </div>

                <div class="detail-block">
                  <div class="block-head">
                    <span class="block-title">影响主机</span>
                    <span class="block-count">{{ row.raw.hosts.length }} 台</span>
                  </div>
                  <div class="detail-hosts">
                    <span v-for="h in row.raw.hosts" :key="h.hostid" class="host-pill">{{ h.name }}</span>
                    <span v-if="!row.raw.hosts.length" class="muted">—</span>
                  </div>
                </div>

                <div class="detail-cols">
                  <div class="detail-block detail-block-timeline">
                    <div class="block-head">
                      <span class="block-title">事件记录</span>
                      <span class="block-count">{{ row.raw.events.length }} 条</span>
                    </div>
                    <ol class="ev-timeline">
                      <li v-for="ev in row.raw.events" :key="ev.eventid" class="ev-item" :class="ev.acknowledged ? 'is-ack' : 'is-unack'">
                        <span class="ev-time mono">{{ formatTs(ev.clock) }}</span>
                        <span class="ev-state" :class="ev.acknowledged ? 'ev-ack' : 'ev-unack'">{{ ev.acknowledged ? '已确认' : '未确认' }}</span>
                      </li>
                    </ol>
                  </div>

                  <div class="detail-block detail-block-ai">
                    <div class="block-head">
                      <span class="block-title">AI 结论</span>
                      <el-button v-if="zabbixAiCache[row.raw.name]" size="small" type="primary" plain
                        :loading="aiLoading[row.raw.name]" @click="runZabbixAi(row.raw)">
                        <el-icon><MagicStick /></el-icon>重新分析
                      </el-button>
                    </div>
                    <div class="ai-panel">
                      <template v-if="zabbixAiCache[row.raw.name]">
                        <span v-if="!zabbixAiCache[row.raw.name].error" class="ai-badge">AI</span>
                        <AiSuggestionCard :suggestion="zabbixAiCache[row.raw.name].suggestion"
                          :detail="zabbixAiCache[row.raw.name].detail" variant="card" />
                        <div v-if="!aiCacheConfig.autoTrigger && isStale(row.raw.name)" class="ai-stale-hint">已过期 · 点击「重新分析」刷新</div>
                      </template>
                      <div v-else class="ai-empty">
                        <div>尚未进行 AI 分析</div>
                        <div class="ai-empty-sub">点击该行右侧「AI 分析」生成结论与处置建议</div>
                      </div>
                    </div>
                  </div>
                </div>
              </template>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="90" sortable :sort-method="sortBySource">
          <template #default="{ row }">
            <el-tag size="small" :type="row.source === 'patrol' ? 'primary' : 'warning'">{{ row.source === 'patrol' ? '巡检报告' : 'Zabbix' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="级别" width="88" sortable :sort-method="sortByLevel">
          <template #default="{ row }"><span class="sev-chip" :class="'sev-' + row.level">{{ row.levelLabel }}</span></template>
        </el-table-column>
        <el-table-column label="问题描述" min-width="280" sortable :sort-method="sortByTitle">
          <template #default="{ row }">
            <div class="issue-title">
              {{ row.title }}
              <span v-if="row.source === 'zabbix' && row.raw.count >= 3" class="mini-badge">高频</span>
              <span v-if="row.source === 'zabbix' && row.raw.noise" class="mini-badge noise">噪音</span>
            </div>
            <div class="issue-sub">{{ row.subtitle }}</div>
          </template>
        </el-table-column>
        <el-table-column label="主机 / 对象" min-width="160" sortable :sort-method="sortByHosts">
          <template #default="{ row }">
            <template v-if="row.source === 'patrol'">{{ row.raw.host_name || '—' }}</template>
            <template v-else>
              <span v-for="(h, i) in row.raw.hosts.slice(0, 2)" :key="h.hostid || i" class="host-pill">{{ h.name }}</span>
              <el-tooltip v-if="row.raw.hosts.length > 2" :content="row.raw.hosts.slice(2).map((h: ZabbixProblemHost) => h.name).join('、')" placement="top">
                <span class="host-pill more">+{{ row.raw.hosts.length - 2 }}</span>
              </el-tooltip>
              <span v-if="!row.raw.hosts.length" class="muted">—</span>
            </template>
          </template>
        </el-table-column>
        <el-table-column prop="metric" width="152" sortable :sort-method="sortByValue">
          <template #header>
            <span title="巡检按近 7 天出现次数排序，Zabbix 按重复次数排序">当前值 / 次数</span>
          </template>
          <template #default="{ row }">
            <template v-if="row.source === 'patrol'">
              <div class="cell-strong">{{ row.raw.current_value }}</div>
              <div class="cell-sub">近 7 天出现 {{ row.raw.alert_count }} 次</div>
            </template>
            <template v-else>
              <div class="cell-strong">×{{ row.raw.count }}</div>
              <div class="cell-sub">已确认 {{ row.raw.acknowledgedCount }}/{{ row.raw.count }}</div>
            </template>
          </template>
        </el-table-column>
        <el-table-column label="发生时间" prop="timeValue" width="140" sortable :sort-method="sortByTime"
          :sort-orders="['descending', 'ascending']">
          <template #default="{ row }"><span class="mono muted">{{ row.timeText }}</span></template>
        </el-table-column>
        <el-table-column label="操作" width="128">
          <template #default="{ row }">
            <el-button v-if="row.source !== 'patrol'" size="small" link type="primary" :loading="aiLoading[row.raw.name]" @click="analyzeRow(row)">
              <el-icon><MagicStick /></el-icon> AI 分析
            </el-button>
            <el-button v-else size="small" link type="primary" @click="openDispose(row)">
              {{ row.raw.fault_case_id ? '处置' : '登记处置' }}
            </el-button>
            <div v-if="row.source === 'patrol'" class="fault-status-cell">
              <span class="fault-status" :class="'fs-' + (row.raw.fault_status || 'pending')">{{ faultStatusLabel(row.raw.fault_status) }}</span>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <!-- 噪音折叠提示条 -->
      <div v-if="!showNoise && noisyGroups.length" class="zbx-noise-fold" @click="showNoise = true">
        <el-icon class="zbx-noise-ico"><WarningFilled /></el-icon>
        <span>已折叠 {{ noisyGroups.length }} 组疑似噪音</span>
        <span class="zbx-noise-toggle">展开<el-icon><ArrowDown /></el-icon></span>
      </div>
      </div>

      <div v-if="activeTab === 'active'" class="fault-pager">
        <el-pagination
          v-model:current-page="activePage"
          v-model:page-size="activePageSize"
          :page-sizes="[20, 50, 100]"
          :total="filteredRows.length"
          layout="total, sizes, prev, pager, next"
          small
          background
        />
      </div>

      <div v-else class="fault-table-wrap">
        <el-table ref="resolvedTableRef" :data="resolvedItems" v-loading="resolvedTableLoading" style="width:100%" row-key="key"
          @row-click="onResolvedRowClick" row-class-name="fault-row-clickable">
          <template #empty>
            <div class="fault-empty">
              <template v-if="!resolvedTotal">近 {{ resolvedDays }} 天无已处理故障</template>
              <template v-else>
                <div>没有符合当前筛选条件的已处理故障</div>
                <div class="fault-empty-actions">
                  <el-button link type="primary" size="small" @click="resetResolvedFilters">清空筛选</el-button>
                </div>
              </template>
            </div>
          </template>
          <el-table-column type="expand" width="40">
            <template #default="{ row }">
              <div class="issue-detail">
                <template v-if="row.source === 'patrol'">
                  <div class="detail-grid">
                    <div><span class="detail-label">问题名称</span><span>{{ row.title }}</span></div>
                    <div><span class="detail-label">主机 / 检查项</span><span>{{ row.host_name }} · {{ row.check_name }}</span></div>
                    <div><span class="detail-label">首次异常</span><span class="mono">{{ row.first_seen_at || '—' }}</span></div>
                    <div><span class="detail-label">恢复时间</span><span class="mono">{{ row.recovered_at || '—' }}</span></div>
                    <div><span class="detail-label">结单时间</span><span class="mono">{{ row.closed_at || '—' }}</span></div>
                    <div><span class="detail-label">状态</span><span class="fault-status" :class="'fs-' + (row.status || '')">{{ faultStatusLabel(row.status) }}</span></div>
                    <div v-if="row.owner"><span class="detail-label">处置人</span><span>{{ row.owner }}</span></div>
                    <div v-if="row.disposed_at"><span class="detail-label">登记时间</span><span class="mono">{{ row.disposed_at }}</span></div>
                  </div>
                  <div v-if="row.root_cause" class="detail-suggest"><span class="detail-label">根因</span><span>{{ row.root_cause }}</span></div>
                  <div v-if="row.action" class="detail-suggest"><span class="detail-label">处置措施</span><span>{{ row.action }}</span></div>
                  <div v-if="row.verify_note" class="detail-suggest"><span class="detail-label">验证/忽略说明</span><span>{{ row.verify_note }}</span></div>
                </template>
                <template v-else>
                  <div class="detail-grid">
                    <div><span class="detail-label">问题名称</span><span>{{ row.title }}</span></div>
                    <div><span class="detail-label">级别</span><span class="sev-chip" :class="'sev-' + row.severity">{{ row.severity_label || '—' }}</span></div>
                    <div><span class="detail-label">发生时间</span><span class="mono">{{ formatTs(row.clock) || '未知' }}</span></div>
                    <div><span class="detail-label">恢复时间</span><span class="mono">{{ formatTs(row.r_clock) }}</span></div>
                    <div><span class="detail-label">持续时长</span><span>{{ durationText(row.duration_seconds) }}</span></div>
                    <div><span class="detail-label">确认情况</span><span>{{ row.acknowledged ? '已确认' : '未确认' }}</span></div>
                    <div><span class="detail-label">问题事件 ID</span><span class="mono">{{ row.problem_eventid || '—' }}</span></div>
                    <div><span class="detail-label">恢复事件 ID</span><span class="mono">{{ row.recovery_eventid || '—' }}</span></div>
                  </div>
                  <div class="detail-block">
                    <div class="block-head">
                      <span class="block-title">影响主机</span>
                      <span class="block-count">{{ (row.hosts || []).length }} 台</span>
                    </div>
                    <div class="detail-hosts">
                      <span v-for="(h, i) in (row.hosts || [])" :key="h.hostid || i" class="host-pill">{{ h.name }}</span>
                      <span v-if="!(row.hosts || []).length" class="muted">—</span>
                    </div>
                  </div>
                </template>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="来源" width="120">
            <template #default="{ row }">
              <el-tag size="small" :type="row.source === 'patrol' ? 'primary' : 'success'">
                {{ row.source === 'patrol' ? '巡检处置' : 'Zabbix 恢复' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="级别" width="88">
            <template #default="{ row }"><span class="sev-chip" :class="'sev-' + row.severity">{{ row.severity_label || '—' }}</span></template>
          </el-table-column>
          <el-table-column label="问题描述" min-width="260">
            <template #default="{ row }">
              <div class="issue-title">{{ row.title }}</div>
              <div class="issue-sub">{{ row.source === 'patrol' ? (row.owner ? `处置人：${row.owner}` : '未登记处置人') : '来源：Zabbix 已恢复事件' }}</div>
            </template>
          </el-table-column>
          <el-table-column label="主机 / 对象" min-width="150">
            <template #default="{ row }">
              <span v-for="(h, i) in (row.hosts || []).slice(0, 2)" :key="h.hostid || i" class="host-pill">{{ h.name }}</span>
              <el-tooltip v-if="(row.hosts || []).length > 2" :content="(row.hosts || []).slice(2).map((h: any) => h.name).join('、')" placement="top">
                <span class="host-pill more">+{{ (row.hosts || []).length - 2 }}</span>
              </el-tooltip>
              <span v-if="!(row.hosts || []).length" class="muted">—</span>
            </template>
          </el-table-column>
          <el-table-column label="处置 / 结果" min-width="170">
            <template #default="{ row }">
              <template v-if="row.source === 'patrol'">
                <div class="cell-strong">{{ actionSummary(row.action) }}</div>
                <div class="cell-sub">{{ faultStatusLabel(row.status) }}{{ row.close_reason === 'auto_handled' ? ' · 巡检恢复自动结单' : '' }}</div>
              </template>
              <template v-else>
                <div class="cell-strong">自动恢复</div>
                <div class="cell-sub">{{ row.acknowledged ? 'Zabbix 已确认' : 'Zabbix 未确认' }}</div>
              </template>
            </template>
          </el-table-column>
          <el-table-column label="发生时间" width="140">
            <template #default="{ row }"><span class="mono muted">{{ formatTs(row.clock) || '—' }}</span></template>
          </el-table-column>
          <el-table-column label="恢复时间" width="140">
            <template #default="{ row }"><span class="mono muted">{{ formatTs(row.r_clock) }}</span></template>
          </el-table-column>
          <el-table-column label="持续时长" width="112">
            <template #default="{ row }"><span class="cell-strong">{{ durationText(row.duration_seconds) }}</span></template>
          </el-table-column>
        </el-table>
      </div>
      <div v-if="activeTab === 'resolved'" class="fault-pager">
        <el-pagination
          v-model:current-page="resolvedPage"
          v-model:page-size="resolvedPageSize"
          :page-sizes="[20, 50, 100]"
          :total="resolvedTotal"
          layout="total, sizes, prev, pager, next"
          small
          background
        />
      </div>
    </div>

    <!-- 深度根因分析抽屉：仅展示归并后的整体结论，不再逐条列出问题 -->
    <el-drawer v-model="aiDrawerVisible" class="summary-drawer" :class="{ 'is-fullscreen': drawerFullscreen }"
      title="深度根因分析" :size="drawerSize" direction="rtl" append-to-body>
      <template #header>
        <div class="summary-head">
          <span class="summary-title">深度根因分析</span>
          <span class="summary-sub">{{ summaryScopeText }}</span>
          <span class="summary-sub ai-count-hint">Zabbix AI 已分析 {{ aiAnalyzedCount }} · 未分析 {{ aiUnanalyzedCount }}</span>
          <div class="summary-head-actions">
            <el-button size="small" text @click="toggleDrawerFullscreen">
              {{ drawerFullscreen ? '恢复' : '全屏' }}
            </el-button>
          </div>
        </div>
      </template>
      <div v-if="summaryLoading" class="summary-state" v-loading="true">正在对当前范围生成深度根因分析…</div>
      <div v-else-if="summaryError" class="summary-state">
        <div class="summary-error">{{ summaryError }}</div>
        <el-button size="small" type="primary" plain @click="refreshSummary">重试</el-button>
      </div>
      <template v-else-if="summaryResult">
        <div class="summary-meta">
          <div class="summary-meta-row"><span class="summary-meta-label">分析范围</span>{{ summaryScopeText }}</div>
          <div v-if="summaryResult.stats" class="summary-meta-stats">
            <span>共 {{ summaryResult.stats.total }} 条</span>
            <span>严重/高风险 {{ (summaryResult.stats.by_level.crit || 0) + (summaryResult.stats.by_level.high || 0) }}</span>
            <span>警告 {{ summaryResult.stats.by_level.warn || 0 }}</span>
            <span>信息 {{ summaryResult.stats.by_level.info || 0 }}</span>
            <span>巡检 {{ summaryResult.stats.by_source.patrol || 0 }} · Zabbix {{ summaryResult.stats.by_source.zabbix || 0 }}</span>
          </div>
        </div>
        <div class="summary-card">
          <div class="summary-card-head">
            <span class="ai-badge">AI</span>
            <span class="summary-card-note">故障链分析报告 · 已归并共性问题与根因</span>
            <span v-if="summaryResult.detail" class="summary-risk"
              :class="'risk-' + (summaryResult.detail.risk_level || 'medium')">
              风险 {{ riskLabel(summaryResult.detail.risk_level) }}
            </span>
          </div>
          <div v-if="summaryResult.html" class="summary-markdown"
            v-html="sanitizeHtml(summaryResult.html)" />
          <AiSuggestionCard v-else :suggestion="summaryResult.suggestion || ''"
            :detail="summaryResult.detail || null" variant="card" />
          <div v-if="summaryResult.artifacts?.length" class="summary-artifacts">
            <div class="summary-artifacts-title">已生成文件</div>
            <AiArtifactCard v-for="a in summaryResult.artifacts" :key="a.id" :artifact="a"
              @preview="openArtifactPreview" @download="downloadArtifact" />
          </div>
          <div v-if="summaryResult.artifact_warnings?.length" class="artifact-warning">
            {{ summaryResult.artifact_warnings.join('；') }}
          </div>
        </div>

        <div v-if="summaryResult.truncated" class="summary-truncated">
          <el-alert type="warning" :closable="false" show-icon
            title="初步分析达到模型输出上限，报告可能不完整"
            description="当前已保留已生成内容；可点击「继续生成」补全剩余章节，或「重新生成」。" />
          <div class="summary-truncated-actions">
            <el-button size="small" type="warning" plain :loading="summaryContinuing"
              @click="continueSummary">继续生成</el-button>
            <el-button size="small" plain :loading="summaryLoading" @click="refreshSummary">重新生成</el-button>
          </div>
        </div>

        <div class="summary-followup">
          <div class="followup-head">
            <div class="followup-head-text">
              <div class="followup-title-row">
                <span class="followup-title">继续追问</span>
                <span class="followup-mcp-chip" :class="{ 'is-ready': followupMcpAvailable }"
                  :title="followupMcpAvailable
                    ? 'AI 可按需调用已接入的 MCP 工具'
                    : '已预留 MCP 工具调用能力，接入 MCP 服务后自动启用'">
                  {{ followupMcpAvailable ? 'MCP 已接入' : 'MCP 工具预留' }}
                </span>
              </div>
              <div class="followup-sub">基于以上初步分析，可补充截图或附件证据</div>
            </div>
            <el-button v-if="followupMessages.length" size="small" text :disabled="followupLoading"
              @click="resetFollowup">清空对话</el-button>
          </div>
          <div v-if="followupHistoryTruncated" class="followup-history-warn">
            历史对话超过长度限制，已仅保留最近消息作为上下文。
          </div>

          <div ref="followupScrollRef" class="followup-messages">
            <div v-if="!followupMessages.length && !followupLoading" class="followup-empty">
              例如：结合截图判断是否为固件降频？支持 PNG/JPG/WEBP/GIF 图片（需当前模型支持视觉）及日志/配置等文本附件，单个 ≤5MB，最多 4 个。
            </div>
            <div v-for="m in followupMessages" :key="m.id" class="followup-msg" :class="'is-' + m.role">
              <div class="followup-role">{{ m.role === 'user' ? '我' : 'AI' }}</div>
              <div class="followup-bubble">
                <template v-if="m.role === 'assistant'">
                  <div v-if="m.html" class="summary-markdown" v-html="sanitizeHtml(m.html)" />
                  <div v-else class="followup-text">{{ m.content }}</div>
                  <div v-if="m.toolCalls?.length" class="followup-tools">
                    <details v-for="tc in m.toolCalls" :key="tc.id" class="followup-tool">
                      <summary class="followup-tool-summary">
                        <span class="followup-tool-tag">MCP</span>
                        <span class="followup-tool-name">{{ tc.server || 'MCP' }} · {{ tc.tool }}</span>
                        <span class="followup-tool-state" :class="{ 'is-error': !!tc.error }">
                          {{ tc.error ? '失败' : '已调用' }}
                        </span>
                      </summary>
                      <div class="followup-tool-body">
                        <div class="followup-tool-label">参数</div>
                        <pre class="followup-tool-pre">{{ formatFollowupToolPayload(tc.arguments) }}</pre>
                        <div class="followup-tool-label">{{ tc.error ? '错误' : '返回' }}</div>
                        <pre class="followup-tool-pre">{{ tc.error || formatFollowupToolPayload(tc.result) }}</pre>
                      </div>
                    </details>
                  </div>
                  <div v-if="m.truncated" class="followup-truncated">
                    <span>{{ m.truncatedReason === 'char_limit' ? '回答超过字符上限，已截断。' : '回答达到模型输出上限，内容可能不完整。' }}</span>
                    <el-button v-if="m.id === lastAssistantMessageId" size="small" link type="primary"
                      :loading="followupLoading" @click="continueFollowup">继续生成</el-button>
                  </div>
                  <div v-if="m.artifacts?.length" class="followup-artifacts">
                    <AiArtifactCard v-for="a in m.artifacts" :key="a.id" :artifact="a" compact
                      @preview="openArtifactPreview" @download="downloadArtifact" />
                  </div>
                </template>
                <template v-else>
                  <div v-if="m.content" class="followup-text">{{ m.content }}</div>
                  <div v-if="m.attachments?.length" class="followup-msg-atts">
                    <div v-for="(a, ai) in m.attachments" :key="ai" class="followup-msg-att">
                      <img v-if="a.isImage && a.previewUrl" :src="a.previewUrl" :alt="a.name" class="followup-thumb" />
                      <span class="followup-att-name" :title="a.name">{{ a.name }}</span>
                    </div>
                  </div>
                </template>
              </div>
            </div>
            <div v-if="followupLoading" class="followup-msg is-assistant">
              <div class="followup-role">AI</div>
              <div class="followup-bubble followup-pending">正在结合分析报告与证据思考…</div>
            </div>
          </div>

          <div v-if="followupError" class="followup-error">{{ followupError }}</div>

          <div class="followup-composer">
            <div v-if="followupDrafts.length" class="followup-drafts">
              <div v-for="d in followupDrafts" :key="d.id" class="followup-draft">
                <img v-if="d.isImage && d.previewUrl" :src="d.previewUrl" :alt="d.name" class="followup-thumb" />
                <span class="followup-draft-name" :title="d.name">{{ d.name }}</span>
                <button type="button" class="followup-draft-x" :disabled="followupLoading"
                  aria-label="移除附件" @click="removeFollowupDraft(d.id)">×</button>
              </div>
            </div>
            <el-input v-model="followupQuestion" type="textarea" :rows="2" resize="none" maxlength="2000"
              :disabled="followupLoading" placeholder="输入追问内容，Ctrl/⌘ + Enter 发送…"
              @keydown="onFollowupKeydown" />
            <div class="followup-actions">
              <input ref="followupFileInput" class="followup-file-input" type="file" multiple
                accept="image/png,image/jpeg,image/webp,image/gif,.txt,.log,.md,.csv,.json,.yaml,.yml,.xml,.conf,.ini,.properties,.sql,.sh,.py,.js,.ts,.html,.css"
                @change="onFollowupFilePicked" />
              <el-button size="small" plain :disabled="followupLoading"
                title="图片需当前模型支持视觉输入" @click="openFollowupFilePicker">添加图片 / 附件</el-button>
              <el-button class="followup-send" size="small" type="primary" :loading="followupLoading"
                :disabled="!canSendFollowup" @click="sendFollowup">发送</el-button>
            </div>
          </div>
        </div>
      </template>
      <div v-else class="summary-state">暂无汇总结果</div>
      <div v-if="visibleHistoryArtifacts.length" class="artifact-history">
        <div class="artifact-history-head">
          <span class="artifact-history-title">历史文件</span>
          <span class="artifact-history-sub">跨会话保存，过期自动失效</span>
          <el-button size="small" text :loading="historyArtifactsLoading"
            @click="loadArtifactHistory">刷新</el-button>
        </div>
        <div class="artifact-history-list">
          <AiArtifactCard v-for="a in visibleHistoryArtifacts" :key="a.id" :artifact="a" compact
            @preview="openArtifactPreview" @download="downloadArtifact" />
        </div>
      </div>
      <template #footer>
        <el-button size="small" @click="aiDrawerVisible = false">关闭</el-button>
        <el-button size="small" type="primary" :loading="summaryLoading" @click="refreshSummary">
          <el-icon><Refresh /></el-icon> 重新生成
        </el-button>
      </template>
    </el-drawer>

    <Teleport to="body">
      <div v-if="aiDrawerVisible && !drawerIsMobile && !drawerFullscreen" class="drawer-resize-handle"
        :class="{ 'is-dragging': drawerResizing }" :style="{ right: drawerResizeRight }"
        title="拖拽调整宽度，双击恢复默认宽度"
        @pointerdown="startDrawerResize" @dblclick="resetDrawerWidth" />
    </Teleport>

    <AiArtifactPreviewDialog
      v-model:visible="previewVisible"
      :artifact="previewArtifact"
      :html="previewHtml"
      :preview-type="previewType"
      :loading="previewLoading"
      :error="previewError"
      @download="downloadArtifact"
    />

    <!-- 巡检故障批量处置弹窗 -->
    <el-dialog v-model="batchDisposeVisible" title="批量处置巡检故障" :width="'min(600px, 94vw)'" append-to-body>
      <div class="dispose-case-head">
        <div class="dispose-case-title">已选 {{ selectedPatrolRows.length }} 条巡检问题</div>
        <div class="dispose-case-sub">同一组根因与措施将应用到以下故障单；已恢复的故障可再次进入已处理故障查看。</div>
      </div>
      <el-alert v-if="selectedRows.length > selectedPatrolRows.length" type="info" :closable="false" show-icon
        class="dispose-alert" :title="`已自动忽略 ${selectedRows.length - selectedPatrolRows.length} 条 Zabbix 告警（仅巡检问题支持平台处置）`" />
      <el-checkbox v-model="batchForm.includeSimilar" class="batch-similar-toggle">
        同时纳入当前筛选结果中相同检查项的其它巡检问题（额外 {{ extraSimilarRows.length }} 条）
      </el-checkbox>
      <div class="batch-target-list">
        <div class="batch-target-count">本次共处置 {{ batchTargetRows.length }} 条</div>
        <div v-for="r in batchTargetRows.slice(0, 8)" :key="r.key" class="batch-target-item">
          <span class="batch-target-host">{{ r.hostsText }}</span>
          <span class="batch-target-title">{{ r.title }}</span>
        </div>
        <div v-if="batchTargetRows.length > 8" class="muted">…另有 {{ batchTargetRows.length - 8 }} 条</div>
      </div>
      <el-form label-position="top">
        <el-form-item label="根因（可选）">
          <el-input v-model="batchForm.root_cause" maxlength="1000" placeholder="例如：批量机器日志未清理" />
        </el-form-item>
        <el-form-item label="处置措施（必填）">
          <el-input v-model="batchForm.action" type="textarea" :rows="3" maxlength="2000" show-word-limit
            placeholder="记录适用于这批问题的处置动作" />
        </el-form-item>
        <el-form-item label="验证说明（可选）">
          <el-input v-model="batchForm.verify_note" maxlength="1000" placeholder="例如：观察 10 分钟指标恢复正常" />
        </el-form-item>
        <el-form-item label="处置进度">
          <el-checkbox v-model="batchForm.completed">措施已执行完成，等待巡检结果恢复（待恢复）</el-checkbox>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="batchDisposeVisible = false">取消</el-button>
        <el-button type="primary" :loading="batchDisposeSaving" @click="submitBatchDispose">批量保存</el-button>
      </template>
    </el-dialog>

    <!-- 巡检故障单处置弹窗 -->
    <el-dialog v-model="disposeVisible" :title="disposeForm.case_id ? '更新故障处置' : '登记故障处置'" :width="'min(560px, 94vw)'" append-to-body>
      <div class="dispose-case-head">
        <div class="dispose-case-title">{{ disposeForm.title }}</div>
        <div class="dispose-case-sub">{{ disposeForm.host_name }} · {{ disposeForm.check_name }} · 稳定键 {{ disposeForm.source_key }}</div>
      </div>
      <el-alert v-if="disposeForm.fault_status === 'recovered_unhandled'" type="warning" :closable="false" show-icon
        title="该故障已恢复但未登记处置，补录后将从「已恢复未登记」转为「已处理」，恢复时间保持不变。" class="dispose-alert" />
      <el-form label-width="86px" label-position="top">
        <el-form-item label="根因（可选）">
          <el-input v-model="disposeForm.root_cause" maxlength="1000" placeholder="例如：磁盘日志未清理 / 业务流量突增" />
        </el-form-item>
        <el-form-item label="处置措施（必填）">
          <el-input v-model="disposeForm.action" type="textarea" :rows="3" maxlength="2000" show-word-limit
            placeholder="记录已执行或计划执行的处置动作" />
        </el-form-item>
        <el-form-item label="验证说明（可选）">
          <el-input v-model="disposeForm.verify_note" maxlength="1000" placeholder="例如：观察 10 分钟指标恢复正常" />
        </el-form-item>
        <el-form-item v-if="disposeForm.fault_status !== 'recovered_unhandled'" label="处置进度">
          <el-checkbox v-model="disposeForm.completed">措施已执行完成，等待巡检结果恢复（待恢复）</el-checkbox>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="disposeVisible = false">取消</el-button>
        <el-button v-if="disposeForm.case_id && disposeForm.fault_status !== 'recovered_unhandled' && isAdmin" type="danger" plain :loading="disposeSaving" @click="handleDismiss">忽略该故障</el-button>
        <el-button type="primary" :loading="disposeSaving" @click="submitDispose">保存</el-button>
      </template>
    </el-dialog>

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
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, Search, MagicStick, Setting, WarningFilled, ArrowDown, QuestionFilled, Select } from '@element-plus/icons-vue'
import { reportAPI } from '@/api/reports'
import { noiseRuleAPI } from '@/api/settings'
import type { ArtifactRef, PatrolIssue, ZabbixProblem, ZabbixResolvedProblem, ZabbixProblemHost, ZabbixProblemAIResponse, ZabbixProblemGroup,
  ProblemSummaryItem, ProblemSummaryResponse, ProblemSummaryFollowupToolCall,
  PatrolFaultCase, ResolvedFaultItem, FaultSyncState } from '@/api/types'
import { zabbixAiCache, aiCacheConfig, isStale, riskLabel } from '@/store/zabbixAiCache'
import AiSuggestionCard from '@/components/AiSuggestionCard.vue'
import AiArtifactCard from '@/components/AiArtifactCard.vue'
import AiArtifactPreviewDialog from '@/components/AiArtifactPreviewDialog.vue'
import { sanitizeHtml } from '@/utils/sanitize'
import { downloadWithAuth } from '@/utils/download'
import { useTimeFormat } from '@/composables/useTimeFormat'
import { useAuthStore } from '@/store/auth'

const { formatTs } = useTimeFormat()
const router = useRouter()
const authStore = useAuthStore()
const isAdmin = computed(() => authStore.isAdmin)
const canOperate = computed(() => ['admin', 'operator'].includes(authStore.role))

const loading = ref(false)
const updatedAt = ref<Date | null>(null)
const updatedAtText = computed(() => updatedAt.value
  ? updatedAt.value.toLocaleTimeString('zh-CN', { hour12: false })
  : '')
const zabbixLoading = ref(false)
const tableLoading = computed(() => loading.value || zabbixLoading.value)
const patrolError = ref('')
const zabbixError = ref('')
const resolvedLoading = ref(false)
const resolvedError = ref('')
const resolvedTableLoading = computed(() => loading.value || resolvedLoading.value)
const loadErrors = computed(() => [patrolError.value, zabbixError.value, resolvedError.value].filter(Boolean))
type ActiveTab = 'active' | 'resolved'
const activeTab = ref<ActiveTab>('active')
const resolvedDays = ref(7)
const resolvedSource = ref<'all' | 'patrol' | 'zabbix'>('all')
const resolvedPage = ref(1)
const resolvedPageSize = ref(50)
const resolvedTotal = ref(0)
const resolvedItems = ref<ResolvedFaultItem[]>([])
const resolvedStats = ref<{ patrol_count: number; zabbix_count: number; total: number; mttr_seconds: number | null }>({
  patrol_count: 0, zabbix_count: 0, total: 0, mttr_seconds: null,
})
const resolvedSync = ref<FaultSyncState>({
  cursor_clock: 0, backfill_done: false, status: 'idle', last_error: '', last_synced_at: '', total_events: null,
})
const syncLoading = ref(false)
const activePage = ref(1)
const activePageSize = ref(50)

interface ZabbixGroup {
  name: string
  severity: number
  severity_label?: string
  count: number
  hosts: ZabbixProblemHost[]
  events: { eventid: string; clock: number; acknowledged: boolean }[]
  firstClock: number
  lastClock: number
  acknowledgedCount: number
  noise: boolean
}
interface UnifiedRaw {
  host_name?: string
  task_name?: string
  check_name?: string
  current_value?: string | number
  alert_count?: number
  count?: number
  acknowledgedCount?: number
  hosts?: ZabbixProblemHost[]
  noise?: boolean
  name?: string
  severity?: string | number
  severity_label?: string
  lastClock?: number
  triggered_at?: string
  duration_hours?: number | null
  is_resolved?: boolean
  suggestion?: string
  ai_suggestion?: string
  suggestion_source?: string
  source_key?: string
  host_id?: number | null
  item_key?: string
  instance?: string
  fault_case_id?: number | null
  fault_status?: string
  fault_owner?: string
  fault_action?: string
  fault_root_cause?: string
  fault_verify_note?: string
  fault_disposed_at?: string
}
const patrolIssues = ref<PatrolIssue[]>([])
const zabbixProblems = ref<ZabbixProblem[]>([])
const problemGroups = ref<ZabbixProblemGroup[]>([])
const selectedGroupIds = ref<string[]>([])

// ─── 噪音规则（巡检与 Zabbix 共用同一套规则与口径）───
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
const settingsOpen = ref(false)
function openNoiseConfig() {
  settingsOpen.value = false
  noiseRulesDraft.value = [...noiseRules.value]
  noiseInput.value = ''
  noiseCfgVisible.value = true
}
function addNoiseRule() {
  const v = noiseInput.value.trim()
  if (v && !noiseRulesDraft.value.includes(v)) noiseRulesDraft.value.push(v)
  noiseInput.value = ''
}
function removeNoiseRule(i: number) { noiseRulesDraft.value.splice(i, 1) }
async function saveNoiseRules() {
  noiseSaving.value = true
  try {
    const r = await noiseRuleAPI.put(noiseRulesDraft.value)
    noiseRules.value = Array.isArray(r.rules) ? r.rules : [...noiseRulesDraft.value]
    noiseCfgVisible.value = false
  } catch (e) {
    console.error('saveNoiseRules failed', e)
    ElMessage.error('噪音规则保存失败，请稍后重试')
  } finally { noiseSaving.value = false }
}

// ─── Zabbix 按问题名聚合 ───
const zabbixGroups = computed<ZabbixGroup[]>(() => {
  const groups: Record<string, {
    name: string; severity: number; severity_label?: string; count: number
    hosts: Map<string | undefined, ZabbixProblemHost>
    events: { eventid: string; clock: number; acknowledged: boolean }[]
    firstClock: number; lastClock: number; acknowledgedCount: number
  }> = {}
  for (const p of zabbixProblems.value) {
    const key = p.name
    if (!groups[key]) groups[key] = {
      name: p.name, severity: Number(p.severity), severity_label: p.severity_label,
      count: 0, hosts: new Map(), events: [], firstClock: p.clock, lastClock: p.clock, acknowledgedCount: 0,
    }
    const g = groups[key]
    g.count += 1
    for (const h of (p.hosts || [])) { if (h && h.name) g.hosts.set(h.hostid, { hostid: h.hostid, name: h.name }) }
    g.events.push({ eventid: String(p.eventid), clock: p.clock, acknowledged: !!p.acknowledged })
    if (p.clock < g.firstClock) g.firstClock = p.clock
    if (p.clock > g.lastClock) g.lastClock = p.clock
    if (p.acknowledged) g.acknowledgedCount += 1
  }
  return Object.values(groups).map((g) => ({
    name: g.name, severity: g.severity, severity_label: g.severity_label, count: g.count,
    hosts: Array.from(g.hosts.values()),
    events: g.events.sort((a, b) => b.clock - a.clock),
    firstClock: g.firstClock, lastClock: g.lastClock, acknowledgedCount: g.acknowledgedCount,
    noise: isNoise(g.name),
  })).sort((a, b) => b.count - a.count)
})
const noisyGroups = computed(() => zabbixGroups.value.filter((g) => g.noise))
const nonNoiseGroups = computed(() => zabbixGroups.value.filter((g) => !g.noise))

// ─── 统一归一化 ───
interface UnifiedRow {
  key: string
  source: 'patrol' | 'zabbix'
  level: 'crit' | 'high' | 'warn' | 'info'
  levelLabel: string
  title: string
  subtitle: string
  timeText: string
  timeValue: number
  hostsText: string
  searchText: string
  raw: UnifiedRaw
}

function parseTimeValue(value?: string | null): number {
  if (!value || value === '—') return 0
  const m = value.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/)
  if (m) {
    return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]),
      Number(m[4]), Number(m[5]), Number(m[6] || 0)).getTime()
  }
  const ms = Date.parse(value)
  return Number.isFinite(ms) ? ms : 0
}

const patrolLevel = (sev: string): UnifiedRow['level'] =>
  sev === 'critical' ? 'crit' : sev === 'error' ? 'high' : 'warn'
const zabbixLevel = (sev: number): UnifiedRow['level'] =>
  sev >= 4 ? 'crit' : sev === 3 ? 'high' : sev === 2 ? 'warn' : 'info'
const LEVEL_RANK: Record<string, number> = { crit: 0, high: 1, warn: 2, info: 3 }

// ─── 已处理故障（本地巡检处置 + 本地 Zabbix 恢复历史，服务端分页）───
function formatDuration(seconds?: number | null) {
  const s = Math.max(0, Math.round(Number(seconds) || 0))
  if (s < 60) return `${s} 秒`
  if (s < 3600) return `${Math.floor(s / 60)} 分钟`
  if (s < 86400) return `${(s / 3600).toFixed(1)} 小时`
  return `${(s / 86400).toFixed(1)} 天`
}
function durationText(seconds?: number | null) {
  return seconds == null ? '—' : formatDuration(seconds)
}
const FAULT_STATUS_LABELS: Record<string, string> = {
  pending: '待处置',
  disposing: '处置中',
  pending_recovery: '待恢复',
  handled: '已处理',
  recovered_unhandled: '已恢复未登记',
  dismissed: '已忽略',
}
function faultStatusLabel(status?: string) {
  return FAULT_STATUS_LABELS[status || 'pending'] || (status || '待处置')
}
function actionSummary(action?: string) {
  const text = (action || '').trim()
  if (!text) return '未登记措施'
  return text.length > 24 ? text.slice(0, 24) + '…' : text
}
const resolvedKeyword = ref('')
const resolvedLevelFilter = ref<'all' | UnifiedRow['level']>('all')
const averageMttrText = computed(() => {
  const v = resolvedStats.value.mttr_seconds
  return v == null ? '—' : formatDuration(v)
})

const unifiedAll = computed<UnifiedRow[]>(() => {
  const rows: UnifiedRow[] = []
  for (const i of patrolIssues.value) {
    rows.push({
      key: `patrol-${i.id}`,
      source: 'patrol',
      level: patrolLevel(i.severity),
      levelLabel: i.severity_label || '警告',
      title: i.description,
      subtitle: `巡检模板：${i.task_name || '—'}`,
      timeText: i.triggered_at || '—',
      timeValue: parseTimeValue(i.triggered_at),
      hostsText: i.host_name || '',
      searchText: [i.description, i.host_name, i.check_name, i.task_name, i.suggestion, i.ai_suggestion].filter(Boolean).join(' ').toLowerCase(),
      raw: i,
    })
  }
  for (const g of zabbixGroups.value) {
    const hostsText = (g.hosts || []).map((h) => h.name).join('、')
    rows.push({
      key: `zabbix-${g.name}`,
      source: 'zabbix',
      level: zabbixLevel(g.severity),
      levelLabel: g.severity_label || '未知',
      title: g.name,
      subtitle: `Zabbix 告警 · ${g.count} 条活跃 · 影响主机 ${g.hosts.length} 台`,
      timeText: formatTs(g.lastClock),
      timeValue: Number(g.lastClock || 0) * 1000,
      hostsText,
      searchText: [g.name, g.severity_label, hostsText].filter(Boolean).join(' ').toLowerCase(),
      raw: { ...g },
    })
  }
  return rows.sort((a, b) => {
    const t = b.timeValue - a.timeValue
    if (t !== 0) return t
    const r = (LEVEL_RANK[a.level] ?? 9) - (LEVEL_RANK[b.level] ?? 9)
    if (r !== 0) return r
    const c = (b.raw.count ?? b.raw.alert_count ?? 0) - (a.raw.count ?? a.raw.alert_count ?? 0)
    if (c !== 0) return c
    return a.title.localeCompare(b.title, 'zh-Hans-CN')
  })
})

const patrolRows = computed(() => unifiedAll.value.filter((r) => r.source === 'patrol'))
// 统计口径与 Zabbix 界面一致：按活跃 problem 原始条数计数（表格仍按问题名聚合展示）。
const zabbixActiveCount = computed(() => zabbixProblems.value.length)
const totalProblemCount = computed(() => patrolRows.value.length + zabbixActiveCount.value)
const highRiskCount = computed(() =>
  unifiedAll.value.filter((r) => r.level === 'crit' || r.level === 'high').length)

// ─── 筛选 ───
const keyword = ref('')
const sourceFilter = ref<'all' | 'patrol' | 'zabbix'>('all')
const levelFilter = ref<'all' | UnifiedRow['level']>('all')
const showNoise = ref(false)

const filteredRows = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return unifiedAll.value.filter((r) => {
    if (!showNoise.value && r.source === 'zabbix' && r.raw.noise) return false
    if (sourceFilter.value !== 'all' && r.source !== sourceFilter.value) return false
    if (levelFilter.value !== 'all' && r.level !== levelFilter.value) return false
    if (q && !r.searchText.includes(q)) return false
    return true
  })
})
const pagedRows = computed(() => {
  const start = (activePage.value - 1) * activePageSize.value
  return filteredRows.value.slice(start, start + activePageSize.value)
})
watch([keyword, levelFilter, sourceFilter, showNoise], () => { activePage.value = 1 })
watch([activePageSize, () => filteredRows.value.length], () => {
  const max = Math.max(1, Math.ceil(filteredRows.value.length / activePageSize.value))
  if (activePage.value > max) activePage.value = max
})

// ─── 选择与表头排序（前五列：来源/级别/问题描述/主机对象/数值次数）───
const selectedRows = ref<UnifiedRow[]>([])
const summaryTargetRows = computed(() => selectedRows.value.length ? selectedRows.value : filteredRows.value)
function onSelectionChange(rows: UnifiedRow[]) { selectedRows.value = rows }
function clearSelection() {
  tableRef.value?.clearSelection()
  selectedRows.value = []
}
const sourceText = (r: UnifiedRow) => r.source === 'patrol' ? '巡检报告' : 'Zabbix'
const sortBySource = (a: UnifiedRow, b: UnifiedRow) => sourceText(a).localeCompare(sourceText(b))
const sortByTime = (a: UnifiedRow, b: UnifiedRow) => a.timeValue - b.timeValue
const sortByLevel = (a: UnifiedRow, b: UnifiedRow) =>
  (LEVEL_RANK[a.level] ?? 9) - (LEVEL_RANK[b.level] ?? 9) || sortByTitle(a, b)
const sortByTitle = (a: UnifiedRow, b: UnifiedRow) => a.title.localeCompare(b.title, 'zh-Hans-CN')
const sortByHosts = (a: UnifiedRow, b: UnifiedRow) => a.hostsText.localeCompare(b.hostsText, 'zh-Hans-CN')
const rowMetric = (r: UnifiedRow) => Number(r.source === 'patrol' ? (r.raw.alert_count ?? 0) : (r.raw.count ?? 0)) || 0
const sortByValue = (a: UnifiedRow, b: UnifiedRow) => rowMetric(a) - rowMetric(b) || sortByTitle(a, b)
const aiAllTargets = computed<ZabbixGroup[]>(() => {
  const visibleNames = new Set(filteredRows.value
    .filter((r) => r.source === 'zabbix' && !r.raw.noise)
    .map((r) => r.title))
  return nonNoiseGroups.value.filter((g) => visibleNames.has(g.name))
})
// 已分析/未分析数量与批量分析目标一致：仅统计当前筛选的非噪音 Zabbix 告警，
// 缓存缺失、失败或超过 TTL 均视为未分析。定时刷新 now 以让过期状态自动更新。
const aiCacheNow = ref(Date.now())
let aiCacheTimer: ReturnType<typeof setInterval> | undefined
const aiAnalyzedCount = computed(() => {
  const ttlMs = Math.max(1, aiCacheConfig.ttlMinutes || 10) * 60_000
  const now = aiCacheNow.value
  return aiAllTargets.value.filter((g) => {
    const e = zabbixAiCache[g.name]
    return !!e && !e.error && typeof e.ts === 'number' && now - e.ts <= ttlMs
  }).length
})
const aiUnanalyzedCount = computed(() => aiAllTargets.value.length - aiAnalyzedCount.value)
function resetActiveFilters() {
  keyword.value = ''
  levelFilter.value = 'all'
  sourceFilter.value = 'all'
}
function resetResolvedFilters() {
  resolvedKeyword.value = ''
  resolvedLevelFilter.value = 'all'
  resolvedSource.value = 'all'
  resolvedPage.value = 1
}
watch(filteredRows, (rows) => {
  if (!selectedRows.value.length) return
  const visible = new Set(rows.map((r) => r.key))
  if (selectedRows.value.some((r) => !visible.has(r.key))) {
    clearSelection()
    ElMessage.info('筛选条件变化导致已选问题被隐藏，已清空选择')
  }
})

// ─── 深度分析：分析已选问题，未选时分析当前筛选结果 ───
const aiDrawerVisible = ref(false)
const summaryLoading = ref(false)
const summaryContinuing = ref(false)
const summaryError = ref('')
const summaryScopeText = ref('')
const summaryResult = ref<ProblemSummaryResponse | null>(null)
const summaryFormats = ref<string[]>(['md', 'html'])
const summaryCache = new Map<string, { result: ProblemSummaryResponse; ts: number }>()
let summaryRows: UnifiedRow[] = []
let summarySeq = 0

function summaryCacheKey(items: ProblemSummaryItem[]) {
  return JSON.stringify({ items, formats: summaryFormats.value })
}

// ─── AI Artifact：文件卡片、跨会话历史、安全预览 ───
const historyArtifacts = ref<ArtifactRef[]>([])
const historyArtifactsLoading = ref(false)
const previewVisible = ref(false)
const previewArtifact = ref<ArtifactRef | null>(null)
const previewHtml = ref('')
const previewType = ref('')
const previewLoading = ref(false)
const previewError = ref('')
let previewSeq = 0
async function loadArtifactHistory() {
  if (historyArtifactsLoading.value) return
  historyArtifactsLoading.value = true
  try {
    const res = await reportAPI.listArtifacts({ limit: 20 })
    historyArtifacts.value = res.items || []
  } catch {
    // 历史文件加载失败不影响当前分析展示
  } finally {
    historyArtifactsLoading.value = false
  }
}
function downloadArtifact(artifact: ArtifactRef) {
  void downloadWithAuth(
    `/reports/artifacts/${encodeURIComponent(artifact.id)}/download`,
    localStorage.getItem('patrol_token') || '',
    artifact.filename,
  )
}
async function openArtifactPreview(artifact: ArtifactRef) {
  const seq = ++previewSeq
  previewArtifact.value = artifact
  previewHtml.value = ''
  previewType.value = ''
  previewError.value = ''
  previewLoading.value = true
  previewVisible.value = true
  try {
    const res = await reportAPI.previewArtifact(artifact.id)
    if (seq !== previewSeq) return
    previewHtml.value = res.html || ''
    previewType.value = res.preview_type || artifact.preview?.type || ''
    if (!previewHtml.value) previewError.value = '文件预览内容为空'
  } catch (e: unknown) {
    if (seq !== previewSeq) return
    const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
    previewError.value = (typeof detail === 'string' && detail)
      ? detail
      : '文件预览失败，文件可能已过期或不存在'
  } finally {
    if (seq === previewSeq) previewLoading.value = false
  }
}

const DRAWER_DEFAULT_WIDTH = 720
const DRAWER_MIN_WIDTH = 480
const DRAWER_MAX_WIDTH = 1100
const DRAWER_STORAGE_KEY = 'fault-analysis-ai-drawer-width'
function readDrawerWidth() {
  try {
    const raw = localStorage.getItem(DRAWER_STORAGE_KEY)
    const value = raw ? Number(raw) : NaN
    if (Number.isFinite(value)) {
      return Math.max(DRAWER_MIN_WIDTH, Math.min(DRAWER_MAX_WIDTH, Math.round(value)))
    }
  } catch {
    // 隐私模式或存储不可用时使用默认宽度
  }
  return DRAWER_DEFAULT_WIDTH
}
function persistDrawerWidth() {
  try {
    const width = Math.max(DRAWER_MIN_WIDTH, Math.min(DRAWER_MAX_WIDTH, Math.round(drawerWidth.value)))
    localStorage.setItem(DRAWER_STORAGE_KEY, String(width))
  } catch {
    // 忽略存储异常，不影响当前会话拖拽
  }
}
const drawerWidth = ref(readDrawerWidth())
const drawerFullscreen = ref(false)
const drawerResizing = ref(false)
const windowWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 1440)
const drawerIsMobile = computed(() => windowWidth.value < 768)
const drawerMaxWidth = computed(() => Math.min(DRAWER_MAX_WIDTH, Math.floor(windowWidth.value * 0.92)))
const drawerClampedWidth = computed(() =>
  Math.max(DRAWER_MIN_WIDTH, Math.min(drawerWidth.value, Math.max(DRAWER_MIN_WIDTH, drawerMaxWidth.value))))
const drawerSize = computed(() => {
  if (drawerFullscreen.value) return '100vw'
  if (drawerIsMobile.value) return '96vw'
  return `${drawerClampedWidth.value}px`
})
const drawerResizeRight = computed(() => `calc(${drawerClampedWidth.value}px - 4px)`)
let resizeStartX = 0
let resizeStartWidth = DRAWER_DEFAULT_WIDTH
function startDrawerResize(event: PointerEvent) {
  if (drawerIsMobile.value || drawerFullscreen.value || event.button !== 0) return
  event.preventDefault()
  drawerResizing.value = true
  resizeStartX = event.clientX
  resizeStartWidth = drawerClampedWidth.value
  document.body.classList.add('drawer-resizing')
  window.addEventListener('pointermove', onDrawerResizeMove)
  window.addEventListener('pointerup', stopDrawerResize)
  window.addEventListener('pointercancel', stopDrawerResize)
}
function onDrawerResizeMove(event: PointerEvent) {
  if (!drawerResizing.value) return
  const maxWidth = Math.max(DRAWER_MIN_WIDTH, drawerMaxWidth.value)
  const nextWidth = resizeStartWidth + (resizeStartX - event.clientX)
  drawerWidth.value = Math.round(Math.max(DRAWER_MIN_WIDTH, Math.min(nextWidth, maxWidth)))
}
function stopDrawerResize() {
  if (!drawerResizing.value) return
  drawerResizing.value = false
  document.body.classList.remove('drawer-resizing')
  window.removeEventListener('pointermove', onDrawerResizeMove)
  window.removeEventListener('pointerup', stopDrawerResize)
  window.removeEventListener('pointercancel', stopDrawerResize)
  persistDrawerWidth()
}
function resetDrawerWidth() {
  drawerWidth.value = DRAWER_DEFAULT_WIDTH
  persistDrawerWidth()
}
function toggleDrawerFullscreen() {
  drawerFullscreen.value = !drawerFullscreen.value
}
function onWindowResize() {
  windowWidth.value = window.innerWidth
  if (drawerResizing.value && drawerIsMobile.value) stopDrawerResize()
}
watch(aiDrawerVisible, (visible) => {
  if (visible) {
    void loadArtifactHistory()
    return
  }
  stopDrawerResize()
  drawerFullscreen.value = false
  previewVisible.value = false
  previewSeq += 1
})

interface FollowupDraft {
  id: number
  file: File
  name: string
  size: number
  isImage: boolean
  previewUrl: string
}
interface FollowupSentAttachment {
  name: string
  isImage: boolean
  previewUrl: string
}
interface FollowupMessage {
  id: number
  role: 'user' | 'assistant'
  content: string
  html?: string
  attachments?: FollowupSentAttachment[]
  toolCalls?: ProblemSummaryFollowupToolCall[]
  truncated?: boolean
  finishReason?: string
  truncatedReason?: string
  artifacts?: ArtifactRef[]
}
const FOLLOWUP_MAX_FILES = 4
const FOLLOWUP_MAX_IMAGES = 3
const FOLLOWUP_MAX_IMAGE_BYTES = 5 * 1024 * 1024
const FOLLOWUP_MAX_TEXT_BYTES = 2 * 1024 * 1024
const FOLLOWUP_IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/webp', 'image/gif'])
const FOLLOWUP_IMAGE_EXTS = new Set(['.png', '.jpg', '.jpeg', '.webp', '.gif'])
const FOLLOWUP_TEXT_EXTS = new Set([
  '.txt', '.log', '.md', '.csv', '.json', '.yaml', '.yml', '.xml',
  '.conf', '.ini', '.properties', '.sql', '.sh', '.py', '.js', '.ts', '.html', '.css',
])
const followupQuestion = ref('')
const followupDrafts = ref<FollowupDraft[]>([])
const followupMessages = ref<FollowupMessage[]>([])
const visibleHistoryArtifacts = computed(() => {
  const currentIds = new Set<string>()
  for (const a of summaryResult.value?.artifacts || []) currentIds.add(a.id)
  for (const m of followupMessages.value) {
    for (const a of m.artifacts || []) currentIds.add(a.id)
  }
  return historyArtifacts.value.filter((a) => !currentIds.has(a.id))
})
const followupLoading = ref(false)
const followupError = ref('')
const followupHistoryTruncated = ref(false)
const followupConversationId = ref('')
const followupMcpAvailable = ref(false)
const followupFileInput = ref<HTMLInputElement | null>(null)
const followupScrollRef = ref<HTMLElement | null>(null)
const followupPreviewUrls = new Set<string>()
let followupSeq = 0
let followupIdSeed = 0
const canSendFollowup = computed(() =>
  !followupLoading.value && (!!followupQuestion.value.trim() || followupDrafts.value.length > 0))
const lastAssistantMessageId = computed(() => {
  for (let i = followupMessages.value.length - 1; i >= 0; i -= 1) {
    if (followupMessages.value[i].role === 'assistant') return followupMessages.value[i].id
  }
  return 0
})

function followupFileExt(name: string) {
  const idx = name.lastIndexOf('.')
  return idx >= 0 ? name.slice(idx).toLowerCase() : ''
}
function followupIsImage(file: File) {
  return FOLLOWUP_IMAGE_TYPES.has((file.type || '').toLowerCase())
    || FOLLOWUP_IMAGE_EXTS.has(followupFileExt(file.name))
}
function revokeFollowupPreview(url: string) {
  if (!url) return
  URL.revokeObjectURL(url)
  followupPreviewUrls.delete(url)
}
function resetFollowup() {
  followupSeq += 1
  followupLoading.value = false
  followupError.value = ''
  followupHistoryTruncated.value = false
  followupConversationId.value = ''
  followupMcpAvailable.value = false
  followupQuestion.value = ''
  followupDrafts.value = []
  followupMessages.value = []
  for (const url of followupPreviewUrls) URL.revokeObjectURL(url)
  followupPreviewUrls.clear()
  if (aiDrawerVisible.value) void loadArtifactHistory()
}
function scrollFollowupToBottom() {
  void nextTick(() => {
    const el = followupScrollRef.value
    const body = el?.closest('.el-drawer__body') as HTMLElement | null
    if (body) body.scrollTop = body.scrollHeight
  })
}
function openFollowupFilePicker() {
  followupFileInput.value?.click()
}
function addFollowupFile(file: File) {
  if (followupDrafts.value.length >= FOLLOWUP_MAX_FILES) {
    ElMessage.warning(`一次追问最多上传 ${FOLLOWUP_MAX_FILES} 个附件`)
    return
  }
  const ext = followupFileExt(file.name)
  if (followupIsImage(file)) {
    if (followupDrafts.value.filter((d) => d.isImage).length >= FOLLOWUP_MAX_IMAGES) {
      ElMessage.warning(`一次追问最多上传 ${FOLLOWUP_MAX_IMAGES} 张图片`)
      return
    }
    if (file.size > FOLLOWUP_MAX_IMAGE_BYTES) {
      ElMessage.warning(`图片「${file.name}」超过 5MB 限制`)
      return
    }
    const previewUrl = URL.createObjectURL(file)
    followupPreviewUrls.add(previewUrl)
    followupDrafts.value.push({
      id: ++followupIdSeed, file, name: file.name, size: file.size, isImage: true, previewUrl,
    })
    return
  }
  if (FOLLOWUP_TEXT_EXTS.has(ext)) {
    if (file.size > FOLLOWUP_MAX_TEXT_BYTES) {
      ElMessage.warning(`附件「${file.name}」超过 2MB 文本限制`)
      return
    }
    followupDrafts.value.push({
      id: ++followupIdSeed, file, name: file.name, size: file.size, isImage: false, previewUrl: '',
    })
    return
  }
  ElMessage.warning(`「${file.name}」类型不支持：仅支持 PNG/JPG/WEBP/GIF 图片或日志/配置等文本附件`)
}
function onFollowupFilePicked(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  for (const file of files) addFollowupFile(file)
}
function removeFollowupDraft(id: number) {
  const idx = followupDrafts.value.findIndex((d) => d.id === id)
  if (idx < 0) return
  const [removed] = followupDrafts.value.splice(idx, 1)
  if (removed.previewUrl) revokeFollowupPreview(removed.previewUrl)
}
function buildFollowupHistory() {
  // 多带 1 条用于让后端识别「历史已裁剪」；后端最终只保留最近 12 条
  return followupMessages.value.slice(-13).map((m) => {
    let content = m.content || ''
    if (m.role === 'user' && m.attachments?.length) {
      const names = m.attachments.map((a) => a.name).join('、')
      content = content ? `${content}\n[本轮附件：${names}]` : `[本轮附件：${names}]`
    }
    return { role: m.role, content }
  }).filter((m) => m.content)
}
function formatFollowupToolPayload(value: unknown) {
  if (value == null || value === '') return '（空）'
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if (/^[\[{]/.test(trimmed)) {
      try {
        return JSON.stringify(JSON.parse(trimmed), null, 2)
      } catch {
        return value
      }
    }
    return value
  }
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}
function onFollowupKeydown(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
    event.preventDefault()
    void sendFollowup()
  }
}
async function sendFollowup() {
  if (!canSendFollowup.value || !summaryResult.value) return
  const seq = ++followupSeq
  const question = followupQuestion.value.trim()
  const drafts = followupDrafts.value.slice()
  const result = summaryResult.value
  const context = {
    analysis_id: result.analysis_id || '',
    scope: summaryScopeText.value,
    summary: result.detail?.summary || result.suggestion || '',
    risk_level: result.detail?.risk_level || '',
    report_markdown: result.detail?.report_markdown || result.suggestion || '',
    stats: result.stats || null,
    problems: summaryRows.map(toSummaryItem),
    truncated: !!result.truncated,
    finish_reason: result.finish_reason || '',
  }
  const history = buildFollowupHistory()
  const form = new FormData()
  form.append('question', question)
  form.append('context', JSON.stringify(context))
  form.append('history', JSON.stringify(history))
  if (followupConversationId.value) form.append('conversation_id', followupConversationId.value)
  for (const d of drafts) form.append('files', d.file, d.name)

  const userMsg: FollowupMessage = {
    id: ++followupIdSeed,
    role: 'user',
    content: question,
    attachments: drafts.map((d) => ({ name: d.name, isImage: d.isImage, previewUrl: d.previewUrl })),
  }
  followupMessages.value.push(userMsg)
  followupQuestion.value = ''
  followupDrafts.value = []
  followupError.value = ''
  followupLoading.value = true
  scrollFollowupToBottom()

  try {
    const res = await reportAPI.followupSummary(form)
    if (seq !== followupSeq) return
    followupConversationId.value = res.conversation_id || followupConversationId.value
    followupMcpAvailable.value = !!res.mcp_available
    followupHistoryTruncated.value = !!res.history_truncated
    const answer = (res.answer || '').trim()
    followupMessages.value.push({
      id: ++followupIdSeed,
      role: 'assistant',
      content: answer,
      html: res.html || '',
      toolCalls: res.tool_calls || [],
      truncated: !!res.truncated,
      finishReason: res.finish_reason || '',
      truncatedReason: res.truncated_reason || '',
      artifacts: res.artifacts || [],
    })
    if (!answer) followupError.value = 'AI 未返回有效回答，请重试'
  } catch (e: unknown) {
    if (seq !== followupSeq) return
    followupMessages.value = followupMessages.value.filter((m) => m.id !== userMsg.id)
    followupQuestion.value = question
    followupDrafts.value = drafts
    const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
    followupError.value = (typeof detail === 'string' && detail)
      ? detail
      : '追问失败，请检查系统设置中的 AI 模型配置或稍后重试'
  } finally {
    if (seq === followupSeq) {
      followupLoading.value = false
      scrollFollowupToBottom()
    }
  }
}

function continueFollowup() {
  if (followupLoading.value) return
  followupQuestion.value = '请从你上一条回答被截断的位置继续输出剩余内容，不要重复已经输出的内容。'
  void sendFollowup()
}

function toSummaryItem(row: UnifiedRow): ProblemSummaryItem {
  const raw = row.raw
  if (row.source === 'patrol') {
    const context = [
      raw.task_name ? `模板：${raw.task_name}` : '',
      raw.check_name ? `指标：${raw.check_name}` : '',
    ].filter(Boolean).join(' · ')
    const value = [
      raw.current_value != null && raw.current_value !== '' ? `当前值 ${raw.current_value}` : '',
      raw.alert_count != null ? `近7天出现 ${raw.alert_count} 次` : '',
    ].filter(Boolean).join(' · ')
    return {
      source: 'patrol', title: row.title, level: row.level, level_label: row.levelLabel,
      hosts: row.hostsText, value, context, time: row.timeText,
    }
  }
  const count = raw.count ?? 1
  return {
    source: 'zabbix', title: row.title, level: row.level, level_label: row.levelLabel,
    hosts: row.hostsText,
    value: `重复 ×${count}，已确认 ${raw.acknowledgedCount ?? 0}/${count}`,
    context: `影响主机 ${raw.hosts?.length ?? 0} 台`,
    time: row.timeText,
  }
}

function makeScopeText(rows: UnifiedRow[], selectedMode: boolean) {
  const patrol = rows.filter((r) => r.source === 'patrol').length
  const zabbix = rows.length - patrol
  const prefix = selectedMode ? '已选问题' : '当前筛选结果'
  return `${prefix} ${rows.length} 条（巡检报告 ${patrol} · Zabbix ${zabbix}）`
}

async function requestSummary(rows: UnifiedRow[], scope: string, force = false) {
  const seq = ++summarySeq
  summaryContinuing.value = false
  const items = rows.map(toSummaryItem)
  const sig = summaryCacheKey(items)
  const cached = summaryCache.get(sig)
  const ttlMs = Math.max(1, aiCacheConfig.ttlMinutes || 10) * 60_000
  if (!force && cached && Date.now() - cached.ts <= ttlMs) {
    if (summaryResult.value !== cached.result) resetFollowup()
    summaryScopeText.value = scope
    summaryResult.value = cached.result
    summaryError.value = ''
    summaryLoading.value = false
    void loadArtifactHistory()
    return
  }
  resetFollowup()
  summaryScopeText.value = scope
  summaryLoading.value = true
  summaryError.value = ''
  summaryResult.value = null
  try {
    const res = await reportAPI.summarizeProblems({
      problems: items,
      scope,
      formats: summaryFormats.value,
    })
    if (seq !== summarySeq) return
    const result: ProblemSummaryResponse = {
      ...res,
      suggestion: res.suggestion || res.detail?.summary || 'AI 未返回有效汇总',
      detail: res.detail || null,
      stats: res.stats,
    }
    summaryResult.value = result
    summaryCache.set(sig, { result, ts: Date.now() })
    void loadArtifactHistory()
  } catch (e: unknown) {
    if (seq !== summarySeq) return
    const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
    summaryError.value = (typeof detail === 'string' && detail)
      ? detail
      : '整体分析生成失败，请检查系统设置中的 AI 模型配置或稍后重试'
  } finally {
    if (seq === summarySeq) summaryLoading.value = false
  }
}

async function continueSummary() {
  if (!summaryResult.value || !summaryRows.length || summaryContinuing.value) return
  const report = (summaryResult.value.detail?.report_markdown || '').trim()
  if (!report) {
    ElMessage.warning('当前结果缺少可续写的报告正文，请重新生成')
    return
  }
  const risk = (summaryResult.value.detail?.risk_level || '').trim()
  const previous = risk ? `风险等级：${risk}\n\n${report}` : report
  const seq = summarySeq
  summaryContinuing.value = true
  try {
    const items = summaryRows.map(toSummaryItem)
    const res = await reportAPI.summarizeProblems({
      problems: items,
      continue_from: previous,
      scope: summaryScopeText.value,
      formats: summaryFormats.value,
    })
    if (seq !== summarySeq) return
    const result: ProblemSummaryResponse = {
      ...res,
      suggestion: res.suggestion || res.detail?.summary || 'AI 未返回有效汇总',
      detail: res.detail || null,
      stats: res.stats,
    }
    summaryResult.value = result
    summaryCache.set(summaryCacheKey(items), { result, ts: Date.now() })
    void loadArtifactHistory()
  } catch (e: unknown) {
    if (seq !== summarySeq) return
    const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
    ElMessage.error((typeof detail === 'string' && detail)
      ? detail
      : '继续生成失败，请检查系统设置中的 AI 模型配置或稍后重试')
  } finally {
    if (seq === summarySeq) summaryContinuing.value = false
  }
}

function openSummary() {
  const rows = summaryTargetRows.value.slice()
  if (!rows.length) {
    ElMessage.info('当前没有问题可汇总，请先调整筛选条件或选择问题')
    return
  }
  summaryRows = rows
  aiDrawerVisible.value = true
  void requestSummary(rows, makeScopeText(rows, selectedRows.value.length > 0))
}
function refreshSummary() {
  if (!summaryRows.length) return
  void requestSummary(summaryRows, summaryScopeText.value, true)
}

onBeforeUnmount(() => {
  if (aiCacheTimer) clearInterval(aiCacheTimer)
  if (resolvedKeywordTimer) clearTimeout(resolvedKeywordTimer)
  followupSeq += 1
  stopDrawerResize()
  window.removeEventListener('resize', onWindowResize)
  for (const url of followupPreviewUrls) URL.revokeObjectURL(url)
  followupPreviewUrls.clear()
})

// ─── Zabbix AI 分析（单条/批量） ───
const aiLoading = ref<Record<string, boolean>>({})
const aiAllLoading = ref(false)
const aiAllDone = ref(0)
const aiAllTotal = ref(0)
const aiAllCancelled = ref(false)
const aiProgressPercent = computed(() =>
  aiAllTotal.value ? Math.round((aiAllDone.value / aiAllTotal.value) * 100) : 0)
function cancelAiAll() { aiAllCancelled.value = true }

function cacheAiSuccess(id: string, r: ZabbixProblemAIResponse) {
  zabbixAiCache[id] = { suggestion: r.suggestion || 'AI 未返回有效建议', detail: r.detail || null, ts: Date.now() }
}
function cacheAiError(id: string, e: unknown) {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  zabbixAiCache[id] = { suggestion: (typeof detail === 'string' && detail) ? detail : 'AI 分析失败，请检查系统设置中的 AI 模型配置', detail: null, ts: Date.now(), error: true }
}
async function runZabbixAi(g: ZabbixGroup) {
  const id = g.name
  if (aiLoading.value[id]) return
  aiLoading.value[id] = true
  try {
    const r = await reportAPI.analyzeZabbixProblem({
      name: g.name, severity_label: g.severity_label || '', hosts: g.hosts || [], count: g.count || 1,
    })
    cacheAiSuccess(id, r)
  } catch (e: unknown) { cacheAiError(id, e) }
  finally { aiLoading.value[id] = false }
}

async function runAiAll(opts?: { staleOnly?: boolean }) {
  const skippedNoise = noisyGroups.value.length
  const todo = aiAllTargets.value.filter((g) => {
    const id = g.name
    if (opts?.staleOnly) return isStale(id)
    return !zabbixAiCache[id] || !!zabbixAiCache[id].error
  })
  if (!todo.length) {
    if (opts?.staleOnly) ElMessage.info('当前筛选结果中无过期的分析结果')
    else ElMessage.info('当前筛选结果中的 Zabbix 真实告警均已分析')
    return
  }
  aiAllCancelled.value = false
  aiAllLoading.value = true; aiAllTotal.value = todo.length; aiAllDone.value = 0
  let failedCount = 0
  let stopped = false
  for (const g of todo) {
    if (aiAllCancelled.value) { stopped = true; break }
    const id = g.name; aiLoading.value[id] = true
    try {
      const r = await reportAPI.analyzeZabbixProblem({
        name: g.name, severity_label: g.severity_label || '', hosts: g.hosts || [], count: g.count || 1,
      })
      cacheAiSuccess(id, r)
    } catch (e: unknown) { cacheAiError(id, e); failedCount++ }
    finally { aiLoading.value[id] = false; aiAllDone.value++ }
  }
  aiAllLoading.value = false
  aiAllCancelled.value = false
  const noiseSuffix = skippedNoise ? `（已跳过 ${skippedNoise} 组噪音）` : ''
  if (stopped) {
    ElMessage.info(`已停止分析：完成 ${aiAllDone.value}/${aiAllTotal.value} 组${noiseSuffix}`)
    return
  }
  if (failedCount) {
    ElMessage.warning(`AI 分析完成：成功 ${aiAllTotal.value - failedCount} 组，失败 ${failedCount} 组${noiseSuffix}`)
  } else {
    ElMessage.success(`已完成 ${aiAllTotal.value} 组真实告警的 AI 分析${noiseSuffix}`)
  }
}

function maybeAutoTrigger() {
  if (!aiCacheConfig.autoTrigger) return
  for (const g of nonNoiseGroups.value) {
    const id = g.name
    if (aiLoading.value[id]) continue
    if (isStale(id)) runZabbixAi(g)
  }
}
watch(() => aiCacheConfig.autoTrigger, (v) => { if (v) maybeAutoTrigger() })

const tableRef = ref<{ toggleRowExpansion(row: UnifiedRow, expanded?: boolean): void; clearSelection(): void; toggleRowSelection(row: UnifiedRow, selected?: boolean): void } | null>(null)
const resolvedTableRef = ref<{ toggleRowExpansion(row: ResolvedFaultItem, expanded?: boolean): void } | null>(null)
function shouldIgnoreRowClick(column: { type?: string } | undefined, event: Event) {
  if (column?.type === 'selection' || column?.type === 'expand') return true
  const target = event.target as HTMLElement | null
  return !!target?.closest('button, a, input, .el-checkbox, .el-switch, .el-table__expand-icon')
}
function onActiveRowClick(row: UnifiedRow, column: { type?: string } | undefined, event: Event) {
  if (shouldIgnoreRowClick(column, event)) return
  tableRef.value?.toggleRowExpansion(row)
}
function onResolvedRowClick(row: ResolvedFaultItem, column: { type?: string } | undefined, event: Event) {
  if (shouldIgnoreRowClick(column, event)) return
  resolvedTableRef.value?.toggleRowExpansion(row)
}
function analyzeRow(row: UnifiedRow) {
  tableRef.value?.toggleRowExpansion(row, true)
  if (row.source === 'zabbix') runZabbixAi(row.raw as ZabbixGroup)
}

// ─── 批量处置 ───
const selectedPatrolRows = computed(() => selectedRows.value.filter((r) => r.source === 'patrol'))
const filteredPatrolRows = computed(() => filteredRows.value.filter((r) => r.source === 'patrol'))
const extraSimilarRows = computed(() => {
  const chosen = new Set(selectedPatrolRows.value.map((r) => String((r.raw as PatrolIssue).check_name || '')))
  const keys = new Set(selectedPatrolRows.value.map((r) => r.key))
  if (!chosen.size) return []
  return filteredPatrolRows.value.filter((r) => !keys.has(r.key)
    && chosen.has(String((r.raw as PatrolIssue).check_name || '')))
})
const batchTargetRows = computed(() => batchForm.value.includeSimilar
  ? [...selectedPatrolRows.value, ...extraSimilarRows.value]
  : selectedPatrolRows.value)
const batchDisposeVisible = ref(false)
const batchDisposeSaving = ref(false)
const batchForm = ref({
  root_cause: '', action: '', verify_note: '', completed: false, includeSimilar: true,
})
function selectFilteredPatrol() {
  tableRef.value?.clearSelection()
  for (const row of filteredPatrolRows.value) tableRef.value?.toggleRowSelection(row, true)
}
function openBatchDispose() {
  if (!selectedPatrolRows.value.length) {
    ElMessage.info('请先勾选需要批量处置的巡检问题')
    return
  }
  batchForm.value = { root_cause: '', action: '', verify_note: '', completed: false, includeSimilar: extraSimilarRows.value.length > 0 }
  batchDisposeVisible.value = true
}
function batchItemPayload(row: UnifiedRow) {
  const raw = row.raw as PatrolIssue
  const fallbackKey = `${raw.host_id ?? raw.host_name ?? ''}:${raw.item_key || raw.check_name || ''}:${raw.instance || ''}`
  return {
    source_key: raw.source_key || fallbackKey,
    title: raw.description || row.title,
    host_id: raw.host_id ?? null,
    host_name: raw.host_name || '',
    check_name: raw.check_name || '',
    item_key: raw.item_key || '',
    instance: raw.instance || '',
    severity: raw.severity || 'warning',
    current_value: String(raw.current_value ?? ''),
    triggered_at: raw.triggered_at || undefined,
  }
}
async function submitBatchDispose() {
  const f = batchForm.value
  if (!f.action.trim()) {
    ElMessage.warning('请填写处置措施')
    return
  }
  const seen = new Set<string>()
  const items: Record<string, unknown>[] = []
  for (const row of batchTargetRows.value) {
    const item = batchItemPayload(row)
    if (seen.has(item.source_key)) continue
    seen.add(item.source_key)
    items.push(item)
  }
  if (!items.length) return
  batchDisposeSaving.value = true
  try {
    const res = await reportAPI.batchDisposePatrolCases({
      items, root_cause: f.root_cause, action: f.action, verify_note: f.verify_note, completed: f.completed,
    })
    ElMessage.success(`已批量处置 ${res.saved} 条巡检故障`)
    batchDisposeVisible.value = false
    await loadAll()
  } catch (e: unknown) {
    const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    if (detail) ElMessage.error(detail)
  } finally {
    batchDisposeSaving.value = false
  }
}

// ─── 加载 ───
async function loadZabbix() {
  zabbixLoading.value = true
  zabbixError.value = ''
  try {
    const data = await reportAPI.getZabbixProblems(
      selectedGroupIds.value.length ? selectedGroupIds.value : undefined, 500)
    zabbixProblems.value = data?.items || []
    maybeAutoTrigger()
  } catch (e: unknown) {
    zabbixProblems.value = []
    const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    zabbixError.value = `Zabbix 当前问题加载失败${detail ? '：' + detail : ''}`
  } finally {
    zabbixLoading.value = false
  }
}

let resolvedLoadSeq = 0
async function loadResolvedFaults() {
  const seq = ++resolvedLoadSeq
  resolvedLoading.value = true
  resolvedError.value = ''
  try {
    const data = await reportAPI.getResolvedFaults({
      days: resolvedDays.value,
      page: resolvedPage.value,
      page_size: resolvedPageSize.value,
      source: resolvedSource.value,
      keyword: resolvedKeyword.value.trim() || undefined,
      level: resolvedLevelFilter.value,
      host_group_ids: selectedGroupIds.value.length ? selectedGroupIds.value.join(',') : undefined,
    })
    if (seq !== resolvedLoadSeq) return
    resolvedItems.value = data?.items || []
    resolvedTotal.value = data?.total || 0
    if (data?.stats) resolvedStats.value = data.stats
    if (data?.sync) resolvedSync.value = data.sync
    const maxPage = Math.max(1, Math.ceil(resolvedTotal.value / resolvedPageSize.value))
    if (resolvedPage.value > maxPage && resolvedTotal.value > 0) {
      resolvedPage.value = maxPage
    }
  } catch (e: unknown) {
    if (seq !== resolvedLoadSeq) return
    resolvedItems.value = []
    resolvedTotal.value = 0
    const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    resolvedError.value = `已处理故障加载失败${detail ? '：' + detail : ''}`
  } finally {
    if (seq === resolvedLoadSeq) resolvedLoading.value = false
  }
}

async function triggerZabbixSync() {
  if (syncLoading.value) return
  syncLoading.value = true
  try {
    const res = await reportAPI.syncZabbixHistory(false)
    if (res?.skipped) ElMessage.info('已有同步任务正在执行，请稍后刷新')
    else ElMessage.success('Zabbix 恢复历史同步完成')
    await loadResolvedFaults()
  } catch (e: unknown) {
    const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    ElMessage.error(`同步失败${detail ? '：' + detail : ''}`)
  } finally {
    syncLoading.value = false
  }
}

async function onGroupChange() {
  await Promise.all([loadZabbix(), loadResolvedFaults()])
  updatedAt.value = new Date()
}

let resolvedKeywordTimer: ReturnType<typeof setTimeout> | undefined
function onResolvedKeywordChange() {
  if (resolvedKeywordTimer) clearTimeout(resolvedKeywordTimer)
  resolvedKeywordTimer = setTimeout(() => {
    resolvedPage.value = 1
    void loadResolvedFaults()
  }, 300)
}
watch([resolvedDays, resolvedSource, resolvedLevelFilter, resolvedPageSize], () => {
  resolvedPage.value = 1
  void loadResolvedFaults()
})
watch(resolvedPage, () => { void loadResolvedFaults() })
watch(resolvedKeyword, () => { onResolvedKeywordChange() })

// ─── 巡检故障处置弹窗 ───
interface DisposeForm {
  case_id: number | null
  source_key: string
  title: string
  host_id: number | null
  host_name: string
  check_name: string
  item_key: string
  instance: string
  severity: string
  current_value: string
  triggered_at: string
  root_cause: string
  action: string
  verify_note: string
  completed: boolean
  fault_status: string
}
const disposeVisible = ref(false)
const disposeSaving = ref(false)
const disposeForm = ref<DisposeForm>({
  case_id: null, source_key: '', title: '', host_id: null, host_name: '', check_name: '',
  item_key: '', instance: '', severity: 'warning', current_value: '', triggered_at: '',
  root_cause: '', action: '', verify_note: '', completed: false, fault_status: 'pending',
})
function openDispose(row: UnifiedRow) {
  if (row.source !== 'patrol') return
  const raw = row.raw as PatrolIssue
  const fallbackKey = `${raw.host_id ?? raw.host_name ?? ''}:${raw.item_key || raw.check_name || ''}:${raw.instance || ''}`
  disposeForm.value = {
    case_id: raw.fault_case_id ?? null,
    source_key: raw.source_key || fallbackKey,
    title: raw.description || row.title,
    host_id: raw.host_id ?? null,
    host_name: raw.host_name || '',
    check_name: raw.check_name || '',
    item_key: raw.item_key || '',
    instance: raw.instance || '',
    severity: raw.severity || 'warning',
    current_value: String(raw.current_value ?? ''),
    triggered_at: raw.triggered_at || '',
    root_cause: raw.fault_root_cause || '',
    action: raw.fault_action || '',
    verify_note: raw.fault_verify_note || '',
    completed: raw.fault_status === 'pending_recovery',
    fault_status: raw.fault_status || 'pending',
  }
  disposeVisible.value = true
}
async function submitDispose() {
  const f = disposeForm.value
  if (!f.action.trim()) {
    ElMessage.warning('请填写处置措施')
    return
  }
  disposeSaving.value = true
  try {
    if (f.case_id && f.fault_status === 'recovered_unhandled') {
      await reportAPI.updatePatrolCase(f.case_id, {
        root_cause: f.root_cause, action: f.action, verify_note: f.verify_note,
      })
    } else {
      await reportAPI.disposePatrolCase({
        source_key: f.source_key, title: f.title, host_id: f.host_id,
        host_name: f.host_name, check_name: f.check_name, item_key: f.item_key,
        instance: f.instance, severity: f.severity, current_value: f.current_value,
        triggered_at: f.triggered_at || undefined, root_cause: f.root_cause,
        action: f.action, verify_note: f.verify_note, completed: f.completed,
      })
    }
    ElMessage.success('处置已保存')
    disposeVisible.value = false
    await loadAll()
    if (activeTab.value === 'resolved') await loadResolvedFaults()
  } catch (e: unknown) {
    const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail
    if (detail) ElMessage.error(detail)
  } finally {
    disposeSaving.value = false
  }
}
async function handleDismiss() {
  const f = disposeForm.value
  if (!f.case_id) return
  try {
    const { value } = await ElMessageBox.prompt('请输入忽略原因（如误报/指标已下线）', '忽略故障', {
      confirmButtonText: '确认忽略', cancelButtonText: '取消', inputValidator: (v: string) => !!v.trim() || '原因不能为空',
    })
    disposeSaving.value = true
    await reportAPI.dismissPatrolCase(f.case_id, value.trim())
    ElMessage.success('已忽略该故障')
    disposeVisible.value = false
    await loadAll()
  } catch (e: unknown) {
    if (e !== 'cancel' && e !== 'close') {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail
      if (detail) ElMessage.error(detail)
    }
  } finally {
    disposeSaving.value = false
  }
}

async function loadAll() {
  loading.value = true
  patrolError.value = ''
  clearSelection()
  summaryCache.clear()
  const [patrolRes, noiseRes, groupsRes] = await Promise.allSettled([
    httpGetRecentIssues(),
    noiseRuleAPI.get(),
    reportAPI.getZabbixProblemGroups(),
  ])
  if (patrolRes.status === 'fulfilled') {
    const pr = patrolRes.value as PatrolIssue[] | { items?: PatrolIssue[] } | null
    patrolIssues.value = Array.isArray(pr) ? pr : (pr?.items ?? [])
  } else {
    patrolIssues.value = []
    patrolError.value = '巡检报告问题加载失败，请稍后重试'
  }
  if (noiseRes.status === 'fulfilled') {
    const r = noiseRes.value
    if (Array.isArray(r?.rules)) noiseRules.value = r.rules
  }
  if (groupsRes.status === 'fulfilled') {
    const r = groupsRes.value
    if (Array.isArray(r?.items)) problemGroups.value = r.items
  }
  await Promise.all([loadZabbix(), loadResolvedFaults()])
  updatedAt.value = new Date()
  loading.value = false
}

watch(activeTab, () => {
  if (selectedRows.value.length) clearSelection()
})

async function httpGetRecentIssues() {
  const { default: http } = await import('@/api/http')
  return http.get<unknown, PatrolIssue[]>('/reports/recent-issues', { params: { limit: 100 } })
}

onMounted(() => {
  window.addEventListener('resize', onWindowResize)
  void loadAll()
  aiCacheTimer = setInterval(() => { aiCacheNow.value = Date.now() }, 30_000)
})
</script>

<style scoped>
:deep(.el-table th.el-table__cell.is-sortable > .cell) { white-space: nowrap; }
.faults-page { max-width: none; }
.updated-at { font-size: 12px; color: var(--c-text-muted); font-variant-numeric: tabular-nums; }
.stat-strip { row-gap: 8px; }
.stat-strip-group { display: flex; align-items: center; flex-wrap: wrap; }
.stat-strip-group .stat-strip-item { padding: 0 18px; }
.stat-strip-group .stat-strip-item:first-child { padding-left: 0; border-left: none; }
.stat-strip-group.is-resolved { margin-left: 6px; padding-left: 6px; border-left: 1px solid var(--c-border); }
.stat-strip-group.is-resolved .stat-strip-item:first-child { padding-left: 18px; border-left: none; }
.stat-strip-value.is-danger { color: var(--c-danger); }
.stat-strip-aside { margin-left: auto; }
.stat-info-btn { display: inline-flex; align-items: center; justify-content: center; width: 24px; height: 24px; padding: 0; border: 1px solid var(--c-border); border-radius: 50%; background: transparent; color: var(--c-text-muted); cursor: help; }
.stat-info-btn:hover { color: var(--c-purple); border-color: var(--c-purple); }
.problem-tabbar { padding: 0 20px; border-bottom: 1px solid var(--c-border); }
.problem-tabbar :deep(.el-tabs__header) { margin: 0; }
.problem-tabbar :deep(.el-tabs__nav-wrap::after) { display: none; }
.problem-tabbar :deep(.el-tabs__content) { display: none; }
.problem-tabbar :deep(.el-tabs__item) { height: 42px; line-height: 42px; font-size: 13px; }
.problem-tabbar small { margin-left: 4px; font-size: 11px; color: var(--c-text-muted); }
.fault-panel-head { padding: 10px 20px 8px; border-bottom: none; }
.fault-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px 16px; flex-wrap: wrap; padding: 0 20px 12px; }
.toolbar-filters, .toolbar-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.toolbar-search { width: 190px; }
.resolved-window-note { font-size: 12px; color: var(--c-text-muted); white-space: nowrap; }
.source-warn { margin-bottom: 14px; }
.ai-config-item { display: inline-flex; align-items: center; justify-content: space-between; gap: 10px; width: 100%; margin: 6px 0; cursor: pointer; font-size: 12px; color: var(--c-text-sub); }
.settings-popover { font-size: 12px; }
.settings-title { margin-bottom: 8px; font-size: 13px; font-weight: 600; color: var(--c-heading); }
.settings-divider { height: 1px; margin: 10px 0; background: var(--c-border); }
.settings-hint { margin-top: 8px; font-size: 11px; line-height: 1.6; color: var(--c-text-muted); }
.ai-progress-bar { display: flex; align-items: center; gap: 10px; padding: 8px 20px; border-top: 1px solid var(--c-border); background: var(--c-soft-bg); font-size: 12px; color: var(--c-purple); }
.ai-progress-bar :deep(.el-progress) { flex: 1; min-width: 80px; }
.selection-bar { display: flex; align-items: center; gap: 10px; padding: 7px 20px; border-top: 1px solid var(--c-border); background: var(--c-purple-soft); font-size: 12px; color: var(--c-purple); }
.selection-hint { font-weight: 500; }
.fault-table-wrap { max-height: max(360px, calc(100vh - 400px)); overflow-y: auto; overflow-x: hidden; }
.fault-table-wrap :deep(.el-table) { overflow: visible; }
.fault-table-wrap :deep(.el-table__header-wrapper) { position: sticky; top: 0; z-index: 3; background: var(--c-card); }
.panel-card :deep(.fault-row-clickable) { cursor: pointer; }
.fault-empty { display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 12px 0; color: var(--c-text-muted); font-size: 13px; }
.fault-empty-actions { display: flex; align-items: center; gap: 10px; }
.sel-info { font-size: 12px; color: var(--c-purple); font-weight: 500; }
.summary-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; min-width: 0; }
.summary-title { font-weight: 600; font-size: 16px; color: var(--c-heading); }
.summary-sub { font-size: 12px; color: var(--c-text-muted); }
.summary-head-actions { margin-left: auto; display: flex; align-items: center; }
.summary-truncated { margin-top: 14px; }
.summary-truncated-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
/* 抽屉单层滚动：正文区域统一滚动，追问区不再套独立滚动条 */
:global(.summary-drawer .el-drawer__body) { overflow-y: auto; overscroll-behavior: contain; }
:global(.summary-drawer .el-drawer__header) { margin-bottom: 0; padding-bottom: 12px; border-bottom: 1px solid var(--c-border); }
:global(body.drawer-resizing) { user-select: none; cursor: ew-resize; }
:global(body.drawer-resizing .summary-drawer),
:global(body.drawer-resizing .summary-drawer .el-drawer) { transition: none !important; }
.drawer-resize-handle { position: fixed; top: 0; bottom: 0; width: 8px; z-index: 3000; cursor: ew-resize; touch-action: none; }
.drawer-resize-handle::after { content: ''; position: absolute; top: 50%; left: 3px; width: 2px; height: 44px; transform: translateY(-50%); background: var(--c-border); transition: background .15s ease; }
.drawer-resize-handle:hover::after, .drawer-resize-handle.is-dragging::after { background: var(--c-purple); }
.summary-state { min-height: 180px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px; color: var(--c-text-muted); font-size: 13px; }
.summary-error { max-width: 420px; color: var(--c-danger); font-size: 13px; line-height: 1.7; text-align: center; word-break: break-all; }
.summary-meta { margin-bottom: 14px; padding: 10px 12px; background: var(--c-soft-bg); border: 1px solid var(--c-border); border-left: 3px solid var(--c-purple); font-size: 12px; color: var(--c-text-sub); }
.summary-meta-row { line-height: 1.7; }
.summary-meta-label { display: inline-block; margin-right: 8px; color: var(--c-text-muted); }
.summary-meta-stats { display: flex; flex-wrap: wrap; gap: 4px 14px; margin-top: 4px; color: var(--c-text-muted); }
.summary-card { padding: 14px 16px; background: var(--c-card); border: 1px solid var(--c-border); border-radius: 0; }
.summary-card-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; flex-wrap: wrap; }
.summary-card-note { font-size: 12px; color: var(--c-text-muted); }
.summary-risk { display: inline-block; height: 22px; line-height: 22px; padding: 0 8px; margin-left: auto; border-radius: 0; font-size: 12px; font-weight: 400; flex-shrink: 0; }
.summary-risk.risk-low { background: var(--c-ok-soft); color: var(--c-ok); }
.summary-risk.risk-medium { background: var(--c-warn-soft); color: var(--c-text); }
.summary-risk.risk-high { background: var(--c-high-soft); color: var(--c-high); }
.summary-risk.risk-critical { background: var(--c-danger-soft); color: var(--c-danger); }
/* AI 故障链分析报告：按 Markdown 渲染分节标题、段落与列表，保证窄抽屉阅读层次 */
.summary-markdown { font-size: 13px; line-height: 1.75; color: var(--c-text); overflow-wrap: anywhere; }
.summary-markdown :deep(h3) { margin: 18px 0 8px; padding-left: 8px; border-left: 3px solid var(--c-purple); font-size: 14px; line-height: 1.4; font-weight: 600; color: var(--c-heading); }
.summary-markdown :deep(h3:first-child) { margin-top: 0; }
.summary-markdown :deep(p) { margin: 0 0 10px; }
.summary-markdown :deep(p:last-child) { margin-bottom: 0; }
.summary-markdown :deep(ul), .summary-markdown :deep(ol) { margin: 0; padding-left: 20px; }
.summary-markdown :deep(li) { margin: 6px 0; line-height: 1.7; }
.summary-markdown :deep(li:last-child) { margin-bottom: 0; }
.summary-markdown :deep(strong) { font-weight: 600; color: var(--c-heading); }
.summary-markdown :deep(code) { padding: 1px 4px; background: var(--c-soft-bg); border: 1px solid var(--c-border); font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 12px; }
.summary-markdown :deep(pre) { margin: 10px 0; padding: 10px 12px; background: var(--c-soft-bg); border: 1px solid var(--c-border); overflow-x: auto; }
.summary-markdown :deep(pre code) { padding: 0; border: 0; background: transparent; }
.summary-markdown :deep(blockquote) { margin: 10px 0; padding: 6px 12px; border-left: 3px solid var(--c-purple); background: var(--c-soft-bg); color: var(--c-text-sub); }
.summary-markdown :deep(hr) { margin: 12px 0; border: 0; border-top: 1px solid var(--c-border); }
.summary-markdown :deep(del) { color: var(--c-text-muted); }
.summary-markdown :deep(.md-table-wrap) { margin: 10px 0; max-width: 100%; overflow-x: auto; border: 1px solid var(--c-border); }
.summary-markdown :deep(.ai-table) { width: 100%; border-collapse: collapse; font-size: 12px; line-height: 1.6; }
.summary-markdown :deep(.ai-table th), .summary-markdown :deep(.ai-table td) { padding: 6px 8px; border-right: 1px solid var(--c-border); border-bottom: 1px solid var(--c-border); text-align: left; vertical-align: top; overflow-wrap: anywhere; }
.summary-markdown :deep(.ai-table th) { background: var(--c-soft-bg); color: var(--c-heading); font-weight: 600; white-space: nowrap; }
.summary-markdown :deep(.ai-table tr:last-child td) { border-bottom: 0; }
.summary-markdown :deep(.ai-table th:last-child), .summary-markdown :deep(.ai-table td:last-child) { border-right: 0; }
.summary-markdown :deep(.ai-table .md-align-center) { text-align: center; }
.summary-markdown :deep(.ai-table .md-align-right) { text-align: right; }
/* 汇总结论来自 AI 结构化字段：块级展示并补充段落/列表间距，避免窄抽屉里挤成一团 */
.summary-card :deep(.ai-structured) { display: block; width: 100%; line-height: 1.7; }
.summary-card :deep(.ai-summary-line) { font-size: 13px; line-height: 1.8; color: var(--c-text); white-space: pre-line; overflow-wrap: anywhere; }
.summary-card :deep(.risk-badge) { margin: 8px 0 0; }
.summary-card :deep(.ai-sub) { margin-top: 14px; font-size: 12px; line-height: 1.7; }
.summary-card :deep(.ai-sub-label) { display: block; margin-bottom: 5px; }
.summary-card :deep(.ai-sub-list) { display: block; margin: 0; padding-left: 18px; }
.summary-card :deep(.ai-sub-list li) { margin: 5px 0; line-height: 1.65; overflow-wrap: anywhere; }
.summary-card :deep(.ai-sub-list li:last-child) { margin-bottom: 0; }
.summary-card :deep(.ai-plain-note) { margin-top: 10px; }
.summary-followup { min-width: 0; margin-top: 14px; padding: 14px 16px; background: var(--c-card); border: 1px solid var(--c-border); }
.followup-history-warn { margin-bottom: 10px; padding: 6px 8px; background: var(--c-warn-soft); color: var(--c-warning-text); font-size: 12px; line-height: 1.6; }
.followup-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; margin-bottom: 10px; }
.followup-head-text { flex: 1; min-width: 0; }
.followup-title-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.followup-title { font-size: 14px; font-weight: 600; color: var(--c-heading); }
.followup-mcp-chip { display: inline-flex; align-items: center; height: 20px; padding: 0 6px; border: 1px dashed var(--c-border); background: var(--c-soft-bg); font-size: 11px; color: var(--c-text-muted); white-space: nowrap; }
.followup-mcp-chip.is-ready { border-style: solid; border-color: var(--c-purple); background: var(--c-purple-soft); color: var(--c-purple); }
.followup-sub { margin-top: 3px; font-size: 12px; line-height: 1.5; color: var(--c-text-muted); }
.followup-empty { padding: 12px; background: var(--c-soft-bg); border: 1px dashed var(--c-border); font-size: 12px; line-height: 1.7; color: var(--c-text-muted); }
.followup-messages { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.followup-msg { display: flex; align-items: flex-start; gap: 8px; min-width: 0; }
.followup-msg.is-user { flex-direction: row-reverse; }
.followup-role { flex: 0 0 auto; width: 22px; height: 22px; display: flex; align-items: center; justify-content: center; font-size: 11px; color: var(--c-text-muted); background: var(--c-soft-bg); border: 1px solid var(--c-border); }
.followup-msg.is-user .followup-role { color: var(--c-purple); background: var(--c-purple-soft); border-color: var(--c-purple); }
.followup-bubble { flex: 1 1 auto; min-width: 0; max-width: 100%; padding: 8px 10px; background: var(--c-soft-bg); border: 1px solid var(--c-border); font-size: 13px; line-height: 1.7; color: var(--c-text); overflow-wrap: anywhere; }
.followup-msg.is-user .followup-bubble { flex: 0 1 auto; max-width: min(82%, 640px); background: var(--c-purple-soft); border-color: var(--c-purple); }
.followup-truncated { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-top: 8px; padding-top: 8px; border-top: 1px dashed var(--c-border); font-size: 12px; line-height: 1.6; color: var(--c-warning-text); }
.followup-text { white-space: pre-wrap; }
.followup-pending { color: var(--c-text-muted); }
.followup-bubble .summary-markdown { font-size: 13px; line-height: 1.7; }
.followup-bubble .summary-markdown :deep(h3) { margin: 10px 0 6px; font-size: 13px; }
.followup-bubble .summary-markdown :deep(h3:first-child) { margin-top: 0; }
.followup-bubble .summary-markdown :deep(.md-table-wrap) { margin: 8px 0; }
.followup-bubble .summary-markdown :deep(.ai-table) { font-size: 11px; }
.followup-tools { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
.followup-tool { min-width: 0; border: 1px solid var(--c-border); background: var(--c-card); font-size: 11px; color: var(--c-text-sub); }
.followup-tool-summary { display: flex; align-items: center; gap: 6px; min-width: 0; padding: 5px 7px; cursor: pointer; list-style: none; }
.followup-tool-summary::-webkit-details-marker { display: none; }
.followup-tool-summary::before { content: '▸'; flex: 0 0 auto; color: var(--c-text-muted); font-size: 10px; transition: transform .15s ease; }
.followup-tool[open] .followup-tool-summary::before { transform: rotate(90deg); }
.followup-tool-tag { flex: 0 0 auto; padding: 0 4px; border: 1px solid var(--c-purple); color: var(--c-purple); background: var(--c-purple-soft); font-size: 10px; line-height: 16px; }
.followup-tool-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--c-text); }
.followup-tool-state { flex: 0 0 auto; color: var(--c-text-muted); white-space: nowrap; }
.followup-tool-state.is-error { color: var(--c-danger); }
.followup-tool-body { padding: 0 7px 7px; border-top: 1px solid var(--c-border); }
.followup-tool-label { margin: 6px 0 3px; font-size: 10px; color: var(--c-text-muted); }
.followup-tool-pre { margin: 0; padding: 6px; max-height: 160px; overflow: auto; background: var(--c-soft-bg); border: 1px solid var(--c-border); font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 11px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
.followup-msg-atts { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
.followup-msg-att { display: inline-flex; align-items: center; gap: 5px; min-width: 0; max-width: 100%; padding: 3px 6px; background: var(--c-card); border: 1px solid var(--c-border); font-size: 11px; color: var(--c-text-sub); }
.followup-thumb { display: block; flex: 0 0 auto; width: 64px; height: 48px; object-fit: cover; border: 1px solid var(--c-border); }
.followup-att-name, .followup-draft-name { display: block; flex: 1 1 auto; min-width: 0; max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.followup-error { margin-top: 8px; padding: 6px 8px; background: var(--c-danger-soft); color: var(--c-danger); font-size: 12px; line-height: 1.6; }
.followup-composer { margin-top: 10px; }
.followup-drafts { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
.followup-draft { display: inline-flex; align-items: center; gap: 6px; min-width: 0; max-width: 100%; padding: 4px 6px; background: var(--c-soft-bg); border: 1px solid var(--c-border); font-size: 11px; color: var(--c-text-sub); }
.followup-draft-x { flex: 0 0 auto; padding: 0 2px; border: 0; background: transparent; color: var(--c-text-muted); font-size: 14px; line-height: 1; cursor: pointer; }
.followup-draft-x:hover { color: var(--c-danger); }
.followup-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
.followup-send { margin-left: auto; }
.followup-file-input { display: none; }
@media (max-width: 480px) {
  .summary-followup { padding: 12px; }
  .followup-head { gap: 6px; }
  .followup-actions { gap: 6px; }
}
.dispose-case-head { margin-bottom: 12px; padding: 10px 12px; background: var(--c-soft-bg); border: 1px solid var(--c-border); }
.dispose-case-title { font-weight: 600; font-size: 13px; color: var(--c-heading); word-break: break-word; }
.dispose-case-sub { margin-top: 4px; font-size: 12px; color: var(--c-text-muted); line-height: 1.6; }
.dispose-alert { margin-bottom: 10px; }
.batch-similar-toggle { margin-bottom: 8px; }
.batch-target-list { max-height: 160px; overflow-y: auto; margin-bottom: 12px; padding: 8px 10px; background: var(--c-soft-bg); border: 1px solid var(--c-border); font-size: 12px; }
.batch-target-count { margin-bottom: 6px; font-weight: 600; color: var(--c-heading); }
.batch-target-item { display: flex; gap: 8px; padding: 3px 0; line-height: 1.5; }
.batch-target-host { flex: 0 0 auto; max-width: 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--c-blue-deep); }
.batch-target-title { flex: 1; min-width: 0; color: var(--c-text-sub); word-break: break-word; }
.fault-status-cell { margin-top: 2px; }
.mono { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 12px; }
.muted { color: var(--c-text-muted); }
.issue-title { font-weight: 500; color: var(--c-heading); line-height: 20px; word-break: break-word; }
.issue-sub { margin-top: 2px; font-size: 12px; color: var(--c-text-muted); line-height: 18px; }
.mini-badge {
  display: inline-block; margin-left: 6px; padding: 0 6px; height: 18px; line-height: 18px;
  border-radius: 0; font-size: 11px; font-weight: 500; vertical-align: middle;
  background: var(--c-warn-soft); color: var(--c-warning-text);
}
.mini-badge.noise { background: var(--c-tag-bg); color: var(--c-text-muted); }
.sev-chip {
  display: inline-flex; align-items: center; height: 22px; padding: 0 8px;
  border-radius: 0; font-size: 12px; font-weight: 500; white-space: nowrap;
}
.sev-crit { background: var(--c-danger-soft); color: var(--c-danger); }
.sev-high { background: var(--sev-high-bg); color: var(--sev-high-fg); }
.sev-warn { background: var(--c-warn-soft); color: var(--c-warning-text); }
.sev-info { background: var(--c-tag-bg); color: var(--c-text-sub); }
.host-pill {
  display: inline-block; margin: 0 4px 2px 0; padding: 0 7px; height: 22px; line-height: 22px;
  border-radius: 0; font-size: 12px; background: var(--c-tag-bg); color: var(--c-text-sub);
  max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; vertical-align: middle;
}
.host-pill.more { background: var(--c-blue-soft); color: var(--c-blue-deep); cursor: default; }
.cell-strong { font-weight: 600; font-size: 13px; color: var(--c-heading); line-height: 20px; }
.cell-sub { font-size: 12px; color: var(--c-text-muted); line-height: 18px; margin-top: 2px; }

.issue-detail {
  background: var(--c-soft-bg); border: 1px solid var(--c-border); border-radius: 0;
  padding: 14px 16px; margin: 4px 0;
}
.detail-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 8px 20px;
  font-size: 13px; color: var(--c-text); margin-bottom: 10px;
}
.detail-label {
  display: inline-block; min-width: 64px; margin-right: 8px; font-size: 12px; color: var(--c-text-muted);
}
.detail-suggest { display: flex; align-items: flex-start; flex-wrap: wrap; gap: 6px; font-size: 13px; line-height: 22px; color: var(--c-text-sub); }
.detail-suggest > .detail-label { line-height: 22px; margin-right: 2px; }
.detail-actions { margin-top: 10px; }
.ev-ack { color: var(--c-ok-deep); font-weight: 600; }
.ev-unack { color: var(--c-danger); font-weight: 600; }
.ai-stale-hint { width: 100%; font-size: 12px; color: var(--c-warning-text); }

/* ─── Zabbix 展开详情：概况条 + 影响主机 + 时间线/AI 双栏 ─── */
.detail-meta {
  display: flex; flex-wrap: wrap; gap: 6px 28px;
  padding: 0 0 10px; margin-bottom: 12px; border-bottom: 1px solid var(--c-border);
}
.meta-item { display: inline-flex; align-items: baseline; gap: 8px; }
.meta-label { font-size: 12px; color: var(--c-text-muted); }
.meta-value { font-size: 13px; color: var(--c-heading); }
.detail-block { margin-bottom: 12px; }
.detail-cols { display: grid; grid-template-columns: minmax(280px, 400px) minmax(0, 1fr); gap: 16px; align-items: start; }
.detail-cols .detail-block { margin-bottom: 0; }
.block-head { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; min-height: 24px; }
.block-title { font-size: 12px; font-weight: 600; color: var(--c-heading); }
.block-count { font-size: 11px; color: var(--c-text-muted); }
.detail-hosts { display: flex; flex-wrap: wrap; gap: 4px 6px; max-height: 84px; overflow-y: auto; }
.detail-hosts .host-pill { margin: 0; }
.ev-timeline { margin: 0; padding: 0 4px 0 0; list-style: none; max-height: 196px; overflow-y: auto; }
.ev-item { position: relative; display: flex; align-items: center; gap: 14px; padding: 4px 0 4px 16px; font-size: 12px; line-height: 18px; }
.ev-item::before { content: ''; position: absolute; left: 3px; top: 0; bottom: 0; width: 1px; background: var(--c-border); }
.ev-item:first-child::before { top: 12px; }
.ev-item:last-child::before { bottom: calc(100% - 13px); }
.ev-item::after { content: ''; position: absolute; left: 0; top: 9px; width: 7px; height: 7px; border-radius: 50%; background: var(--c-text-muted); }
.ev-item.is-ack::after { background: var(--c-ok-deep); }
.ev-item.is-unack::after { background: var(--c-danger); }
.ev-time { color: var(--c-blue-deep); white-space: nowrap; }
.ev-state { white-space: nowrap; }
.detail-block-ai { min-width: 0; }
.detail-block-ai .block-head { justify-content: space-between; }
.detail-cols .block-head { min-height: 30px; }
.ai-panel { padding: 10px 12px; background: var(--c-card); border: 1px solid var(--c-border); border-left: 3px solid var(--c-purple); min-height: 76px; font-size: 13px; line-height: 22px; color: var(--c-text-sub); }
.ai-panel .ai-badge { margin-right: 6px; }
.ai-empty { color: var(--c-text-muted); font-size: 13px; }
.ai-empty-sub { font-size: 12px; color: var(--c-text-muted); }
@media (max-width: 1100px) {
  .detail-cols { grid-template-columns: minmax(0, 1fr); }
  .toolbar-search { width: 180px; }
  .fault-table-wrap { max-height: max(320px, 60vh); }
}
@media (max-width: 760px) {
  .stat-strip-group .stat-strip-item { padding: 0 12px; }
  .stat-strip-group .stat-strip-item:first-child { padding-left: 0; }
  .stat-strip-group.is-resolved { margin-left: 0; padding-left: 0; border-left: none; }
  .stat-strip-group.is-resolved .stat-strip-item:first-child { padding-left: 0; }
  .toolbar-filters, .toolbar-actions { width: 100%; }
  .toolbar-search { flex: 1; min-width: 150px; width: auto; }
  .fault-toolbar { padding: 0 14px 10px; }
  .problem-tabbar { padding: 0 14px; }
  .fault-panel-head { padding: 10px 14px 8px; }
  .selection-bar, .ai-progress-bar { padding-left: 14px; padding-right: 14px; }
}
.zbx-noise-fold { display: flex; align-items: center; gap: 6px; margin: 8px 0 0; padding: 8px 12px; background: var(--c-soft-bg); border: 1px solid var(--c-border); border-radius: 0; font-size: 12px; color: var(--c-text-sub); cursor: pointer; }
.zbx-noise-fold:hover { background: var(--c-hover-bg); }
.zbx-noise-ico { font-size: 14px; color: var(--c-warning-text); }
.zbx-noise-toggle { margin-left: auto; display: inline-flex; align-items: center; gap: 4px; color: var(--c-blue-deep); font-weight: 400; }
.ai-count-hint { font-size: 12px; color: var(--c-text-muted); white-space: nowrap; }
.summary-artifacts { margin-top: 12px; padding-top: 10px; border-top: 1px dashed var(--c-border); }
.summary-artifacts-title { margin-bottom: 8px; font-size: 12px; font-weight: 600; color: var(--c-text-sub); }
.artifact-warning { margin-top: 8px; padding: 6px 10px; border: 1px solid var(--c-warning-border, var(--c-border)); background: var(--c-warning-bg, var(--c-soft-bg)); font-size: 12px; line-height: 1.5; color: var(--c-warning-text, var(--c-text-sub)); }
.followup-artifacts { margin-top: 8px; }
.artifact-history { margin-top: 18px; padding-top: 12px; border-top: 1px solid var(--c-border); }
.artifact-history-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.artifact-history-title { font-size: 13px; font-weight: 600; color: var(--c-text); }
.artifact-history-sub { flex: 1; font-size: 11px; color: var(--c-text-muted); }
.artifact-history-list { max-height: 260px; overflow-y: auto; padding-right: 2px; }
</style>
