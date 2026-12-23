<template>
  <div class="page-container">
    <PageHeader title="巡检报告" />

    <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
      title="巡检报告分两类：计划报告按巡检计划汇总模板组或业务链节点数据并附 AI 整体分析；全局综合报告面向管理层，按周/月逐日趋势直聚。" />

    <!-- ─── 计划报告（v1.5.0 双轨：各团队按计划接收） ─── -->
    <div class="section-head">
      <div class="section-head-main">
        <h2 class="section-title">计划报告</h2>
        <span class="section-sub">按计划汇总模板组 / 业务链节点数据 · 精简统计 + AI 整体分析</span>
      </div>
      <div class="section-tools">
        <el-radio-group v-model="planView" size="small" @change="onPlanViewChange">
          <el-radio-button value="group">按计划分组</el-radio-button>
          <el-radio-button value="flat">全部历史</el-radio-button>
        </el-radio-group>
        <el-select v-model="planFilter" size="small" clearable placeholder="按计划筛选" style="width:200px" @change="onPlanFilterChange">
          <el-option v-for="p in planSelectOptions" :key="p.id" :value="p.id"
            :label="p.deleted ? p.name + '（历史计划）' : p.name" />
        </el-select>
        <el-checkbox v-if="planView === 'group'" v-model="hideHistory" size="small" @change="onHideHistoryChange">隐藏历史计划</el-checkbox>
        <el-button size="small" plain :disabled="!selectedCount" @click="exportSelected">
          批量导出{{ selectedCount ? `（${selectedCount}）` : '' }}
        </el-button>
        <el-button size="small" type="danger" plain :disabled="!selectedCount" @click="removeSelected">
          批量删除{{ selectedCount ? `（${selectedCount}）` : '' }}
        </el-button>
        <el-button size="small" @click="loadPlanRuns"><el-icon><Refresh /></el-icon> 刷新</el-button>
        <el-button size="small" type="primary" plain @click="router.push('/plans')">管理计划 →</el-button>
      </div>
    </div>
    <el-table v-if="planView === 'group'" ref="groupTableRef" :data="visiblePlanGroups" v-loading="planLoading" stripe style="width:100%"
      :row-key="groupRowKey" :expand-row-keys="expandedPlanKeys" @expand-change="onGroupExpandChange"
      @row-click="toggleGroup" :row-class-name="() => 'clickable-row plan-group-row'">
      <el-table-column type="expand" width="44">
        <template #default="{ row }">
          <div class="group-expand-panel">
            <div class="group-expand-bar">
              <span>近期报告：最多显示最近 {{ PLAN_GROUP_RECENT_LIMIT }} 份（当前显示 {{ row.recent.length }} 份，共 {{ row.total }} 份）</span>
              <el-button link type="primary" size="small" @click.stop="viewAllReports(row)">查看全部历史 →</el-button>
            </div>
            <el-table :key="planDataVersion + '-' + row.plan_id" :data="row.recent" size="small" stripe style="width:100%"
              @row-click="(r: DigestRow) => router.push('/reports/digest/' + r.id)" :row-class-name="() => 'clickable-row'"
              @selection-change="(rows: DigestRow[]) => onGroupSelectionChange(row, rows)">
              <el-table-column type="selection" width="42" />
              <el-table-column label="类型" width="90" align="center" sortable :sort-method="sortByPeriodType"
                :filters="PERIOD_FILTERS" :filter-method="filterPeriodType">
                <template #default="{ row: r }">
                  <span :class="'type-tag type-' + r.period_type">{{ PERIOD_LABELS[r.period_type] || r.period_type }}</span>
                </template>
              </el-table-column>
              <el-table-column label="统计周期" min-width="150" sortable :sort-method="sortByRange">
                <template #default="{ row: r }"><span class="mono">{{ formatRange(r) }}</span></template>
              </el-table-column>
              <el-table-column :label="row.target_type === 'chain' ? '覆盖节点' : '覆盖模板'" width="112" align="center" sortable :sort-method="sortByReports">
                <template #default="{ row: r }"><span class="mono">{{ coverCount(r) }}</span></template>
              </el-table-column>
              <el-table-column label="得分" width="90" align="center" sortable :sort-method="sortByScore">
                <template #default="{ row: r }"><span :style="{ color: scoreColor(r.overall_avg_score), fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ r.overall_avg_score ?? '—' }}</span></template>
              </el-table-column>
              <el-table-column label="问题" width="80" align="center" sortable :sort-method="sortByIssues">
                <template #default="{ row: r }"><span :style="{ color: r.total_issues ? 'var(--c-warning-text)' : 'var(--c-ok)', fontWeight: 600 }">{{ r.total_issues || 0 }}</span></template>
              </el-table-column>
              <el-table-column label="主机" width="80" align="center" sortable :sort-method="sortByHosts">
                <template #default="{ row: r }"><span class="mono">{{ r.total_hosts || 0 }}</span></template>
              </el-table-column>
              <el-table-column label="生成时间" width="150" sortable :sort-method="sortByCreatedAt">
                <template #default="{ row: r }"><span class="mono">{{ formatShort(r.created_at) }}</span></template>
              </el-table-column>
              <el-table-column label="投递" width="140" align="center" sortable :sort-method="sortByDelivery"
                :filters="DELIVERY_FILTERS" :filter-method="filterDelivery">
                <template #default="{ row: r }">
                  <span v-if="r.status === 'send_failed'" class="delivery-failed">
                    <span>未送达</span>
                    <el-button v-if="canOperate" link type="primary" size="small"
                      :loading="resendingId === r.id" @click.stop="retrySend(r)">重试发送</el-button>
                  </span>
                  <span v-else class="mono">—</span>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="124">
                <template #default="{ row: r }">
                  <div class="cell-ops" @click.stop>
                    <el-button size="small" link type="primary" @click="router.push('/reports/digest/' + r.id)">
                      <el-icon><Document /></el-icon>详情
                    </el-button>
                    <el-dropdown trigger="click" @command="(cmd: string) => onPlanReportMore(cmd, r)">
                      <button type="button" class="more-btn" aria-label="更多操作"><el-icon><MoreFilled /></el-icon></button>
                      <template #dropdown>
                        <el-dropdown-menu>
                          <el-dropdown-item command="records">记录</el-dropdown-item>
                          <el-dropdown-item command="export">导出 HTML</el-dropdown-item>
                          <el-dropdown-item command="export-json">导出 JSON</el-dropdown-item>
                          <el-dropdown-item command="remove" divided>删除报告</el-dropdown-item>
                        </el-dropdown-menu>
                      </template>
                    </el-dropdown>
                  </div>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="计划" min-width="220" sortable :sort-method="sortGroupsByPlan"
        :filters="groupPlanFilters" :filter-method="filterGroupPlan">
        <template #default="{ row }">
          <span class="plan-name-cell">
            <span style="font-weight:600">{{ row.plan_name || '—' }}</span>
            <el-tag v-if="row.is_deleted" size="small" type="info" effect="plain">历史计划</el-tag>
            <el-tag v-if="row.target_type === 'chain'" size="small" type="warning" effect="plain">业务链</el-tag>
          </span>
        </template>
      </el-table-column>
      <el-table-column label="最近类型" width="124" align="center" sortable :sort-method="sortGroupsByPeriodType"
        :filters="PERIOD_FILTERS" :filter-method="filterGroupPeriodType">
        <template #default="{ row }">
          <span :class="'type-tag type-' + row.latest.period_type">{{ PERIOD_LABELS[row.latest.period_type] || row.latest.period_type }}</span>
        </template>
      </el-table-column>
      <el-table-column label="最近统计周期" min-width="150" sortable :sort-method="sortGroupsByRange">
        <template #default="{ row }"><span class="mono">{{ formatRange(row.latest) }}</span></template>
      </el-table-column>
      <el-table-column :label="planCoverLabel" width="112" align="center" sortable :sort-method="sortGroupsByReports">
        <template #default="{ row }"><span class="mono">{{ coverCount(row.latest) }}</span></template>
      </el-table-column>
      <el-table-column label="得分" width="90" align="center" sortable :sort-method="sortGroupsByScore">
        <template #default="{ row }"><span :style="{ color: scoreColor(row.latest.overall_avg_score), fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.latest.overall_avg_score ?? '—' }}</span></template>
      </el-table-column>
      <el-table-column label="问题" width="80" align="center" sortable :sort-method="sortGroupsByIssues">
        <template #default="{ row }">
          <span :style="{ color: row.latest.total_issues ? 'var(--c-warning-text)' : 'var(--c-ok)', fontWeight: 600 }">{{ row.latest.total_issues || 0 }}</span>
        </template>
      </el-table-column>
      <el-table-column label="主机" width="80" align="center" sortable :sort-method="sortGroupsByHosts">
        <template #default="{ row }"><span class="mono">{{ row.latest.total_hosts || 0 }}</span></template>
      </el-table-column>
      <el-table-column label="最近生成时间" width="150" sortable :sort-method="sortGroupsByCreatedAt">
        <template #default="{ row }"><span class="mono">{{ formatShort(row.latest.created_at) }}</span></template>
      </el-table-column>
      <el-table-column label="投递" width="96" align="center" sortable :sort-method="sortGroupsByDelivery"
        :filters="DELIVERY_FILTERS" :filter-method="filterGroupDelivery">
        <template #default="{ row }">
          <span v-if="row.latest.status === 'send_failed'" style="color:var(--c-danger);font-weight:600">未送达</span>
          <span v-else class="mono">—</span>
        </template>
      </el-table-column>
      <el-table-column label="报告数" width="100" align="center" sortable :sort-method="sortGroupsByTotal">
        <template #default="{ row }">
          <el-button link type="primary" size="small" title="查看全部历史报告" @click.stop="viewAllReports(row)">{{ row.total }}</el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-table v-else ref="flatTableRef" :data="planRuns" v-loading="planLoading" stripe style="width:100%"
      highlight-current-row @row-click="(row: DigestRow) => router.push('/reports/digest/' + row.id)" :row-class-name="() => 'clickable-row'"
      @selection-change="onFlatSelectionChange">
      <el-table-column type="selection" width="42" />
      <el-table-column label="计划" min-width="180" sortable :sort-method="sortByPlan"
        :filters="planFilterOptions" :filter-method="filterPlanName">
        <template #default="{ row }"><span style="font-weight:600">{{ planNameOf(row) }}</span></template>
      </el-table-column>
      <el-table-column label="类型" width="96" align="center" sortable :sort-method="sortByPeriodType"
        :filters="PERIOD_FILTERS" :filter-method="filterPeriodType">
        <template #default="{ row }">
          <span :class="'type-tag type-' + row.period_type">{{ PERIOD_LABELS[row.period_type] || row.period_type }}</span>
        </template>
      </el-table-column>
      <el-table-column label="统计周期" min-width="150" sortable :sort-method="sortByRange">
        <template #default="{ row }"><span class="mono">{{ formatRange(row) }}</span></template>
      </el-table-column>
      <el-table-column :label="planCoverLabel" width="112" align="center" sortable :sort-method="sortByReports">
        <template #default="{ row }"><span class="mono">{{ coverCount(row) }}</span></template>
      </el-table-column>
      <el-table-column label="得分" width="96" align="center" sortable :sort-method="sortByScore">
        <template #default="{ row }"><span :style="{ color: scoreColor(row.overall_avg_score), fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.overall_avg_score ?? '—' }}</span></template>
      </el-table-column>
      <el-table-column label="问题" width="88" align="center" sortable :sort-method="sortByIssues">
        <template #default="{ row }"><span :style="{ color: row.total_issues ? 'var(--c-warning-text)' : 'var(--c-ok)', fontWeight: 600 }">{{ row.total_issues || 0 }}</span></template>
      </el-table-column>
      <el-table-column label="主机" width="88" align="center" sortable :sort-method="sortByHosts">
        <template #default="{ row }"><span class="mono">{{ row.total_hosts || 0 }}</span></template>
      </el-table-column>
      <el-table-column label="生成时间" width="150" sortable :sort-method="sortByCreatedAt">
        <template #default="{ row }"><span class="mono">{{ formatShort(row.created_at) }}</span></template>
      </el-table-column>
      <el-table-column label="投递" width="140" align="center" sortable :sort-method="sortByDelivery"
        :filters="DELIVERY_FILTERS" :filter-method="filterDelivery">
        <template #default="{ row }">
          <span v-if="row.status === 'send_failed'" class="delivery-failed">
            <span>未送达</span>
            <el-button v-if="canOperate" link type="primary" size="small"
              :loading="resendingId === row.id" @click.stop="retrySend(row)">重试发送</el-button>
          </span>
          <span v-else class="mono">—</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="124" fixed="right">
        <template #default="{ row }">
          <div class="cell-ops" @click.stop>
            <el-button size="small" link type="primary" @click="router.push('/reports/digest/' + row.id)">
              <el-icon><Document /></el-icon>详情
            </el-button>
            <el-dropdown trigger="click" @command="(cmd: string) => onPlanReportMore(cmd, row)">
              <button type="button" class="more-btn" aria-label="更多操作"><el-icon><MoreFilled /></el-icon></button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="records">记录</el-dropdown-item>
                  <el-dropdown-item command="export">导出 HTML</el-dropdown-item>
                  <el-dropdown-item command="export-json">导出 JSON</el-dropdown-item>
                  <el-dropdown-item command="remove" divided>删除报告</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </template>
      </el-table-column>
    </el-table>
    <div v-if="planView === 'flat' && planTotal > 0" class="plan-pagination">
      <span class="plan-total">共 {{ planTotal }} 份历史报告</span>
      <el-pagination
        v-model:current-page="planPage"
        v-model:page-size="planPageSize"
        :total="planTotal"
        :page-sizes="[20, 50, 100]"
        layout="sizes, prev, pager, next, jumper"
        size="small"
        background
        @size-change="onPlanPageSizeChange"
        @current-change="loadPlanRunsFlat"
      />
    </div>
    <el-empty v-if="!planLoading && (planView === 'group' ? !visiblePlanGroups.length : !planRuns.length)"
      :description="planView === 'group' && hideHistory ? '暂无当前计划报告，可取消「隐藏历史计划」查看历史分组' : '暂无计划报告——可在「巡检计划」页创建计划并点「立即发送」验证'"
      :image-size="60" style="margin-bottom:16px" />

    <!-- ─── 全局综合报告 ─── -->
    <div class="section-head" style="margin-top:24px">
      <div class="section-head-main">
        <h2 class="section-title">全局综合报告</h2>
        <span class="section-sub">面向管理层 · 周/月逐日趋势直聚（每日报告由各计划发送）</span>
      </div>
      <div class="section-tools">
        <el-date-picker v-model="dateRange" type="daterange" size="small"
          range-separator="至" start-placeholder="开始" end-placeholder="结束"
          value-format="YYYY-MM-DD" style="width:240px" :shortcuts="dateShortcuts" />
        <el-select v-model="filterType" size="small" placeholder="报告类型" clearable style="width:110px">
          <el-option label="全部" value="" />
          <el-option label="周报" value="weekly" />
          <el-option label="月报" value="monthly" />
        </el-select>
        <el-button size="small" type="primary" @click="loadData">
          <el-icon><Search /></el-icon> 查询
        </el-button>
        <el-button size="small" @click="onReset">重置</el-button>
        <el-button size="small" @click="loadData">
          <el-icon><Refresh /></el-icon> 刷新
        </el-button>
      </div>
    </div>

    <!-- ─── 汇总报告列表 ─── -->
    <el-table :data="digests" v-loading="loading" stripe style="width:100%"
      empty-text="暂无符合条件的全局综合报告（周报/月报）"
      highlight-current-row @row-click="openDrawer" :row-class-name="() => 'clickable-row'">
      <el-table-column label="类型" width="80" align="center">
        <template #default="{ row }">
          <span :class="'type-tag type-' + row.period_type">
            {{ ({ daily: '日报', weekly: '周报', monthly: '月报' } as Record<string, string>)[row.period_type] }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="统计周期" min-width="200">
        <template #default="{ row }">
          <span class="mono">{{ formatRange(row) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="综合评分" width="150">
        <template #default="{ row }">
          <div class="score-cell">
            <div class="score-bar-bg">
              <div class="score-bar-fill"
                :style="{ width: (row.overall_avg_score || 0) + '%', background: scoreColor(row.overall_avg_score) }" />
            </div>
            <span class="score-num" :style="{ color: scoreColor(row.overall_avg_score) }">
              {{ row.overall_avg_score ?? '—' }}
            </span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="问题数" width="80" align="center">
        <template #default="{ row }">
          <span :style="{ color: row.total_issues ? 'var(--c-warning-text)' : 'var(--c-ok)', fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace', fontSize: '12px' }">
            {{ row.total_issues || 0 }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="主机数" width="80" align="center">
        <template #default="{ row }">
          <span class="mono">{{ row.total_hosts || 0 }}</span>
        </template>
      </el-table-column>
      <el-table-column label="统计天数" width="90" align="center">
        <template #default="{ row }">
          <span class="mono">{{ row.total_reports || 0 }}</span>
        </template>
      </el-table-column>
      <el-table-column label="投递" width="80" align="center">
        <template #default="{ row }">
          <span v-if="row.status === 'send_failed'" style="color:var(--c-danger);font-weight:600">未送达</span>
          <span v-else class="mono">—</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="124" fixed="right">
        <template #default="{ row }">
          <div class="cell-ops" @click.stop>
            <el-button size="small" link type="primary" @click="openDrawer(row)">
              <el-icon><View /></el-icon>展开
            </el-button>
            <el-dropdown trigger="click" @command="(cmd: string) => onGlobalReportMore(cmd, row)">
              <button type="button" class="more-btn" aria-label="更多操作"><el-icon><MoreFilled /></el-icon></button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="detail">详情</el-dropdown-item>
                  <el-dropdown-item command="records">记录</el-dropdown-item>
                  <el-dropdown-item command="export">导出 HTML</el-dropdown-item>
                  <el-dropdown-item command="export-json">导出 JSON</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </template>
      </el-table-column>
    </el-table>
    <div v-if="digestTruncated" class="list-trunc">仅显示最近 {{ digests.length }} 条，请缩小日期范围或按类型筛选查看更早记录</div>

    <!-- ─── 子报告抽屉 ─── -->
    <el-drawer v-model="drawerVisible" :title="drawerTitle" :size="'min(540px, 96vw)'" direction="rtl" :destroy-on-close="false">
      <template v-if="drawerLoading">
        <div style="text-align:center;padding:40px">
          <el-icon class="is-loading" :size="24"><Loading /></el-icon>
          <div style="margin-top:8px;font-size:12px;color:var(--c-text-muted)">加载中…</div>
        </div>
      </template>
      <template v-else-if="drawerData">
        <!-- 查看完整报告 -->
        <div style="text-align:right;margin-bottom:12px">
          <el-button type="primary" size="small" @click="viewFullDetail(drawerData)">查看完整报告 →</el-button>
        </div>
        <!-- 迷你 KPI -->
        <div class="drawer-kpi">
          <div class="dkpi-item">
            <div class="dkpi-num" :style="{ color: scoreColor(drawerData.overall_avg_score) }">{{ drawerData.overall_avg_score ?? '—' }}</div>
            <div class="dkpi-label">综合评分</div>
          </div>
          <div class="dkpi-item">
            <div class="dkpi-num">{{ drawerData.total_reports || 0 }}</div>
            <div class="dkpi-label">{{ drawerFirstKpiLabel }}</div>
          </div>
          <div class="dkpi-item">
            <div class="dkpi-num" :style="{ color: drawerData.total_issues ? 'var(--c-danger)' : 'var(--c-ok)' }">{{ drawerData.total_issues || 0 }}</div>
            <div class="dkpi-label">问题总数</div>
          </div>
          <div class="dkpi-item">
            <div class="dkpi-num">{{ drawerData.total_hosts || 0 }}</div>
            <div class="dkpi-label">主机数</div>
          </div>
        </div>
        <!-- AI 摘要 -->
        <div v-if="drawerData.ai_overview" class="drawer-ai">
          <div class="drawer-ai-head">
            <span class="ai-badge">AI</span>
            <span class="drawer-ai-title">分析摘要</span>
            <el-button link size="small" @click="aiExpanded = !aiExpanded" style="margin-left:auto">{{ aiExpanded ? '收起' : '展开' }}</el-button>
          </div>
          <div class="drawer-ai-body" :class="{ collapsed: !aiExpanded }" v-html="sanitizeHtml(drawerData.ai_overview)" />
        </div>
        <div v-else class="drawer-ai drawer-ai-empty">AI 分析暂不可用，以下为静态统计数据。</div>

        <!-- ─── 分类分析卡片（Phase 2：category_json 存在时渲染）─── -->
        <CategoryAnalysis :category-json="drawerData.category_json" />

        <!-- ─── 模板巡检覆盖与未知项明细（计划报告新快照；旧报告缺字段时隐藏）─── -->
        <div v-if="drawerHasCoverage" style="margin-top:16px">
          <div style="font-size:14px;font-weight: 600;margin-bottom:8px;color:var(--c-heading)">
            模板巡检覆盖 <span style="font-size:12px;font-weight:400;color:var(--c-text-muted);margin-left:6px">配置/执行主机、检查项与未知项</span>
          </div>
          <el-table :data="drawerTemplateRows" size="small" stripe style="width:100%">
            <el-table-column label="模板" min-width="120">
              <template #default="{ row }"><span style="font-weight: 400">{{ row.template_name }}</span></template>
            </el-table-column>
            <el-table-column label="主机(执行/配置)" width="112" align="center">
              <template #default="{ row }">
                <span class="mono">{{ row.hosts }}<template v-if="row.expected_hosts"> / {{ row.expected_hosts }}</template></span>
                <div v-if="row.skipped_count" style="font-size:11px;color:var(--c-warning-text);line-height:1.4">跳过 {{ row.skipped_count }} 台</div>
              </template>
            </el-table-column>
            <el-table-column label="检查项" width="86" align="center">
              <template #default="{ row }">
                <span class="mono">{{ row.configured_checks || '—' }}</span>
                <div v-if="row.total_checks" style="font-size:11px;color:var(--c-text-muted);line-height:1.4">{{ row.total_checks }} 条</div>
              </template>
            </el-table-column>
            <el-table-column label="未知" width="58" align="center">
              <template #default="{ row }">
                <span :style="{ color: row.unknown ? 'var(--c-warning-text)' : 'var(--c-ok)', fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.unknown }}</span>
              </template>
            </el-table-column>
            <el-table-column label="告警/错误/严重" width="102" align="center">
              <template #default="{ row }"><span class="mono">{{ row.warning }} / {{ row.error }} / {{ row.critical }}</span></template>
            </el-table-column>
          </el-table>
          <el-alert v-if="drawerSkippedText.length" type="warning" :closable="false" show-icon style="margin-top:8px"
            :title="'未纳入本次巡检主机（Zabbix 未监控或引擎跳过）：' + drawerSkippedText.join('；')" />
          <el-alert v-if="drawerDqNotes.length" type="warning" :closable="false" show-icon style="margin-top:8px"
            :title="'疑似数据质量提示：' + drawerDqNotes.join('；')" />
          <el-collapse v-if="drawerUnknownItems.length" style="margin-top:8px">
            <el-collapse-item :title="`未知/缺失监控项明细（${drawerUnknownItems.length} 项）`">
              <el-table :data="drawerUnknownItems" size="small" stripe style="width:100%" max-height="260">
                <el-table-column label="模板" min-width="100">
                  <template #default="{ row }"><span style="font-weight: 400">{{ row.template_name }}</span></template>
                </el-table-column>
                <el-table-column label="主机" min-width="95">
                  <template #default="{ row }"><span class="mono">{{ row.host }}</span></template>
                </el-table-column>
                <el-table-column label="检查项" min-width="110" prop="check" />
                <el-table-column label="当前值 / 原因" min-width="150">
                  <template #default="{ row }"><span class="mono" style="font-size:11px">{{ row.value }}</span></template>
                </el-table-column>
              </el-table>
            </el-collapse-item>
          </el-collapse>
        </div>

        <!-- ─── 逐日趋势（v1.9.0 全局周/月报：trend_json 逐日直聚，无子报告落库） ─── -->
        <div v-if="drawerIsGlobal && drawerTrend.length" style="margin-top:16px">
          <div style="font-size:14px;font-weight: 600;margin-bottom:8px;color:var(--c-heading)">
            逐日趋势 <span style="font-size:12px;font-weight:400;color:var(--c-text-muted);margin-left:6px">窗口内逐日统计</span>
          </div>
          <el-table :data="drawerTrend" size="small" stripe style="width:100%">
            <el-table-column label="日期" min-width="110">
              <template #default="{ row }"><span class="mono">{{ row.date }}</span></template>
            </el-table-column>
            <el-table-column label="均分" width="90" align="center">
              <template #default="{ row }">
                <span :style="{ color: scoreColor(row.avg_score), fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.avg_score ?? '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="问题数" width="90" align="center">
              <template #default="{ row }">
                <span :style="{ color: row.total_issues ? 'var(--c-warning-text)' : 'var(--c-ok)', fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.total_issues || 0 }}</span>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <!-- 子报告明细：仅存量周/月报（v1.9.0 前落库的每日全局日报子项）展示，空则隐藏表头 -->
        <div v-if="drawerData.children?.length" style="margin-top:16px">
          <div style="font-size:14px;font-weight: 600;margin-bottom:8px;color:var(--c-heading)">
            子报告明细 <span style="font-size:12px;font-weight:400;color:var(--c-text-muted);margin-left:6px">点击行查看子报告</span>
          </div>
          <el-table :data="drawerData.children || []" size="small" stripe style="width:100%"
            @row-click="openChildReport" :row-class-name="() => 'clickable-row'">
            <el-table-column label="巡检计划" min-width="140">
              <template #default="{ row }"><span style="font-weight: 400">{{ row.name }}</span></template>
            </el-table-column>
            <el-table-column label="评分" width="70" align="center">
              <template #default="{ row }">
                <span :style="{ color: scoreColor(row.avg_score), fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.avg_score ?? '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="主机" width="55" align="center"><template #default="{ row }"><span class="mono">{{ row.total_hosts || 0 }}</span></template></el-table-column>
            <el-table-column label="问题" width="55" align="center">
              <template #default="{ row }"><span :style="{ color: row.total_issues ? 'var(--c-warning-text)' : 'var(--c-ok)', fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.total_issues || 0 }}</span></template>
            </el-table-column>
            <el-table-column label="" width="40" align="center">
              <template #default="{ row }"><el-button v-if="row.has_html" link size="small" @click.stop="openChildReport(row)" type="primary" title="查看子报告">→</el-button></template>
            </el-table-column>
          </el-table>
        </div>
        <div v-else-if="!drawerTrend.length" class="drawer-ai drawer-ai-empty" style="margin-top:16px">
          {{ drawerIsGlobal ? '该报告由逐日直聚生成，窗口内暂无逐日巡检数据，因此无子报告明细。' : '该报告未生成子报告明细。' }}
        </div>
      </template>
      <el-empty v-else description="暂无报告数据" />
    </el-drawer>

    

    <!-- ─── 报告数据明细抽屉（计划/全局报告统计来源） ─── -->
    <el-drawer v-model="recVisible" :title="recTitle" :size="'min(620px, 96vw)'" direction="rtl" append-to-body>
      <div class="rec-tip">
        <template v-if="recKind === 'plan' && recIsChain">该业务链计划报告为生成时刻的节点状态快照。</template>
        <template v-else-if="recKind === 'plan'">计划报告取「窗口内每模板最近一次成功巡检」。</template>
        <template v-else>统计窗口内全部已完成巡检（含同模板多次）。</template>
      </div>
      <el-alert v-if="recMissing.length" type="error" :closable="false" show-icon style="margin-bottom:10px"
        :title="'本期缺失模板（窗口内无成功巡检）：' + recMissing.join('、') + '—— 建议到「巡检计划」页检查执行任务状态或手动补跑'" />
      <el-table :data="recRows" v-loading="recLoading" size="small" stripe style="width:100%">
        <el-table-column :label="recIsChain ? '节点' : '模板/任务'" min-width="130">
          <template #default="{ row }"><span style="font-weight: 400">{{ row.name }}</span></template>
        </el-table-column>
        <el-table-column label="时间" width="100">
          <template #default="{ row }"><span class="mono">{{ row.time }}</span></template>
        </el-table-column>
        <el-table-column label="得分" width="70" align="center">
          <template #default="{ row }"><span :style="{ color: scoreColor(row.score), fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.score ?? '—' }}</span></template>
        </el-table-column>
        <el-table-column label="变化/状态" width="80" align="center">
          <template #default="{ row }">
            <span v-if="row.badgeKind === 'delta'" :style="{ color: (row.badge ?? 0) > 0 ? 'var(--c-ok)' : (row.badge ?? 0) < 0 ? 'var(--c-danger)' : 'var(--c-text-muted)', fontWeight: 600, fontSize: '12px' }">{{ row.badge == null ? '—' : (row.badge > 0 ? '+' : '') + row.badge }}</span>
            <el-tag v-else size="small" :type="row.badge === 'completed' || row.badge === 'healthy' ? 'success' : row.badge === 'failed' || row.badge === 'error' || row.badge === 'critical' ? 'danger' : row.badge === 'warning' ? 'warning' : 'info'">{{ ({ completed: '完成', failed: '失败', running: '执行中', healthy: '正常', warning: '告警', error: '错误', critical: '严重', unknown: '未知' } as Record<string, string>)[row.badge] || row.badge }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="主机" :width="recIsChain ? 120 : 76" align="center">
          <template #default="{ row }">
            <span v-if="recIsChain" style="font-weight: 400">{{ row.host || '—' }}</span>
            <span v-else class="mono">{{ row.hosts }}<template v-if="row.expectedHosts">/{{ row.expectedHosts }}</template></span>
          </template>
        </el-table-column>
        <el-table-column v-if="!recIsChain" label="未知" width="55" align="center">
          <template #default="{ row }">
            <span :style="{ color: row.unknown ? 'var(--c-warning-text)' : 'var(--c-text-muted)', fontWeight: 600, fontFamily: 'IBM Plex Mono, monospace' }">{{ row.unknown ?? '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="问题" width="60" align="center">
          <template #default="{ row }"><span :style="{ color: row.issues ? 'var(--c-warning-text)' : 'var(--c-ok)', fontWeight: 600 }">{{ row.issues }}</span></template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!recLoading && !recRows.length && !recMissing.length" :image-size="50" description="窗口内无巡检数据" />
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, Refresh, Loading, Document, View, MoreFilled } from '@element-plus/icons-vue'
import http from '@/api/http'
import { previewWithAuth, downloadWithAuth } from '@/utils/download'
import { sanitizeHtml } from '@/utils/sanitize'
import { useScoreColor } from '@/composables/useScoreColor'
import { useTimeFormat } from '@/composables/useTimeFormat'
import { useAuthStore } from '@/store/auth'
import CategoryAnalysis from '@/components/CategoryAnalysis.vue'
import type { ReportPlan } from '@/api/types'
import type { CategoryStat } from '@/components/CategoryAnalysis.vue'

interface DigestChild {
  id: number
  name: string
  avg_score?: number
  total_hosts?: number
  total_issues?: number
  has_html?: boolean
}
interface DigestRow {
  id: number
  plan_id?: number
  plan_name?: string
  period_type: string
  date_start?: string
  date_end?: string
  created_at?: string
  status?: string
  target_type?: string
  object_count?: number
  total_reports?: number
  total_issues?: number
  total_hosts?: number
  overall_avg_score?: number
  trend_json?: unknown
  category_json?: Record<string, CategoryStat> | null
  ai_overview?: string
  children?: DigestChild[]
}
interface TrendRow { date: string; avg_score?: number; total_issues?: number }
interface ResendResult {
  success?: boolean
  status?: string
  sent?: string[]
  failed?: string[]
  message?: string
}
interface PlanReportGroup {
  plan_id: number
  plan_name: string
  is_deleted?: boolean
  target_type?: string
  total: number
  latest: DigestRow
  recent: DigestRow[]
}
interface RecRow {
  name?: string
  time?: string
  score?: number
  issues?: number
  hosts?: number
  expectedHosts?: number
  unknown?: number
  host?: string
  badge?: number | string | null
  badgeKind: 'delta' | 'status'
  task_id?: number
}
interface DrawerTemplateRow {
  template_name: string
  hosts: number
  expected_hosts: number
  skipped_count: number
  configured_checks: number
  total_checks: number
  unknown: number
  warning: number
  error: number
  critical: number
}
interface DrawerUnknownItem {
  template_name: string
  host: string
  check: string
  value: string
}

const router = useRouter()
const route = useRoute()
const { scoreColor } = useScoreColor()
const { formatShort, formatRange } = useTimeFormat()
const authStore = useAuthStore()
const canOperate = computed(() => ['admin', 'operator'].includes(authStore.userRole))

// ─── 计划报告（v1.5.0 双轨）───
const plansList = ref<ReportPlan[]>([])
const planRuns = ref<DigestRow[]>([])
const planTotal = ref(0)
const planPage = ref(1)
const planPageSize = ref(20)
const planLoading = ref(false)
const resendingId = ref<number | null>(null)
const planFilter = ref<number | undefined>(undefined)
const planView = ref<'group' | 'flat'>('group')
const planGroups = ref<PlanReportGroup[]>([])
const hideHistory = ref(false)
const expandedPlanKeys = ref<string[]>([])
const groupTableRef = ref<{ toggleRowExpansion: (row: PlanReportGroup, expanded?: boolean) => void } | null>(null)
const flatTableRef = ref<{ clearSelection: () => void } | null>(null)
const flatSelection = ref<DigestRow[]>([])
const groupSelections = ref<Record<number, DigestRow[]>>({})
const planDataVersion = ref(0)
const PLAN_GROUP_RECENT_LIMIT = 5
const selectedPlanRows = computed(() => {
  if (planView.value === 'flat') return flatSelection.value
  return visiblePlanGroups.value.flatMap((g) => groupSelections.value[g.plan_id] || [])
})
const selectedCount = computed(() => selectedPlanRows.value.length)

const visiblePlanGroups = computed(() =>
  hideHistory.value ? planGroups.value.filter((g) => !g.is_deleted) : planGroups.value
)
const planSelectOptions = computed(() => {
  const seen = new Set<number>()
  const options: { id: number; name: string; deleted?: boolean }[] = []
  for (const p of plansList.value) {
    if (seen.has(p.id)) continue
    seen.add(p.id)
    options.push({ id: p.id, name: p.name })
  }
  for (const g of planGroups.value) {
    if (seen.has(g.plan_id)) continue
    seen.add(g.plan_id)
    options.push({ id: g.plan_id, name: g.plan_name, deleted: g.is_deleted })
  }
  return options
})
const groupPlanFilters = computed(() =>
  planGroups.value.map((g) => ({
    text: g.is_deleted ? `${g.plan_name || '历史计划'}（历史计划）` : (g.plan_name || String(g.plan_id)),
    value: g.plan_id,
  }))
)

const PERIOD_LABELS: Record<string, string> = { daily: '日报', weekly: '周报', monthly: '月报' }
const PERIOD_ORDER: Record<string, number> = { daily: 0, weekly: 1, monthly: 2 }
const PERIOD_FILTERS = Object.entries(PERIOD_LABELS).map(([value, text]) => ({ text, value }))
const DELIVERY_FILTERS = [
  { text: '未送达', value: 'failed' },
  { text: '正常', value: 'ok' },
]

function planNameOf(row: Pick<DigestRow, 'plan_id' | 'plan_name'>) {
  if (row.plan_name) return row.plan_name
  const pid = row.plan_id ?? 0
  return plansList.value.find((p) => p.id === pid)?.name || (pid ? '历史计划' : '—')
}
function coverCount(row: Pick<DigestRow, 'target_type' | 'object_count' | 'total_reports'>) {
  return row.target_type === 'chain' ? (row.object_count ?? 0) : (row.total_reports || 0)
}
const planCoverLabel = computed(() => {
  if (!planFilter.value) return '覆盖对象'
  const pid = planFilter.value
  const target = plansList.value.find((p) => p.id === pid)?.target_type
    || planGroups.value.find((g) => g.plan_id === pid)?.target_type
    || planRuns.value.find((r) => r.plan_id === pid)?.target_type
  return target === 'chain' ? '覆盖节点' : '覆盖模板'
})
const planFilterOptions = computed(() => {
  const names = new Set<string>()
  for (const r of planRuns.value) {
    const name = planNameOf(r)
    if (name && name !== '—') names.add(name)
  }
  return Array.from(names)
    .sort((a, b) => a.localeCompare(b, 'zh-CN'))
    .map((name) => ({ text: name, value: name }))
})
const filterPlanName = (value: string, row: DigestRow) => planNameOf(row) === value
const filterPeriodType = (value: string, row: DigestRow) => row.period_type === value
const filterDelivery = (value: string, row: DigestRow) =>
  value === 'failed' ? row.status === 'send_failed' : row.status !== 'send_failed'

const sortByPlan = (a: DigestRow, b: DigestRow) => planNameOf(a).localeCompare(planNameOf(b), 'zh-CN')
const sortByPeriodType = (a: DigestRow, b: DigestRow) =>
  (PERIOD_ORDER[a.period_type] ?? 99) - (PERIOD_ORDER[b.period_type] ?? 99)
const sortByRange = (a: DigestRow, b: DigestRow) =>
  (a.date_start || '').localeCompare(b.date_start || '')
  || (a.date_end || '').localeCompare(b.date_end || '')
function sortByNumber(field: 'total_reports' | 'overall_avg_score' | 'total_issues' | 'total_hosts') {
  return (a: DigestRow, b: DigestRow) => {
    const av = a[field] == null ? -Infinity : Number(a[field])
    const bv = b[field] == null ? -Infinity : Number(b[field])
    return av === bv ? 0 : av < bv ? -1 : 1
  }
}
const sortByReports = (a: DigestRow, b: DigestRow) => coverCount(a) - coverCount(b)
const sortByScore = sortByNumber('overall_avg_score')
const sortByIssues = sortByNumber('total_issues')
const sortByHosts = sortByNumber('total_hosts')
const sortByCreatedAt = (a: DigestRow, b: DigestRow) =>
  (a.created_at || '').localeCompare(b.created_at || '')
const sortByDelivery = (a: DigestRow, b: DigestRow) =>
  Number(a.status === 'send_failed') - Number(b.status === 'send_failed')

const filterGroupPlan = (value: number, row: PlanReportGroup) => row.plan_id === value
const filterGroupPeriodType = (value: string, row: PlanReportGroup) => row.latest.period_type === value
const filterGroupDelivery = (value: string, row: PlanReportGroup) =>
  value === 'failed' ? row.latest.status === 'send_failed' : row.latest.status !== 'send_failed'
const sortGroupsByPlan = (a: PlanReportGroup, b: PlanReportGroup) =>
  (a.plan_name || '').localeCompare(b.plan_name || '', 'zh-CN')
const sortGroupsByPeriodType = (a: PlanReportGroup, b: PlanReportGroup) =>
  (PERIOD_ORDER[a.latest.period_type] ?? 99) - (PERIOD_ORDER[b.latest.period_type] ?? 99)
const sortGroupsByRange = (a: PlanReportGroup, b: PlanReportGroup) =>
  (a.latest.date_start || '').localeCompare(b.latest.date_start || '')
  || (a.latest.date_end || '').localeCompare(b.latest.date_end || '')
function sortGroupsByNumber(field: 'total_reports' | 'overall_avg_score' | 'total_issues' | 'total_hosts') {
  return (a: PlanReportGroup, b: PlanReportGroup) => {
    const av = a.latest[field] == null ? -Infinity : Number(a.latest[field])
    const bv = b.latest[field] == null ? -Infinity : Number(b.latest[field])
    return av === bv ? 0 : av < bv ? -1 : 1
  }
}
const sortGroupsByReports = (a: PlanReportGroup, b: PlanReportGroup) =>
  coverCount(a.latest) - coverCount(b.latest)
const sortGroupsByScore = sortGroupsByNumber('overall_avg_score')
const sortGroupsByIssues = sortGroupsByNumber('total_issues')
const sortGroupsByHosts = sortGroupsByNumber('total_hosts')
const sortGroupsByCreatedAt = (a: PlanReportGroup, b: PlanReportGroup) =>
  (a.latest.created_at || '').localeCompare(b.latest.created_at || '')
const sortGroupsByDelivery = (a: PlanReportGroup, b: PlanReportGroup) =>
  Number(a.latest.status === 'send_failed') - Number(b.latest.status === 'send_failed')
const sortGroupsByTotal = (a: PlanReportGroup, b: PlanReportGroup) => a.total - b.total

const groupRowKey = (row: PlanReportGroup) => String(row.plan_id)

function clearPlanSelection() {
  flatSelection.value = []
  groupSelections.value = {}
  flatTableRef.value?.clearSelection()
}

function onFlatSelectionChange(rows: DigestRow[]) {
  flatSelection.value = rows
}

function onGroupSelectionChange(group: PlanReportGroup, rows: DigestRow[]) {
  const next = { ...groupSelections.value }
  if (rows.length) next[group.plan_id] = rows
  else delete next[group.plan_id]
  groupSelections.value = next
}

function onHideHistoryChange() {
  groupSelections.value = {}
}

function onGroupExpandChange(_row: PlanReportGroup, expandedRows: unknown) {
  if (Array.isArray(expandedRows)) {
    const keys = expandedRows.map((r) => String((r as PlanReportGroup).plan_id))
    expandedPlanKeys.value = keys
    const next: Record<number, DigestRow[]> = {}
    for (const key of keys) {
      const pid = Number(key)
      if (groupSelections.value[pid]) next[pid] = groupSelections.value[pid]
    }
    groupSelections.value = next
  }
}

function toggleGroup(row: PlanReportGroup) {
  const key = groupRowKey(row)
  const expanded = !expandedPlanKeys.value.includes(key)
  groupTableRef.value?.toggleRowExpansion(row, expanded)
}

function viewAllReports(group: PlanReportGroup) {
  planFilter.value = group.plan_id
  planView.value = 'flat'
  planPage.value = 1
  loadPlanRuns()
}

function onPlanFilterChange() {
  planPage.value = 1
  loadPlanRuns()
}

function onPlanViewChange() {
  clearPlanSelection()
  planPage.value = 1
  loadPlanRuns()
}

async function retrySend(row: DigestRow) {
  if (resendingId.value != null) return
  resendingId.value = row.id
  try {
    const res = await http.post<unknown, ResendResult>(`/digests/${row.id}/resend`)
    if (res?.success) {
      if (res.failed?.length) {
        ElMessage.warning(`已送达部分渠道，其余失败：${res.failed.join('；')}`)
      } else {
        ElMessage.success('重试发送成功')
      }
      await loadPlanRuns()
    } else {
      ElMessage.error(res?.message || '重试发送失败')
    }
  } catch { /* 拦截器已统一提示 */ }
  finally { resendingId.value = null }
}

async function removeOne(row: DigestRow) {
  const label = [planNameOf(row), PERIOD_LABELS[row.period_type] || row.period_type, formatRange(row)]
    .filter(Boolean).join(' · ')
  try {
    await ElMessageBox.confirm(
      `确定删除计划报告「${label}」？删除后不可恢复。`, '删除计划报告',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  } catch { return }
  try {
    await http.delete(`/digests/${row.id}`)
    ElMessage.success('计划报告已删除')
    await loadPlanRuns()
  } catch { /* 删除失败由拦截器提示 */ }
}

async function removeSelected() {
  const rows = selectedPlanRows.value
  if (!rows.length) return
  const ids = Array.from(new Set(rows.map((r) => r.id)))
  try {
    await ElMessageBox.confirm(
      `确定删除选中的 ${ids.length} 份计划报告？删除后不可恢复。`, '批量删除计划报告',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  } catch { return }
  try {
    const res = await http.post<unknown, { deleted?: number }>('/digests/batch-delete', { ids })
    ElMessage.success(`已删除 ${res?.deleted ?? ids.length} 份计划报告`)
    clearPlanSelection()
    await loadPlanRuns()
  } catch { /* 删除失败由拦截器提示 */ }
}

async function ensurePlansList() {
  if (plansList.value.length) return
  try {
    plansList.value = await http.get<unknown, ReportPlan[]>('/report-plans')
  } catch { plansList.value = [] }
}

async function loadPlanRunsFlat() {
  planLoading.value = true
  clearPlanSelection()
  try {
    await ensurePlansList()
    const params = new URLSearchParams({
      scope: 'plan',
      limit: String(planPageSize.value),
      offset: String((planPage.value - 1) * planPageSize.value),
    })
    if (planFilter.value) params.set('plan_id', String(planFilter.value))
    const res = await http.get<unknown, { items?: DigestRow[]; total?: number }>(`/digests?${params}`)
    planRuns.value = res.items || []
    planTotal.value = typeof res?.total === 'number' ? res.total : planRuns.value.length
    if (!planRuns.value.length && planTotal.value > 0 && planPage.value > 1) {
      planPage.value = Math.max(1, Math.ceil(planTotal.value / planPageSize.value))
      return await loadPlanRunsFlat()
    }
    planDataVersion.value += 1
  } catch {
    planRuns.value = []
    planTotal.value = 0
  }
  finally { planLoading.value = false }
}

function onPlanPageSizeChange() {
  planPage.value = 1
  loadPlanRunsFlat()
}

async function loadPlanGroups() {
  planLoading.value = true
  clearPlanSelection()
  try {
    await ensurePlansList()
    let q = `/digests/plan-groups?per_plan=${PLAN_GROUP_RECENT_LIMIT}`
    if (planFilter.value) q += `&plan_id=${planFilter.value}`
    const res = await http.get<unknown, { items?: PlanReportGroup[] }>(q)
    planGroups.value = res.items || []
    planDataVersion.value += 1
    const keys = new Set(planGroups.value.map((g) => String(g.plan_id)))
    expandedPlanKeys.value = expandedPlanKeys.value.filter((k) => keys.has(k))
  } catch { planGroups.value = [] }
  finally { planLoading.value = false }
}

function loadPlanRuns() {
  return planView.value === 'group' ? loadPlanGroups() : loadPlanRunsFlat()
}

// ─── 报告数据明细钻取（计划/全局报告统计来源）───
const recVisible = ref(false)
const recLoading = ref(false)
const recKind = ref<'plan' | 'global'>('plan')
const recTitle = ref('')
const recRows = ref<RecRow[]>([])
const recMissing = ref<string[]>([])
const recIsChain = ref(false)

async function openRecords(row: DigestRow, kind: 'plan' | 'global') {
  recKind.value = kind
  recTitle.value = kind === 'plan' ? `计划报告数据明细 · ${planNameOf(row)}` : '全局综合报告数据明细'
  recVisible.value = true
  recLoading.value = true
  recRows.value = []
  recMissing.value = []
  recIsChain.value = false
  try {
    const d = await http.get<unknown, DigestRow>(`/digests/${row.id}`)
    if (kind === 'plan') {
      // 计划轨：模板计划 trend_json 为 rows；业务链计划为 node_rows（两者字段不同）
      const rows = Array.isArray(d.trend_json) ? d.trend_json as Record<string, unknown>[] : []
      const num = (v: unknown): number | undefined => (typeof v === 'number' ? v : undefined)
      const plan = plansList.value.find((p) => p.id === row.plan_id)
      const isChain = plan?.target_type === 'chain' || rows.some((r) => r.node_id != null && r.template_name == null)
      recIsChain.value = isChain
      if (isChain) {
        recRows.value = rows.map((r) => ({
          name: String(r.name ?? ''), time: formatShort(String(d.created_at ?? '')),
          score: num(r.score),
          issues: num(r.issues),
          host: String(r.host_name ?? '') || '—',
          badge: String(r.status ?? ''), badgeKind: 'status',
        }))
      } else {
        recRows.value = rows.map((r) => ({
          name: String(r.template_name ?? ''), time: String(r.run_at ?? ''),
          score: num(r.score) ?? num(r.avg_score),
          issues: num(r.issues) ?? num(r.total_issues),
          hosts: num(r.hosts) ?? num(r.total_hosts),
          expectedHosts: num(r.expected_hosts) ?? num(r.host_count),
          unknown: num(r.unknown),
          badge: num(r.delta) ?? num(r.score_delta), badgeKind: 'delta', task_id: num(r.task_id),
        }))
        if (plan) {
          const covered = new Set(rows.map((r) => String(r.template_name ?? '')))
          recMissing.value = (plan.template_names || []).filter((n) => !covered.has(n))
        }
      }
    } else {
      // 全局轨：按报告窗口统计口径（finished_at）分页拉全部已完成任务（含同模板多次）。
      // date_end 为排他边界 [start,end)，查询收口到前一天
      const sd = (d.date_start || '').slice(0, 10)
      const ed = endDateParam(d.date_end)
      const items: Record<string, unknown>[] = []
      let offset = 0
      let total = 0
      do {
        const res = await http.get<unknown, { items?: Record<string, unknown>[]; total?: number }>(
          `/inspections/tasks?limit=100&offset=${offset}&start_date=${sd}&end_date=${ed}&date_field=finished&status=completed&scope=device`,
        )
        const batch = res.items ?? []
        if (!batch.length) break
        items.push(...batch)
        offset += batch.length
        total = typeof res.total === 'number' ? res.total : offset
      } while (offset < total)
      recRows.value = items.map((t) => ({
        name: String(t.template_name ?? ''), time: formatShort(String(t.finished_at ?? t.started_at ?? '')),
        score: typeof t.overall_score === 'number' ? t.overall_score : undefined,
        issues: Number(t.warning_count || 0) + Number(t.error_count || 0) + Number(t.critical_count || 0),
        hosts: Number(t.total_hosts || 0), badge: String(t.status ?? ''), badgeKind: 'status',
        task_id: Number(t.id),
      }))
    }
  } catch { recRows.value = [] }
  finally { recLoading.value = false }
}

/** date_end 为排他边界（[start,end)）：展示/查询统一取前一天，返回 YYYY-MM-DD */
function endDateParam(v?: string | null): string {
  const raw = (v || '').slice(0, 10)
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) return ''
  const [y, m, d] = raw.split('-').map(Number)
  const dt = new Date(y, m - 1, d - 1)
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`
}

// ─── 列表 ───
const loading = ref(false)
const digests = ref<DigestRow[]>([])
const digestTotal = ref(0)
const dateRange = ref<[string, string] | null>(null)
const filterType = ref('')

const dateShortcuts = [
  { text: '今天', value: () => { const d = new Date(); return [d, d] } },
  { text: '近7天', value: () => { const e = new Date(); const s = new Date(); s.setDate(s.getDate()-6); return [s, e] } },
  { text: '近30天', value: () => { const e = new Date(); const s = new Date(); s.setDate(s.getDate()-29); return [s, e] } },
]

async function loadData() {
  loading.value = true
  try {
    const params = new URLSearchParams({ limit: '50' })
    if (filterType.value) params.set('period_type', filterType.value)
    if (dateRange.value) { params.set('start_date', dateRange.value[0]); params.set('end_date', dateRange.value[1]) }
    const res = await http.get<unknown, { items?: DigestRow[]; total?: number }>(`/digests?${params}`)
    digests.value = res.items || []
    digestTotal.value = typeof res?.total === 'number' ? res.total : digests.value.length
  } finally { loading.value = false }
}

// 列表接口按 limit 截断（后端协议不变）：total 大于已返回条数时给用户可见提示
const digestTruncated = computed(() => digestTotal.value > digests.value.length)

function onReset() { dateRange.value = null; filterType.value = ''; loadData() }

// ─── 子报告抽屉 ───
const drawerVisible = ref(false)
const drawerLoading = ref(false)
const drawerData = ref<DigestRow | null>(null)
const drawerTitle = ref('')
const aiExpanded = ref(false)

// v1.9.0 双轨分流：计划报告（plan_id>0）计入模板覆盖数；全局周/月报（plan_id=0/缺失）为有数据天数
const drawerIsGlobal = computed(() => !drawerData.value?.plan_id)
const drawerFirstKpiLabel = computed(() => (drawerData.value?.plan_id ? '纳入计划' : '统计天数'))
// 逐日趋势：仅全局周/月报的 trend_json 为逐日序列（字段 date/avg_score/...），按 date 存在与否识别
const drawerTrend = computed(() => {
  const t = drawerData.value?.trend_json
  return Array.isArray(t)
    ? (t as unknown[]).filter((r): r is TrendRow => typeof r === 'object' && r !== null && typeof (r as TrendRow).date === 'string')
    : []
})
const drawerIsChain = computed(() => drawerData.value?.target_type === 'chain')
const drawerSnapshotRows = computed<Record<string, unknown>[]>(() => {
  const t = drawerData.value?.trend_json
  if (drawerIsGlobal.value || drawerIsChain.value || !Array.isArray(t)) return []
  return (t as unknown[]).filter(
    (r): r is Record<string, unknown> =>
      typeof r === 'object' && r !== null && typeof (r as Record<string, unknown>).template_name === 'string',
  )
})
const drawerTemplateRows = computed<DrawerTemplateRow[]>(() =>
  drawerSnapshotRows.value.map((r) => ({
    template_name: String(r.template_name ?? ''),
    hosts: Number(r.hosts ?? r.total_hosts ?? 0),
    expected_hosts: Number(r.expected_hosts ?? 0),
    skipped_count: Number(
      r.skipped_host_count ?? (Array.isArray(r.skipped_hosts) ? r.skipped_hosts.length : 0) ?? 0,
    ),
    configured_checks: Number(r.configured_checks ?? 0),
    total_checks: Number(r.total_checks ?? 0),
    unknown: Number(r.unknown ?? 0),
    warning: Number(r.warning ?? 0),
    error: Number(r.error ?? 0),
    critical: Number(r.critical ?? 0),
  })),
)
const drawerHasCoverage = computed(() =>
  drawerSnapshotRows.value.some((r) =>
    r.expected_hosts !== undefined || r.skipped_hosts !== undefined || r.configured_checks !== undefined
    || r.unknown !== undefined || (Array.isArray(r.unknown_items) && r.unknown_items.length > 0)),
)
const drawerUnknownItems = computed<DrawerUnknownItem[]>(() => {
  const items: DrawerUnknownItem[] = []
  for (const r of drawerSnapshotRows.value) {
    const list = Array.isArray(r.unknown_items) ? r.unknown_items : []
    for (const raw of list) {
      if (typeof raw !== 'object' || raw === null) continue
      const item = raw as Record<string, unknown>
      items.push({
        template_name: String(r.template_name ?? ''),
        host: String(item.host ?? ''),
        check: String(item.check ?? ''),
        value: String(item.value ?? ''),
      })
    }
  }
  return items
})
const drawerSkippedText = computed(() =>
  drawerSnapshotRows.value.flatMap((r) => {
    const count = Number(r.skipped_host_count ?? (Array.isArray(r.skipped_hosts) ? r.skipped_hosts.length : 0) ?? 0)
    if (!count) return []
    const names = Array.isArray(r.skipped_hosts) ? r.skipped_hosts.map(String) : []
    return [`${String(r.template_name ?? '')} ${count} 台${names.length ? `（${names.join('、')}）` : ''}`]
  }),
)
const drawerDqNotes = computed(() =>
  drawerSnapshotRows.value.flatMap((r) =>
    (Array.isArray(r.check_stats) ? r.check_stats : []).flatMap((raw) => {
      if (typeof raw !== 'object' || raw === null) return []
      const s = raw as Record<string, unknown>
      if (s.constant_value === undefined || s.constant_value === null) return []
      return [`${String(r.template_name ?? '')} / ${String(s.check ?? '')}：${String(s.total ?? 0)} 台均为 ${String(s.constant_value)}`]
    }),
  ),
)

async function openDrawer(row: DigestRow) {
  const label = ({ daily: '日报', weekly: '周报', monthly: '月报' } as Record<string, string>)[row.period_type] || ''
  drawerTitle.value = `综合巡检${label} · ${formatRange(row)}`
  drawerVisible.value = true; drawerLoading.value = true; drawerData.value = null; aiExpanded.value = false
  try { drawerData.value = await http.get<unknown, DigestRow>(`/digests/${row.id}`) }
  catch { ElMessage.error('加载子报告失败') }
  finally { drawerLoading.value = false }
}

function openChildReport(child: DigestChild) {
  if (!drawerData.value) return
  previewWithAuth(`/digests/${drawerData.value.id}/attachment/${child.id}?inline=1`, localStorage.getItem('patrol_token') || '')
}

function viewFullDetail(row: DigestRow) { router.push(`/reports/digest/${row.id}`) }

function onPlanReportMore(cmd: string, row: DigestRow) {
  if (cmd === 'records') openRecords(row, 'plan')
  else if (cmd === 'export') exportDigest(row)
  else if (cmd === 'export-json') exportDigestJson(row)
  else if (cmd === 'remove') removeOne(row)
}

function onGlobalReportMore(cmd: string, row: DigestRow) {
  if (cmd === 'detail') viewFullDetail(row)
  else if (cmd === 'records') openRecords(row, 'global')
  else if (cmd === 'export') exportDigest(row)
  else if (cmd === 'export-json') exportDigestJson(row)
}

function exportDigest(row: DigestRow) {
  // 尊重后端 Content-Disposition 文件名；window.open(blob) 会丢文件名，改走 downloadWithAuth
  downloadWithAuth(`/digests/${row.id}/export`, localStorage.getItem('patrol_token') || '', `综合巡检报告_${row.id}.html`)
}
function exportDigestJson(row: DigestRow) {
  downloadWithAuth(`/digests/${row.id}/export-json`, localStorage.getItem('patrol_token') || '', `综合巡检报告_${row.id}.json`)
}
function exportSelected() {
  const ids = Array.from(new Set(selectedPlanRows.value.map((r) => r.id)))
  if (!ids.length) return
  downloadWithAuth(`/digests/batch-export?ids=${ids.join(',')}&format=both`,
    localStorage.getItem('patrol_token') || '', '综合巡检报告.zip')
}

onMounted(() => {
  loadData()
  if (route.query.plan) planFilter.value = Number(route.query.plan)   // 计划页「报告」入口带筛选
  loadPlanRuns()
})
</script>

<style scoped>
:deep(.el-table th.el-table__cell.is-sortable > .cell) { white-space: nowrap; }
:deep(.clickable-row) { cursor: pointer; }
.rec-tip { font-size:14px;color:var(--c-text-sub);background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius: 0;padding:8px 12px;margin-bottom:12px;line-height:1.6 }
.list-trunc { margin-top:8px;font-size:12px;color:var(--c-warning-text);font-weight:400 }
:deep(.clickable-row:hover td) { background: var(--c-blue-soft) !important; }
.plan-name-cell { display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap }
.group-expand-panel { padding:12px 16px 16px 48px;background:var(--c-soft-bg) }
.group-expand-bar { display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:8px;font-size:12px;color:var(--c-text-sub) }
.group-expand-panel .el-table { background:transparent }
.delivery-failed { display:inline-flex;align-items:center;gap:4px;color:var(--c-danger);font-weight:600 }
.delivery-failed .el-button.is-link { padding:0;height:22px;font-size:12px;font-weight:400 }
.plan-pagination { display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:12px;flex-wrap:wrap }
.plan-total { font-size:12px;color:var(--c-text-muted) }
.type-tag { display:inline-block;height:24px;line-height:24px;padding:0 8px;border-radius: 0;font-size:12px;font-weight:400;letter-spacing:0.32px;vertical-align:top }
.type-daily { background:var(--c-ok-soft);color:var(--c-ok-deep) }
.type-weekly { background:var(--c-blue-soft);color:var(--c-blue-deep) }
.type-monthly { background:var(--c-purple-soft);color:var(--c-purple) }
.score-cell { display:flex;align-items:center;gap:8px }
.cell-ops { display:flex;align-items:center;gap:4px;flex-wrap:nowrap }
.cell-ops .el-button.is-link { padding:0 2px;height:26px;font-size:13px;gap:4px }
.cell-ops .el-button.is-link .el-icon { margin-right:2px }
.more-btn {
  width:26px;height:26px;display:inline-flex;align-items:center;justify-content:center;
  border:none;border-radius:0;background:transparent;
  color:var(--c-text-muted);cursor:pointer;transition:all .15s ease;
}
.more-btn:hover { color:var(--c-blue-deep);background:var(--c-blue-soft) }
.score-bar-bg { flex:1;height:4px;background:var(--c-tag-bg,var(--c-border));border-radius: 0;overflow:hidden }
.score-bar-fill { height:100%;border-radius: 0;transition:width 0.3s }
.score-num { font-weight: 600;font-size:12px;font-family:'IBM Plex Mono',monospace;min-width:28px;text-align:right }
.mono { font-family:'IBM Plex Mono',monospace;font-size:12px;color:var(--c-text-sub) }

.drawer-kpi { display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:16px }
.dkpi-item { text-align:center;padding:16px 8px 12px;background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius: 0 }
.dkpi-num { font-size:24px;font-weight:600;font-family:'IBM Plex Sans','MiSans',sans-serif;line-height:28px }
.dkpi-label { font-size:12px;color:var(--c-text-muted);margin-top:4px;letter-spacing:0.32px }

.drawer-ai { background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius: 0;padding:12px 14px;margin-bottom:4px }
.drawer-ai-head { display:flex;align-items:center;gap:6px;margin-bottom:8px }
.drawer-ai-title { font-size:14px;font-weight:600;color:var(--c-heading) }
.drawer-ai-body { font-size:14px;line-height:22px;color:var(--c-text-sub) }
.drawer-ai-body :deep(h1),.drawer-ai-body :deep(h2),.drawer-ai-body :deep(h3),.drawer-ai-body :deep(h4) { font-weight:600; color:var(--c-heading); margin:12px 0 6px; line-height:1.4 }
.drawer-ai-body :deep(h1) { font-size:16px } .drawer-ai-body :deep(h2) { font-size:16px } .drawer-ai-body :deep(h3),.drawer-ai-body :deep(h4) { font-size:14px }
.drawer-ai-body :deep(p) { margin:0 0 8px } .drawer-ai-body :deep(ul),.drawer-ai-body :deep(ol) { margin:0 0 8px; padding-left:20px }
.drawer-ai-body.collapsed { max-height:80px;overflow:hidden;mask-image:linear-gradient(to bottom,#000 50%,transparent 100%);-webkit-mask-image:linear-gradient(to bottom,#000 50%,transparent 100%) }
.drawer-ai-empty { text-align:center;font-size:14px;color:var(--c-text-muted);padding:16px;background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius: 0 }


@media (max-width:768px) { .page-container { padding:0 8px } .drawer-kpi { grid-template-columns:repeat(2,1fr) } }


</style>
