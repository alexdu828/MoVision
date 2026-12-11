<template>
  <div class="page-container">
    <PageHeader title="巡检报告" />

    <!-- ─── 巡检记录列表（单次巡检，可勾选批量导出/删除；v1.3.0 重构时误删，自 v1.2.1 恢复） ─── -->
    <el-card class="task-card" style="margin-bottom:16px">
      <template #header>
        <div class="card-head">
          <div class="ch-left">
            <span class="ch-title">巡检记录</span>
            <span class="ch-sub">{{ taskCountText }}</span>
            <span v-if="taskTruncated" class="ch-trunc">仅显示最近 {{ tasks.length }} 条，请缩小日期范围或使用筛选</span>
            <el-button v-if="taskSelected.length" size="small" type="primary" :loading="exporting" @click="batchExport" style="font-size:11px">
              <el-icon><Download /></el-icon> 批量导出 ({{ taskSelected.length }})
            </el-button>
            <el-button v-if="taskSelected.length" size="small" type="danger" :loading="deleting" @click="batchDelete" style="font-size:11px">
              <el-icon><Delete /></el-icon> 批量删除 ({{ taskSelected.length }})
            </el-button>
          </div>
          <div class="ch-right">
            <el-input v-model="taskFilterName" size="small" placeholder="模板名称" clearable style="width:150px" @keyup.enter="loadTasks" />
            <el-select v-model="taskFilterTrigger" size="small" clearable placeholder="触发方式" style="width:100px" @change="loadTasks">
              <el-option label="手动" value="manual" />
              <el-option label="定时" value="scheduled" />
            </el-select>
            <el-date-picker v-model="taskFilterDate" type="daterange" size="small"
              range-separator="至" start-placeholder="开始" end-placeholder="结束"
              value-format="YYYY-MM-DD" style="width:230px" :shortcuts="dateShortcuts" />
            <el-button size="small" type="primary" @click="loadTasks"><el-icon><Search /></el-icon> 查询</el-button>
            <el-button size="small" @click="loadTasks"><el-icon><Refresh /></el-icon> 刷新</el-button>
          </div>
        </div>
      </template>
      <el-table :data="pagedTasks" v-loading="tasksLoading" style="width:100%" @selection-change="(rows:any[]) => taskSelected = rows">
        <el-table-column type="selection" width="42" />
        <el-table-column label="任务名称" min-width="200">
          <template #default="{ row }"><span style="font-weight:500">{{ row.template_name }}</span></template>
        </el-table-column>
        <el-table-column label="类型" width="80" align="center">
          <template #default="{ row }">
            <el-tag :type="row.trigger_type?.startsWith('scheduled') ? 'success' : 'info'" size="small">
              {{ row.trigger_type?.startsWith('scheduled') ? '定时' : '手动' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="巡检时间" min-width="150">
          <template #default="{ row }">
            <span class="mono">{{ formatShort(row.started_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="健康评分" width="140">
          <template #default="{ row }">
            <div class="score-cell">
              <div class="score-bar-bg">
                <div class="score-bar-fill" :style="{ width: (row.overall_score || 0) + '%', background: scoreColor(row.overall_score) }" />
              </div>
              <span class="score-num" :style="{ color: scoreColor(row.overall_score) }">{{ row.overall_score ?? '—' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="巡检主机" width="90" align="center">
          <template #default="{ row }"><span class="mono">{{ row.total_hosts || 0 }}</span></template>
        </el-table-column>
        <el-table-column label="发现问题" width="90" align="center">
          <template #default="{ row }">
            <span :style="{ color: (row.warning_count||0)+(row.error_count||0)+(row.critical_count||0) ? 'var(--c-warning)' : 'var(--c-ok)', fontWeight: 600, fontFamily: 'JetBrains Mono, monospace', fontSize: '12px' }">
              {{ (row.warning_count||0)+(row.error_count||0)+(row.critical_count||0) || 0 }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="严重问题" width="90" align="center">
          <template #default="{ row }">
            <span :style="{ color: row.critical_count ? 'var(--c-danger)' : 'var(--c-text-muted)', fontWeight: 600, fontFamily: 'JetBrains Mono, monospace', fontSize: '12px' }">{{ row.critical_count || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="190" fixed="right">
          <template #default="{ row }">
            <div class="cell-ops">
              <el-button size="small" @click="viewTaskReport(row)">查看</el-button>
              <el-dropdown trigger="click" @command="(cmd:string) => exportTask(row, cmd)">
                <el-button size="small">导出 <el-icon><ArrowDown /></el-icon></el-button>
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
                  <el-button size="small" type="danger" aria-label="删除此报告"><el-icon><Delete /></el-icon></el-button>
                </template>
              </el-popconfirm>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="tasks.length > taskPageSize" style="display:flex;justify-content:flex-end;margin-top:12px">
        <el-pagination v-model:current-page="taskPage" :page-size="taskPageSize" :total="tasks.length" layout="total, prev, pager, next" size="small" background />
      </div>
    </el-card>

    <!-- ─── 计划报告（v1.5.0 双轨：各团队按计划接收） ─── -->
    <div style="font-weight:700;font-size:14px;margin-bottom:10px">计划报告<span style="font-size:11px;font-weight:400;color:var(--c-text-muted);margin-left:8px">按计划汇总模板组数据 · 精简统计 + AI 整体分析</span></div>
    <div style="display:flex;gap:8px;align-items:center;margin-bottom:10px;flex-wrap:wrap">
      <el-select v-model="planFilter" size="small" clearable placeholder="按计划筛选" style="width:200px" @change="loadPlanRuns">
        <el-option v-for="p in plansList" :key="p.id" :value="p.id" :label="p.name" />
      </el-select>
      <el-button size="small" @click="loadPlanRuns"><el-icon><Refresh /></el-icon> 刷新</el-button>
      <el-button size="small" type="primary" plain @click="router.push('/plans')">管理计划 →</el-button>
    </div>
    <el-table :data="planRuns" v-loading="planLoading" size="small" stripe style="width:100%;margin-bottom:18px"
      highlight-current-row @row-click="(row: any) => router.push('/reports/digest/' + row.id)" :row-class-name="() => 'clickable-row'">
      <el-table-column label="计划" min-width="180">
        <template #default="{ row }"><span style="font-weight:600">{{ planNameOf(row.plan_id) }}</span></template>
      </el-table-column>
      <el-table-column label="类型" width="70" align="center">
        <template #default="{ row }">
          <span :class="'type-tag type-' + row.period_type">{{ { daily: '日报', weekly: '周报', monthly: '月报' }[row.period_type] }}</span>
        </template>
      </el-table-column>
      <el-table-column label="统计周期" min-width="180">
        <template #default="{ row }"><span class="mono">{{ formatRange(row) }}</span></template>
      </el-table-column>
      <el-table-column label="覆盖模板" width="90" align="center">
        <template #default="{ row }"><span class="mono">{{ row.total_reports || 0 }}</span></template>
      </el-table-column>
      <el-table-column label="得分" width="80" align="center">
        <template #default="{ row }"><span :style="{ color: scoreColor(row.overall_avg_score), fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }">{{ row.overall_avg_score ?? '—' }}</span></template>
      </el-table-column>
      <el-table-column label="问题" width="70" align="center">
        <template #default="{ row }"><span :style="{ color: row.total_issues ? 'var(--c-warning)' : 'var(--c-ok)', fontWeight: 600 }">{{ row.total_issues || 0 }}</span></template>
      </el-table-column>
      <el-table-column label="主机" width="70" align="center">
        <template #default="{ row }"><span class="mono">{{ row.total_hosts || 0 }}</span></template>
      </el-table-column>
      <el-table-column label="生成时间" width="130">
        <template #default="{ row }"><span class="mono">{{ formatShort(row.created_at) }}</span></template>
      </el-table-column>
      <el-table-column label="操作" width="170" fixed="right">
        <template #default="{ row }">
          <div class="cell-ops">
            <el-button link type="primary" @click.stop="router.push('/reports/digest/' + row.id)">详情</el-button>
            <el-button link @click.stop="openRecords(row, 'plan')">记录</el-button>
            <el-button link @click.stop="exportDigest(row)">导出</el-button>
          </div>
        </template>
      </el-table-column>
    </el-table>
    <el-empty v-if="!planLoading && !planRuns.length" description="暂无计划报告——可在「巡检计划」页创建计划并点「立即发送」验证" :image-size="60" style="margin-bottom:16px" />

    <div style="font-weight:700;font-size:14px;margin-bottom:10px">全局综合报告<span style="font-size:11px;font-weight:400;color:var(--c-text-muted);margin-left:8px">面向管理层 · 周/月逐日趋势直聚（v1.9.0 起全局日报下线，每日报告由各计划发送）</span></div>

    <!-- ─── 筛选栏 ─── -->
    <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:14px">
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

    <!-- ─── 汇总报告列表 ─── -->
    <el-table :data="digests" v-loading="loading" stripe style="width:100%"
      highlight-current-row @row-click="openDrawer" :row-class-name="() => 'clickable-row'">
      <el-table-column label="类型" width="80" align="center">
        <template #default="{ row }">
          <span :class="'type-tag type-' + row.period_type">
            {{ { daily: '日报', weekly: '周报', monthly: '月报' }[row.period_type] }}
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
          <span :style="{ color: row.total_issues ? 'var(--c-warning)' : 'var(--c-ok)', fontWeight: 600, fontFamily: 'JetBrains Mono, monospace', fontSize: '13px' }">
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
      <el-table-column label="操作" width="220" fixed="right">
        <template #default="{ row }">
          <div class="cell-ops">
            <el-button link type="primary" @click.stop="openDrawer(row)">展开</el-button>
            <el-button link @click.stop="viewFullDetail(row)">详情</el-button>
            <el-button link @click.stop="openRecords(row, 'global')">记录</el-button>
            <el-button link @click.stop="exportDigest(row)">导出</el-button>
          </div>
        </template>
      </el-table-column>
    </el-table>
    <div v-if="digestTruncated" class="list-trunc">仅显示最近 {{ digests.length }} 条，请缩小日期范围或按类型筛选查看更早记录</div>

    <!-- baseline-ui：空态给出明确下一步动作 -->
    <el-empty v-if="!loading && !digests.length" :image-size="72" description="暂无符合条件的全局综合报告（周报/月报）">
      <div style="display:flex;justify-content:center;gap:8px;margin-top:12px">
        <el-button size="small" @click="onReset">重置筛选</el-button>
        <el-button size="small" type="primary" plain @click="router.push('/plans')">前往巡检计划</el-button>
      </div>
    </el-empty>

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
          <div class="drawer-ai-body" :class="{ collapsed: !aiExpanded }" v-html="drawerData.ai_overview" />
        </div>
        <div v-else class="drawer-ai drawer-ai-empty">AI 分析暂不可用，以下为静态统计数据。</div>

        <!-- ─── 分类分析卡片（Phase 2：category_json 存在时渲染）─── -->
        <div v-if="drawerData.category_json" style="margin-top:16px">
          <div style="font-size:13px;font-weight:700;margin-bottom:8px;color:var(--c-heading)">分类分析</div>
          <div v-for="(cat, key) in activeCategories" :key="key" class="cat-row"
            :class="{ 'is-open': expandedCatKey === String(key) }"
            :aria-expanded="expandedCatKey === String(key) ? 'true' : 'false'"
            @click="toggleCat(String(key))">
            <div class="cr-top">
              <span class="cat-icon">{{ catIcons[String(key)] || '📊' }}</span>
              <span class="cat-name">{{ cat.label }}</span>
              <span class="cr-spacer"></span>
              <span class="cat-score" :style="{ color: scoreColor(cat.score) }">{{ cat.score }}<em>分</em></span>
              <span class="cat-status" :class="statusClass(cat.score)">{{ statusText(cat.score) }}</span>
              <span class="cat-arrow">▸</span>
            </div>
            <div class="cr-bar" v-if="(cat.healthy + cat.warning + cat.error + cat.critical) > 0">
              <div class="cr-bar-seg seg-ok" :style="{ flexGrow: cat.healthy || 0 }"></div>
              <div class="cr-bar-seg seg-warn" :style="{ flexGrow: cat.warning || 0 }"></div>
              <div class="cr-bar-seg seg-err" :style="{ flexGrow: cat.error || 0 }"></div>
              <div class="cr-bar-seg seg-crit" :style="{ flexGrow: cat.critical || 0 }"></div>
            </div>
            <div class="cr-counts">
              <span class="cr-count"><i class="cr-dot c-ok"></i>{{ cat.healthy }} 健康</span>
              <span class="cr-count"><i class="cr-dot c-warn"></i>{{ cat.warning }} 告警</span>
              <span class="cr-count"><i class="cr-dot c-err"></i>{{ cat.error }} 错误</span>
              <span class="cr-count"><i class="cr-dot c-crit"></i>{{ cat.critical }} 严重</span>
            </div>
          </div>
          <!-- v1.9.2：分类详情改为行内下方展开（不再弹右侧抽屉） -->
          <div v-if="catDetail" class="cat-detail">
            <div class="ds-head">
              <span class="ds-score" :style="{ color: scoreColor(catDetail.score) }">{{ catDetail.score }}<em>分</em></span>
              <span class="ds-label">{{ catDetail.label }}</span>
              <span class="ds-spacer"></span>
              <span class="ds-pill p-ok">{{ catDetail.healthy }} 健康</span>
              <span class="ds-pill p-warn">{{ catDetail.warning }} 告警</span>
              <span class="ds-pill p-err">{{ catDetail.error }} 错误</span>
              <span class="ds-pill p-crit">{{ catDetail.critical }} 严重</span>
            </div>
            <div v-if="catDetail.host_stats?.length" style="margin-top:14px">
              <h4 style="font-size:13px;font-weight:700;margin-bottom:8px">关注主机</h4>
              <div v-for="h in catDetail.host_stats" :key="h.host" class="drawer-host-row">
                <span style="font-weight:600;font-size:12px">{{ h.host }}</span>
                <span :style="{ color: scoreColor(h.score), fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', marginLeft: 'auto' }">{{ h.score }}</span>
                <div v-if="h.issues?.length" style="font-size:11px;color:var(--c-text-sub);margin-top:2px">
                  <span v-for="(iss, i) in h.issues.slice(0, 3)" :key="i" style="display:block">{{ iss }}</span>
                </div>
              </div>
            </div>
            <div v-if="catDetail.top_issues?.length" style="margin-top:14px">
              <h4 style="font-size:13px;font-weight:700;margin-bottom:8px">突出问题</h4>
              <div v-for="iss in catDetail.top_issues" :key="iss.host + iss.check" class="drawer-issue-row">
                <span :class="'di-sev di-' + iss.severity" />
                <span style="font-weight:500">{{ iss.host }}</span>
                <span style="color:var(--c-text-sub)">{{ iss.check }}</span>
                <span style="font-family:'JetBrains Mono',monospace;margin-left:auto">{{ iss.value }}{{ iss.unit }}</span>
              </div>
            </div>
          </div>

        </div>

        <!-- ─── 逐日趋势（v1.9.0 全局周/月报：trend_json 逐日直聚，无子报告落库） ─── -->
        <div v-if="drawerIsGlobal && drawerTrend.length" style="margin-top:16px">
          <div style="font-size:13px;font-weight:700;margin-bottom:8px;color:var(--c-heading)">
            逐日趋势 <span style="font-size:11px;font-weight:400;color:var(--c-text-muted);margin-left:6px">窗口内逐日统计</span>
          </div>
          <el-table :data="drawerTrend" size="small" stripe style="width:100%">
            <el-table-column label="日期" min-width="110">
              <template #default="{ row }"><span class="mono">{{ row.date }}</span></template>
            </el-table-column>
            <el-table-column label="均分" width="90" align="center">
              <template #default="{ row }">
                <span :style="{ color: scoreColor(row.avg_score), fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }">{{ row.avg_score ?? '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="问题数" width="90" align="center">
              <template #default="{ row }">
                <span :style="{ color: row.total_issues ? 'var(--c-warning)' : 'var(--c-ok)', fontWeight: 600, fontFamily: 'JetBrains Mono, monospace' }">{{ row.total_issues || 0 }}</span>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <!-- 子报告明细：仅存量周/月报（v1.9.0 前落库的每日全局日报子项）展示，空则隐藏表头 -->
        <div v-if="drawerData.children?.length" style="margin-top:16px">
          <div style="font-size:13px;font-weight:700;margin-bottom:8px;color:var(--c-heading)">
            子报告明细 <span style="font-size:11px;font-weight:400;color:var(--c-text-muted);margin-left:6px">点击行查看子报告</span>
          </div>
          <el-table :data="drawerData.children || []" size="small" stripe style="width:100%"
            @row-click="openChildReport" :row-class-name="() => 'clickable-row'">
            <el-table-column label="巡检计划" min-width="140">
              <template #default="{ row }"><span style="font-weight:500">{{ row.name }}</span></template>
            </el-table-column>
            <el-table-column label="评分" width="70" align="center">
              <template #default="{ row }">
                <span :style="{ color: scoreColor(row.avg_score), fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }">{{ row.avg_score ?? '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="环比" width="70" align="center">
              <template #default="{ row }">
                <span v-if="row.score_delta != null" :style="{ color: row.score_delta > 0 ? 'var(--c-ok)' : row.score_delta < 0 ? 'var(--c-danger)' : '#999', fontWeight: 600, fontFamily: 'JetBrains Mono, monospace', fontSize: '12px' }">
                  {{ row.score_delta > 0 ? '+' : '' }}{{ row.score_delta }}
                </span>
                <span v-else style="color:#ccc">—</span>
              </template>
            </el-table-column>
            <el-table-column label="主机" width="55" align="center"><template #default="{ row }"><span class="mono">{{ row.total_hosts || 0 }}</span></template></el-table-column>
            <el-table-column label="问题" width="55" align="center">
              <template #default="{ row }"><span :style="{ color: row.total_issues ? 'var(--c-warning)' : 'var(--c-ok)', fontWeight: 600, fontFamily: 'JetBrains Mono, monospace' }">{{ row.total_issues || 0 }}</span></template>
            </el-table-column>
            <el-table-column label="恢复" width="55" align="center"><template #default="{ row }"><span class="mono" style="color:var(--c-ok)">{{ row.recovered_count || 0 }}</span></template></el-table-column>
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

    

    <!-- ─── Zabbix 当前问题面板 ─── -->
    <ZabbixProblemsPanel />

    <!-- ─── 原始巡检记录钻取抽屉（v1.6.1 方案A：报告↔记录双向贯通） ─── -->
    <el-drawer v-model="recVisible" :title="recTitle" :size="'min(620px, 96vw)'" direction="rtl" append-to-body>
      <div class="rec-tip">
        <template v-if="recKind === 'plan'">计划报告取「窗口内每模板最近一次成功巡检」；点击行可直达该次单次报告。</template>
        <template v-else>统计窗口内全部已完成巡检（含同模板多次）；点击行直达单次报告。</template>
      </div>
      <el-alert v-if="recMissing.length" type="error" :closable="false" show-icon style="margin-bottom:10px"
        :title="'本期缺失模板（窗口内无成功巡检）：' + recMissing.join('、') + '—— 建议到「巡检计划」页检查执行任务状态或手动补跑'" />
      <el-table :data="recRows" v-loading="recLoading" size="small" stripe style="width:100%"
        highlight-current-row @row-click="openTaskRow" :row-class-name="() => 'clickable-row'">
        <el-table-column label="模板/任务" min-width="130">
          <template #default="{ row }"><span style="font-weight:500">{{ row.name }}</span></template>
        </el-table-column>
        <el-table-column label="时间" width="100">
          <template #default="{ row }"><span class="mono">{{ row.time }}</span></template>
        </el-table-column>
        <el-table-column label="得分" width="70" align="center">
          <template #default="{ row }"><span :style="{ color: scoreColor(row.score), fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }">{{ row.score ?? '—' }}</span></template>
        </el-table-column>
        <el-table-column label="变化/状态" width="80" align="center">
          <template #default="{ row }">
            <span v-if="row.badgeKind === 'delta'" :style="{ color: (row.badge ?? 0) > 0 ? 'var(--c-ok)' : (row.badge ?? 0) < 0 ? 'var(--c-danger)' : '#999', fontWeight: 600, fontSize: '12px' }">{{ row.badge == null ? '—' : (row.badge > 0 ? '+' : '') + row.badge }}</span>
            <el-tag v-else size="small" :type="row.badge === 'completed' ? 'success' : row.badge === 'failed' ? 'danger' : 'info'">{{ { completed: '完成', failed: '失败', running: '执行中' }[row.badge] || row.badge }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="主机" width="60" align="center"><template #default="{ row }"><span class="mono">{{ row.hosts }}</span></template></el-table-column>
        <el-table-column label="问题" width="60" align="center">
          <template #default="{ row }"><span :style="{ color: row.issues ? 'var(--c-warning)' : 'var(--c-ok)', fontWeight: 600 }">{{ row.issues }}</span></template>
        </el-table-column>
        <el-table-column label="" width="50" align="center">
          <template #default="{ row }"><span style="color:var(--c-text-muted)">→</span></template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!recLoading && !recRows.length && !recMissing.length" :image-size="50" description="窗口内无巡检记录" />
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, Refresh, Loading, Download, Delete, ArrowDown } from '@element-plus/icons-vue'
import http from '@/api/http'
import { previewWithAuth, downloadWithAuth } from '@/utils/download'
import { useScoreColor } from '@/composables/useScoreColor'
import { useTimeFormat } from '@/composables/useTimeFormat'
import ZabbixProblemsPanel from '@/components/ZabbixProblemsPanel.vue'

const router = useRouter()
const route = useRoute()
const { scoreColor } = useScoreColor()
const { formatShort } = useTimeFormat()

// ─── 计划报告（v1.5.0 双轨）───
const plansList = ref<any[]>([])
const planRuns = ref<any[]>([])
const planLoading = ref(false)
const planFilter = ref<number | undefined>(undefined)

function planNameOf(pid: number) {
  return plansList.value.find((p: any) => p.id === pid)?.name || `计划#${pid}`
}

async function loadPlanRuns() {
  planLoading.value = true
  try {
    if (!plansList.value.length) plansList.value = (await http.get('/report-plans')) as any
    let q = '/digests?scope=plan&limit=20'
    if (planFilter.value) q += `&plan_id=${planFilter.value}`
    const res: any = await http.get(q)
    planRuns.value = res.items || []
  } catch { planRuns.value = [] }
  finally { planLoading.value = false }
}

// ─── 原始巡检记录钻取（v1.6.1 方案A）───
const recVisible = ref(false)
const recLoading = ref(false)
const recKind = ref<'plan' | 'global'>('plan')
const recTitle = ref('')
const recRows = ref<any[]>([])
const recMissing = ref<string[]>([])

async function openRecords(row: any, kind: 'plan' | 'global') {
  recKind.value = kind
  recTitle.value = kind === 'plan' ? `原始巡检记录 · ${planNameOf(row.plan_id)}` : '原始巡检记录 · 全局综合'
  recVisible.value = true
  recLoading.value = true
  recRows.value = []
  recMissing.value = []
  try {
    const d: any = await http.get(`/digests/${row.id}`)
    if (kind === 'plan') {
      // 计划轨：直接消费报告快照 trend_json（含 task_id），零新后端接口；
      // 缺失 = 计划当前关联模板集 − 报告覆盖集（反推，不依赖存储）
      const rows = d.trend_json || []
      recRows.value = rows.map((r: any) => ({
        name: r.template_name, time: r.run_at, score: r.score ?? r.avg_score,
        issues: r.issues ?? r.total_issues, hosts: r.hosts ?? r.total_hosts,
        badge: r.delta ?? r.score_delta, badgeKind: 'delta', task_id: r.task_id,
      }))
      const plan: any = plansList.value.find((p: any) => p.id === row.plan_id)
      if (plan) {
        const covered = new Set(rows.map((r: any) => r.template_name))
        recMissing.value = (plan.template_names || []).filter((n: string) => !covered.has(n))
      }
    } else {
      // 全局轨：按报告窗口拉全部已完成任务（含同模板多次）。
      // date_end 为排他边界 [start,end)，查询按 formatRange 口径收口到前一天
      const sd = (d.date_start || '').slice(0, 10)
      const ed = endDateParam(d.date_end)
      const res: any = await http.get(`/inspections/tasks?limit=100&start_date=${sd}&end_date=${ed}&status=completed`)
      const items = res.items ?? res ?? []
      recRows.value = (items as any[]).map((t: any) => ({
        name: t.template_name, time: formatShort(t.started_at), score: t.overall_score,
        issues: (t.warning_count || 0) + (t.error_count || 0) + (t.critical_count || 0),
        hosts: t.total_hosts || 0, badge: t.status, badgeKind: 'status', task_id: t.id,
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

function openTaskRow(r: any) {
  if (r.task_id) router.push('/tasks/' + r.task_id)
}

// ─── 列表 ───
const loading = ref(false)
const digests = ref<any[]>([])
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
    const res: any = await http.get(`/digests?${params}`)
    digests.value = res.items || []
    digestTotal.value = typeof res?.total === 'number' ? res.total : digests.value.length
  } finally { loading.value = false }
}

// 列表接口按 limit 截断（后端协议不变）：total 大于已返回条数时给用户可见提示
const digestTruncated = computed(() => digestTotal.value > digests.value.length)

function onReset() { dateRange.value = null; filterType.value = ''; loadData() }

function formatRange(row: any) {
  if (!row.date_start || !row.date_end) return '—'
  const s = new Date(row.date_start), e = new Date(row.date_end)
  const fmt = (d: Date) => `${(d.getMonth()+1).toString().padStart(2,'0')}-${d.getDate().toString().padStart(2,'0')}`
  if (row.period_type === 'daily') return fmt(e)
  return `${fmt(s)} ~ ${fmt(new Date(e.getTime() - 86400000))}`
}

// ─── 子报告抽屉 ───
const drawerVisible = ref(false)
const drawerLoading = ref(false)
const drawerData = ref<any>(null)
const drawerTitle = ref('')
const aiExpanded = ref(false)

// v1.9.0 双轨分流：计划报告（plan_id>0）计入模板覆盖数；全局周/月报（plan_id=0/缺失）为有数据天数
const drawerIsGlobal = computed(() => !drawerData.value?.plan_id)
const drawerFirstKpiLabel = computed(() => (drawerData.value?.plan_id ? '纳入计划' : '统计天数'))
// 逐日趋势：仅全局周/月报的 trend_json 为逐日序列（字段 date/avg_score/...），按 date 存在与否识别
const drawerTrend = computed(() => {
  const t: any = drawerData.value?.trend_json
  return Array.isArray(t) ? t.filter((r: any) => r && typeof r.date === 'string') : []
})

async function openDrawer(row: any) {
  const label = { daily: '日报', weekly: '周报', monthly: '月报' }[row.period_type] || ''
  drawerTitle.value = `综合巡检${label} · ${formatRange(row)}`
  drawerVisible.value = true; drawerLoading.value = true; drawerData.value = null; aiExpanded.value = false
  expandedCatKey.value = null
  try { drawerData.value = await http.get(`/digests/${row.id}`) }
  catch { ElMessage.error('加载子报告失败') }
  finally { drawerLoading.value = false }
}

function openChildReport(child: any) {
  if (!drawerData.value) return
  previewWithAuth(`/digests/${drawerData.value.id}/attachment/${child.id}?inline=1`, localStorage.getItem('patrol_token') || '')
}

function viewFullDetail(row: any) { router.push(`/reports/digest/${row.id}`) }

function exportDigest(row: any) {
  // 尊重后端 Content-Disposition 文件名；window.open(blob) 会丢文件名，改走 downloadWithAuth
  downloadWithAuth(`/digests/${row.id}/export`, localStorage.getItem('patrol_token') || '', `综合巡检报告_${row.id}.html`)
}

// ─── 分类分析（Phase 2: category_json）───
const catIcons: Record<string, string> = { infra: '⚡', service: '🔧', capacity: '💾', compute: '⚡', storage: '💾', network: '🌐', custom: '📊' }
const activeCategories = computed(() => {
  const cj = drawerData.value?.category_json
  if (!cj) return {}
  return Object.fromEntries(Object.entries(cj).filter(([_, v]: any) => v.total_checks > 0))
})
function statusClass(s: number) { return s >= 80 ? 'st-ok' : s >= 60 ? 'st-warn' : 'st-crit' }
function statusText(s: number) { return s >= 80 ? '健康' : s >= 60 ? '告警' : '严重' }

// v1.9.2：分类详情行内展开（单开手风琴，替代原右侧抽屉）
const expandedCatKey = ref<string | null>(null)
function toggleCat(key: string) {
  expandedCatKey.value = expandedCatKey.value === key ? null : key
}
const catDetail = computed(() =>
  expandedCatKey.value && activeCategories.value[expandedCatKey.value]
    ? activeCategories.value[expandedCatKey.value]
    : null)


// ─── 巡检记录（单次巡检报告列表 · 批量导出/删除）───
const tasks = ref<any[]>([])
const tasksLoading = ref(false)
const taskSelected = ref<any[]>([])
const taskFilterName = ref('')
const taskFilterTrigger = ref('')
const taskFilterDate = ref<[string, string] | null>(null)
const taskPage = ref(1)
const taskPageSize = 15
const taskTotal = ref(0)
// 列表接口按 limit=100 截断（后端协议不变）：total 大于已返回条数时提示缩小范围
const taskCountText = computed(() => (taskTotal.value ? `共 ${taskTotal.value} 条` : `共 ${tasks.value.length} 条`))
const taskTruncated = computed(() => taskTotal.value > tasks.value.length)
const pagedTasks = computed(() => {
  const start = (taskPage.value - 1) * taskPageSize
  return tasks.value.slice(start, start + taskPageSize)
})

async function loadTasks() {
  tasksLoading.value = true
  try {
    const params = new URLSearchParams({ limit: '100' })
    if (taskFilterName.value.trim()) params.set('template_name', taskFilterName.value.trim())
    if (taskFilterTrigger.value) params.set('trigger_type', taskFilterTrigger.value)
    if (taskFilterDate.value) {
      if (taskFilterDate.value[0]) params.set('start_date', taskFilterDate.value[0])
      if (taskFilterDate.value[1]) params.set('end_date', taskFilterDate.value[1])
    }
    const res: any = await http.get(`/inspections/tasks?${params}`)
    const items = res.items ?? res ?? []
    tasks.value = Array.isArray(items) ? items : []
    taskTotal.value = typeof res?.total === 'number' ? res.total : tasks.value.length
    if (taskPage.value > 1 && (taskPage.value - 1) * taskPageSize >= tasks.value.length) taskPage.value = 1
  } catch { tasks.value = [] }
  finally { tasksLoading.value = false }
}

function viewTaskReport(row: any) {
  previewWithAuth(`/reports/export/${row.id}?fmt=html`, localStorage.getItem('patrol_token') || '')
}

function exportTask(row: any, fmt: string) {
  downloadWithAuth(`/reports/export/${row.id}?fmt=${fmt}`, localStorage.getItem('patrol_token') || '', '')
}

const exporting = ref(false)
async function batchExport() {
  if (!taskSelected.value.length) { ElMessage.warning('请先勾选要导出的报告'); return }
  try {
    exporting.value = true
    const items = taskSelected.value.map((t: any) => ({ kind: 'task', id: t.id }))
    await downloadWithAuth('/reports/export-batch', localStorage.getItem('patrol_token') || '', '', 'POST', { items })
    ElMessage.success(`已导出 ${items.length} 份报告（HTML + PDF 压缩包）`)
  } catch { ElMessage.error('批量导出失败') }
  finally { exporting.value = false }
}

async function deleteTask(row: any) {
  try {
    await http.delete(`/reports/task/${row.id}`)
    tasks.value = tasks.value.filter((t: any) => t.id !== row.id)
    ElMessage.success('已删除')
  } catch { ElMessage.error('删除失败') }
}

const deleting = ref(false)
async function batchDelete() {
  try {
    await ElMessageBox.confirm(`确认删除选中的 ${taskSelected.value.length} 条报告？`, '批量删除', { type: 'warning' })
    deleting.value = true
    const ids = taskSelected.value.map((t: any) => t.id)
    await http.post('/reports/tasks/batch-delete', ids)
    tasks.value = tasks.value.filter((t: any) => !ids.includes(t.id))
    taskSelected.value = []
    ElMessage.success(`已删除 ${ids.length} 条`)
  } catch { /* 取消 */ }
  finally { deleting.value = false }
}

onMounted(() => {
  loadData(); loadTasks()
  if (route.query.plan) planFilter.value = Number(route.query.plan)   // 计划页「报告」入口带筛选
  loadPlanRuns()
})
</script>

<style scoped>
:deep(.clickable-row) { cursor: pointer; }
.rec-tip { font-size:12px;color:var(--c-text-sub);background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius:8px;padding:8px 12px;margin-bottom:12px;line-height:1.6 }
.card-head { display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px }
.ch-left { display:flex;align-items:center;gap:12px }
.ch-title { font-weight:700;font-size:13px }
.ch-sub { font-size:11px;color:var(--c-text-muted) }
.ch-trunc { font-size:11px;color:var(--c-warning);font-weight:600 }
.list-trunc { margin-top:6px;font-size:11px;color:var(--c-warning);font-weight:600 }
.ch-right { display:flex;align-items:center;gap:8px;flex-wrap:wrap }
.task-card { border:1px solid var(--c-border) !important;border-radius:10px !important }
:deep(.clickable-row:hover td) { background: var(--c-blue-soft) !important; }
.type-tag { display:inline-block;padding:1px 8px;border-radius:4px;font-size:10px;font-weight:600 }
.type-daily { background:var(--c-ok-soft);color:var(--c-ok) }
.type-weekly { background:var(--c-blue-soft);color:var(--c-blue) }
.type-monthly { background:var(--c-purple-soft);color:var(--c-purple) }
.score-cell { display:flex;align-items:center;gap:8px }
.score-bar-bg { flex:1;height:5px;background:var(--c-tag-bg,var(--c-border));border-radius:3px;overflow:hidden }
.score-bar-fill { height:100%;border-radius:3px;transition:width 0.3s }
.score-num { font-weight:700;font-size:12px;font-family:'JetBrains Mono',monospace;min-width:28px;text-align:right }
.mono { font-family:'JetBrains Mono',monospace;font-size:12px;color:var(--c-text-sub) }

.drawer-kpi { display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:16px }
.dkpi-item { text-align:center;padding:12px 8px;background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius:8px }
.dkpi-num { font-size:22px;font-weight:900;font-family:'JetBrains Mono',monospace;line-height:1.2 }
.dkpi-label { font-size:10px;color:var(--c-text-muted);margin-top:4px;text-transform:uppercase;letter-spacing:0.5px }

.drawer-ai { background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius:8px;padding:12px 14px;margin-bottom:4px }
.drawer-ai-head { display:flex;align-items:center;gap:6px;margin-bottom:8px }
.drawer-ai-title { font-size:13px;font-weight:600;color:var(--c-heading) }
.drawer-ai-body { font-size:12px;line-height:1.7;color:var(--c-text-sub) }
.drawer-ai-body.collapsed { max-height:80px;overflow:hidden;mask-image:linear-gradient(to bottom,#000 50%,transparent 100%);-webkit-mask-image:linear-gradient(to bottom,#000 50%,transparent 100%) }
.drawer-ai-empty { text-align:center;font-size:12px;color:var(--c-text-muted);padding:16px;background:var(--c-soft-bg);border:1px solid var(--c-border);border-radius:8px }
.ai-badge { display:inline-block;padding:0 5px;border-radius:3px;font-size:9px;font-weight:700;background:#000;color:#fff;letter-spacing:0.5px }

/* 分类行（Phase 2） */
.cat-row { display:flex;align-items:center;gap:8px;padding:8px 12px;border:1px solid var(--c-border);border-radius:8px;margin-bottom:6px;cursor:pointer;transition:all 0.15s }
.cat-row:hover { border-color:var(--c-blue);background:var(--c-blue-soft) }
.cat-icon { font-size:16px;flex-shrink:0 }
.cat-name { font-weight:600;font-size:13px;min-width:70px }
.cat-score { font-weight:700;font-family:'JetBrains Mono',monospace;font-size:13px;min-width:40px }
.cat-status { font-size:10px;font-weight:600;padding:2px 8px;border-radius:9999px;border:1px solid transparent;white-space:nowrap }
.st-ok { background:var(--c-ok-soft);color:var(--c-ok) }
.st-warn { background:var(--c-warn-soft);color:var(--c-warning) }
.st-err { background:var(--c-danger-soft);color:var(--c-danger) }
.st-crit { background:var(--c-danger-soft);color:var(--c-danger) }
.cat-bar { flex:1;height:4px;background:var(--c-tag-bg);border-radius:2px;overflow:hidden;min-width:60px }
.cat-bar-fill { height:100%;border-radius:2px }
.cat-stats { font-size:10px;color:var(--c-text-sub);white-space:nowrap;font-family:'JetBrains Mono',monospace }
.cat-arrow { color:var(--c-text-muted);font-size:14px }

/* 分类抽屉 */
.drawer-summary { text-align:center;padding:16px;background:var(--c-soft-bg);border-radius:8px;border:1px solid var(--c-border) }
.drawer-score { font-size:36px;font-weight:900;font-family:'JetBrains Mono',monospace }
.drawer-label { font-size:12px;color:var(--c-text-sub);margin-top:4px }
.drawer-sev-bar { display:flex;justify-content:center;gap:12px;margin-top:8px;font-size:11px;font-weight:600 }
.drawer-host-row { padding:8px 0;border-bottom:1px solid var(--c-border) }
.drawer-host-row:last-child { border-bottom:none }
.drawer-issue-row { display:flex;align-items:center;gap:6px;padding:6px 0;font-size:12px;border-bottom:1px solid var(--c-border) }
.drawer-issue-row:last-child { border-bottom:none }
.di-sev { display:inline-block;width:8px;height:8px;border-radius:50%;flex-shrink:0 }
.di-warning { background:var(--c-warning) }
.di-error { background:var(--c-danger) }
.di-critical { background:var(--c-danger) }

@media (max-width:768px) { .page-container { padding:0 8px } .drawer-kpi { grid-template-columns:repeat(2,1fr) } }

/* v1.9.2 分类行内展开 */
.cat-detail { margin:-2px 0 10px; padding:14px; background:var(--c-soft-bg); border:1px solid var(--c-border); border-radius:10px; }
.cat-row.is-open, .category-row.is-open { border-color:var(--c-blue); background:var(--c-blue-soft) }
.cat-row .cat-arrow, .category-row .cat-arrow { transition:transform 0.15s ease; display:inline-block }
.cat-row.is-open .cat-arrow, .category-row.is-open .cat-arrow { transform:rotate(90deg) }


/* 分类分析：两段式行排版 + 行式详情头，杜绝单行拥挤 */
.category-row, .cat-row { display:block; gap:0; padding:11px 14px; }
.cat-name { min-width:0; font-size:13.5px; color:var(--c-heading); white-space:nowrap; }
.cat-score { min-width:0; font-size:16px; font-weight:800; }
.cat-score em { font-style:normal; font-size:11px; color:var(--c-text-muted); margin-left:1px; }
.cr-top { display:flex; align-items:center; gap:10px; }
.cr-spacer { flex:1; }
.cat-status { flex-shrink:0; }
.cat-arrow { flex-shrink:0; }
.cr-bar { display:flex; gap:2px; height:6px; border-radius:3px; overflow:hidden; background:var(--c-tag-bg); margin:10px 0 7px; }
.cr-bar-seg { height:100%; min-width:0; }
.seg-ok { background:var(--c-ok); } .seg-warn { background:var(--c-warning); }
.seg-err { background:var(--c-danger); } .seg-crit { background:var(--c-danger); }
.cr-counts { display:flex; gap:14px; flex-wrap:wrap; font-size:11px; color:var(--c-text-sub); font-family:'JetBrains Mono',monospace; }
.cr-count { display:inline-flex; align-items:center; gap:5px; }
.cr-dot { width:7px; height:7px; border-radius:50%; display:inline-block; }
.c-ok{background:var(--c-ok)} .c-warn{background:var(--c-warning)} .c-err{background:var(--c-danger)} .c-crit{background:var(--c-danger)}
.ds-head { display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:11px 14px; background:var(--c-soft-bg); border:1px solid var(--c-border); border-radius:10px; }
.ds-score { font-size:24px; font-weight:900; font-family:'JetBrains Mono',monospace; line-height:1.1; }
.ds-score em { font-style:normal; font-size:11px; color:var(--c-text-muted); }
.ds-label { font-size:13px; font-weight:600; color:var(--c-text-sub); }
.ds-spacer { flex:1; }
.ds-pill { font-size:11px; font-weight:600; padding:2px 9px; border-radius:999px; border:1px solid transparent; white-space:nowrap; font-family:'JetBrains Mono',monospace; }
.p-ok{color:var(--c-ok);background:var(--c-ok-soft)} .p-warn{color:var(--c-warning);background:var(--c-warn-soft)}
.p-err{color:var(--c-danger);background:var(--c-danger-soft)} .p-crit{color:var(--c-danger);background:var(--c-danger-soft)}
.cat-detail .drawer-host-row { display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; padding:9px 2px; }
.cat-detail .drawer-host-row > div { flex-basis:100%; }
.cat-detail .drawer-issue-row { display:flex; align-items:center; gap:8px; flex-wrap:wrap; padding:7px 0; }
.cat-detail .drawer-issue-row > span:nth-child(2) { white-space:nowrap; }
.cat-detail .drawer-issue-row > span:nth-child(3) { flex:1; min-width:140px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.cat-detail .drawer-issue-row > span:last-child { white-space:nowrap; }
@media (max-width:640px){ .cr-counts { gap:10px; } }

</style>
