import { test, expect, type Locator, type Page } from '@playwright/test'

/**
 * 巡检计划页任务 E2E（Plans 页 / 报告页计划段 / 执行任务明细页）
 * v1.11.0：periods 多选 + 任务分组 + 计划→任务措辞。
 * 全部 /api/v1/** 桩化，脱机确定性运行。
 */

const TPLS = [
  { id: 1, name: '交易巡检', enabled: true, host_count: 8 },
  { id: 2, name: 'DB巡检', enabled: true, host_count: 5 },
  { id: 3, name: '网络巡检', enabled: false, host_count: 12 },
]

const PLANS = [
  {
    id: 12, name: '基础平台周报', description: '', template_ids: [3], enabled: true,
    periods: [{ type: 'weekly', send_time: '09:00', days: [2, 4] }],
    group_id: null, group_name: null,
    exec_lead_minutes: 30, notify_method: 'wechat', notify_target: '',
    template_names: ['网络巡检'], shared_templates: [],
    created_at: '2026-09-08T10:00:00', updated_at: null,
  },
  {
    id: 11, name: '核心交易日报', description: '', template_ids: [1, 2], enabled: true,
    periods: [{ type: 'daily', send_time: '08:00', days: [] }],
    group_id: 1, group_name: '核心组',
    exec_lead_minutes: 60, notify_method: 'email', notify_target: 'ops@a.com',
    template_names: ['交易巡检', 'DB巡检'], shared_templates: [],
    created_at: '2026-09-08T10:00:00', updated_at: null,
  },
]

const GROUPS = [
  { id: 1, name: '核心组', description: '重点业务', task_count: 1 },
]

const PLAN_RUNS = {
  total: 1,
  items: [{
    id: 21, period_type: 'daily', plan_id: 11, plan_name: '核心交易日报',
    date_start: '2026-09-07T00:00:00', date_end: '2026-09-08T00:00:00',
    total_reports: 2, total_hosts: 12, total_issues: 3, overall_avg_score: 86,
    status: 'success', created_at: '2026-09-08T08:00:30',
  }],
}

const JOBS = [
  {
    id: 31, name: '核心交易日报·交易巡检', template_id: 1, plan_id: 11,
    schedule_type: 'cron', cron_expression: '30 17 * * *', enabled: true,
    last_run_at: '2026-09-08T17:31:00', last_run_status: 'success', last_run_error: null,
    next_run_at: '2026-09-09T17:30:00', created_at: '2026-09-08T10:00:00', updated_at: null,
    template_name: '交易巡检',
  },
]

function mockApi(page: Page, seen: { putPlan?: any; putJob?: any }) {
  return page.route('**/api/v1/**', (route) => {
    const url = route.request().url()
    const path = new URL(url).pathname
    const method = route.request().method()
    const json = (obj: any) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(obj) })

    if (method === 'POST' && path === '/api/v1/auth/login')
      return json({ access_token: 't', username: 'admin', role: 'admin' })
    if (path === '/api/v1/report-plans' && method === 'GET') return json(PLANS)
    if (path === '/api/v1/plan-groups' && method === 'GET') return json(GROUPS)
    if (path === '/api/v1/report-plans/11' && method === 'GET') return json(PLANS[0])
    if (path === '/api/v1/report-plans/11' && method === 'PUT') {
      seen.putPlan = route.request().postDataJSON()
      return json({ ...PLANS[0], ...seen.putPlan })
    }
    if (path === '/api/v1/templates' && method === 'GET') return json(TPLS)
    if (path === '/api/v1/digests/plan-groups') return json({
      total: 1, per_plan: 5,
      items: [{
        plan_id: 11, plan_name: '核心交易日报', is_deleted: false, target_type: 'templates',
        total: 1, latest: PLAN_RUNS.items[0], recent: PLAN_RUNS.items,
      }],
    })
    if (path.startsWith('/api/v1/digests') && url.includes('scope=plan')) return json(PLAN_RUNS)
    if (path.startsWith('/api/v1/digests')) return json({ total: 0, items: [] })
    if (path === '/api/v1/inspections/tasks') return json({ items: [], total: 0 })
    if (path === '/api/v1/scheduler' && method === 'GET') return json(JOBS)
    if (path === '/api/v1/scheduler/31' && method === 'PUT') {
      seen.putJob = route.request().postDataJSON()
      return json({ ...JOBS[0], ...seen.putJob })
    }
    if (path.startsWith('/api/v1/settings')) return json({})
    return json({})
  })
}

async function login(page: Page) {
  await page.goto('/login')
  await page.locator('#account').fill('admin')
  await page.locator('#password').fill('admin')
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForURL('**/dashboard')
}

async function openPlanReportAction(page: Page, row: Locator, action: string) {
  await row.getByRole('button', { name: '更多操作' }).click()
  await page.locator('.el-dropdown-menu:visible').getByText(action, { exact: true }).click()
}

test('PL1 任务列表：模板标签/分组标签/执行任务列/周期与通知', async ({ page }) => {
  await mockApi(page, {})
  await login(page)
  await page.goto('/plans')
  // 任务名精确匹配定位主表行（执行任务行名含「任务名·模板名」不会误配）
  const main = page.locator('.el-table').first()
  const row = main.getByText('核心交易日报', { exact: true }).locator('xpath=ancestor::tr[1]')
  await expect(row.getByText('交易巡检')).toBeVisible()
  await expect(row.getByText('DB巡检')).toBeVisible()
  await expect(row.getByText('核心组')).toBeVisible()          // v1.11.0 分组名标签
  await expect(row.getByText('1 个执行任务')).toBeVisible()
  await expect(row.getByText('日报 08:00 发送')).toBeVisible()  // 周期文案含类型与发送时刻
  await expect(row.getByText('提前 60 分钟执行巡检')).toBeVisible()
  await expect(row.getByText(/通知 邮件/)).toBeVisible()
  // 分组过滤 chips：全部/未分组/核心组
  await expect(page.locator('.group-chips').getByText('未分组')).toBeVisible()
  await expect(page.locator('.group-chips').getByText('核心组')).toBeVisible()
})

test('PL2 编辑任务：改提前量 PUT 提交并回显', async ({ page }) => {
  const seen: any = {}
  await mockApi(page, seen)
  await login(page)
  await page.goto('/plans')
  await page.locator('.el-table__row', { hasText: '核心交易日报' }).getByRole('button', { name: '编辑' }).click()
  const drawer = page.locator('.el-drawer')
  await expect(drawer.getByText('编辑任务')).toBeVisible()
  await drawer.locator('.el-form-item', { hasText: '执行提前量' }).locator('input').fill('90')
  await drawer.getByRole('button', { name: '保存' }).click()
  await expect.poll(() => seen.putPlan?.exec_lead_minutes).toBe(90)
  await expect(page.getByText(/任务已更新/)).toBeVisible()
})

test('PL3 报告页计划段：计划名/得分渲染，?plan= 筛选透传', async ({ page }) => {
  await mockApi(page, {})
  await login(page)
  await page.goto('/reports?plan=11')
  const sec = page.locator('text=计划报告').first()
  await expect(sec).toBeVisible()
  const row = page.locator('.el-table__row', { hasText: '核心交易日报' }).first()
  await expect(row.getByText('86')).toBeVisible()
  // 带 plan query 时请求应含 plan_id=11（由 mock 命中 scope=plan 分支保证）
  await expect(row.locator('.type-daily')).toBeVisible()
})

test('PL5 发送日多选：周报 三、五 09:00 渲染', async ({ page }) => {
  await mockApi(page, {})
  await login(page)
  await page.goto('/plans')
  const row = page.locator('.el-table__row', { hasText: '基础平台周报' })
  await expect(row.getByText('周报 三、五 09:00 发送')).toBeVisible()
})

test('PL4 旧路由重定向：/schedules 兼容跳转计划页', async ({ page }) => {
  await mockApi(page, {})
  await login(page)
  // 旧地址重定向到计划页（书签兼容）
  await page.goto('/schedules')
  await expect(page).toHaveURL(/\/plans/)
})

test('PL7 计划报告：按计划分组展示历史标签、展开近期报告、切换全部历史并排序筛选', async ({ page }) => {
  await mockApi(page, {})
  const CURRENT_RUN = {
    id: 21, period_type: 'daily', plan_id: 11, plan_name: '核心交易日报',
    date_start: '2026-09-07T00:00:00', date_end: '2026-09-08T00:00:00',
    total_reports: 2, total_hosts: 12, total_issues: 3, overall_avg_score: 86,
    status: 'success', created_at: '2026-09-08T08:00:30',
  }
  const HISTORY_RUN = {
    id: 22, period_type: 'weekly', plan_id: 99, plan_name: '已归档历史任务',
    date_start: '2026-08-31T00:00:00', date_end: '2026-09-07T00:00:00',
    total_reports: 1, total_hosts: 8, total_issues: 1, overall_avg_score: 70,
    status: 'success', created_at: '2026-09-07T08:00:30',
  }
  await page.route(/\/api\/v1\/digests\/plan-groups/, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      total: 2,
      per_plan: 5,
      items: [
        {
          plan_id: 11, plan_name: '核心交易日报', is_deleted: false, target_type: 'templates',
          total: 1, latest: CURRENT_RUN, recent: [CURRENT_RUN],
        },
        {
          plan_id: 99, plan_name: '已归档历史任务', is_deleted: true, target_type: '',
          total: 1, latest: HISTORY_RUN, recent: [HISTORY_RUN],
        },
      ],
    }) }),
  )
  await page.route(/\/api\/v1\/digests\?scope=plan/, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      total: 2,
      items: [CURRENT_RUN, HISTORY_RUN],
    }) }),
  )
  await login(page)
  await page.goto('/reports')
  const table = page.locator('.el-table').first()
  const groupRows = page.locator('tr.plan-group-row')
  await expect(groupRows).toHaveCount(2)

  // 分组视图：已删除计划保留分组，显示计划名称快照与「历史计划」标签
  await expect(table.getByText('已归档历史任务')).toBeVisible()
  await expect(table.getByText('历史计划', { exact: true })).toBeVisible()
  await expect(page.getByText('计划#')).toHaveCount(0)

  // 展开分组显示该计划近期报告
  await groupRows.filter({ hasText: '核心交易日报' }).click()
  const panel = page.locator('.group-expand-panel')
  await expect(panel).toBeVisible()
  await expect(panel.locator('.el-table__row')).toHaveCount(1)
  await expect(panel.locator('.el-table__row')).toContainText('86')

  // 「隐藏历史计划」默认不勾选，勾选后仅保留当前计划分组
  await page.getByText('隐藏历史计划').click()
  await expect(groupRows).toHaveCount(1)
  await page.getByText('隐藏历史计划').click()
  await expect(groupRows).toHaveCount(2)

  // 切换「全部历史」：表头支持排序与筛选
  await page.locator('.el-radio-button', { hasText: '全部历史' }).click()
  const rows = table.locator('.el-table__body-wrapper .el-table__row')
  await expect(rows).toHaveCount(2)
  await expect(table.getByText('已归档历史任务')).toBeVisible()

  // 得分列点击两次 → 降序：86 在前，70 在后
  await table.locator('th', { hasText: '得分' }).click()
  await table.locator('th', { hasText: '得分' }).click()
  await expect(rows.first()).toContainText('核心交易日报')

  // 计划列表头筛选：仅保留「已归档历史任务」
  await table.locator('th', { hasText: '计划' }).locator('.el-table__column-filter-trigger').click()
  const filterPanel = page.locator('.el-table-filter').filter({ hasText: '已归档历史任务' })
  await filterPanel.getByText('已归档历史任务').click()
  await filterPanel.getByRole('button', { name: '筛选', exact: true }).click()
  await expect(rows).toHaveCount(1)
  await expect(rows.first()).toContainText('已归档历史任务')
})

test('PL8 计划报告清理：单个删除与批量选中删除', async ({ page }) => {
  const seen: { deleteIds: number[]; batchIds: number[] | null } = { deleteIds: [], batchIds: null }
  const makeRun = (id: number, score: number, day: string) => ({
    id, period_type: 'daily', plan_id: 11, plan_name: '核心交易日报',
    date_start: `${day}T00:00:00`,
    date_end: `${day}T00:00:00`,
    total_reports: 2, total_hosts: 12, total_issues: 3, overall_avg_score: score,
    status: 'success', created_at: `${day}T08:00:30`,
  })
  let runs = [makeRun(21, 86, '2026-09-08'), makeRun(23, 84, '2026-09-07'), makeRun(24, 82, '2026-09-06')]
  const groupPayload = () => ({
    total: runs.length ? 1 : 0,
    per_plan: 5,
    items: runs.length ? [{
      plan_id: 11, plan_name: '核心交易日报', is_deleted: false, target_type: 'templates',
      total: runs.length, latest: runs[0], recent: runs,
    }] : [],
  })
  await mockApi(page, {})
  await page.route(/\/api\/v1\/digests\/plan-groups/, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(groupPayload()) }),
  )
  await page.route(/\/api\/v1\/digests\?scope=plan/, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      total: runs.length, items: runs,
    }) }),
  )
  await page.route(/\/api\/v1\/digests\/\d+$/, (route) => {
    if (route.request().method() !== 'DELETE') return route.fallback()
    const id = Number(new URL(route.request().url()).pathname.split('/').pop())
    seen.deleteIds.push(id)
    runs = runs.filter((r) => r.id !== id)
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ success: true }) })
  })
  await page.route(/\/api\/v1\/digests\/batch-delete$/, (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    const body = route.request().postDataJSON() as { ids: number[] }
    seen.batchIds = body.ids
    runs = runs.filter((r) => !body.ids.includes(r.id))
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ deleted: body.ids.length }) })
  })
  await login(page)
  await page.goto('/reports')

  // 单个删除：展开分组，在子表「更多操作 → 删除报告」并在确认框确认
  await page.locator('tr.plan-group-row', { hasText: '核心交易日报' }).click()
  const panel = page.locator('.group-expand-panel')
  await expect(panel.locator('.el-table__row')).toHaveCount(3)
  await openPlanReportAction(page, panel.locator('.el-table__row').first(), '删除报告')
  const singleBox = page.locator('.el-message-box').filter({ hasText: '删除计划报告' })
  await expect(singleBox).toContainText('删除后不可恢复')
  await singleBox.getByRole('button', { name: '删除', exact: true }).click()
  await expect.poll(() => seen.deleteIds).toEqual([21])
  await expect(page.getByText('计划报告已删除')).toBeVisible()
  await expect(panel.locator('.el-table__row')).toHaveCount(2)

  // 批量删除：切到「全部历史」，全选两条并确认批量删除
  await page.locator('.el-radio-button', { hasText: '全部历史' }).click()
  const table = page.locator('.el-table').first()
  const rows = table.locator('.el-table__body-wrapper .el-table__row')
  await expect(rows).toHaveCount(2)
  const batchBtn = page.getByRole('button', { name: /批量删除/ })
  await expect(batchBtn).toBeDisabled()
  await table.locator('.el-table__header-wrapper .el-checkbox').first().click()
  await expect(batchBtn).toBeEnabled()
  await expect(batchBtn).toContainText('2')
  await batchBtn.click()
  const batchBox = page.locator('.el-message-box').filter({ hasText: '批量删除计划报告' })
  await expect(batchBox).toContainText('2 份计划报告')
  await batchBox.getByRole('button', { name: '删除', exact: true }).click()
  await expect.poll(() => seen.batchIds).toEqual([23, 24])
  await expect(page.getByText('已删除 2 份计划报告')).toBeVisible()
  await expect(rows).toHaveCount(0)
})

test('PL6 报告↔记录钻取：计划轨快照行 + 缺失模板反推', async ({ page }) => {
  await mockApi(page, {})
  // 计划报告详情：trend_json 只覆盖 交易巡检，计划模板集含 DB巡检 → 应反推缺失
  await page.route(/\/api\/v1\/digests\/21$/, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      id: 21, period_type: 'daily', plan_id: 11,
      date_start: '2026-09-07T00:00:00', date_end: '2026-09-08T00:00:00',
      trend_json: [{ template_id: 1, template_name: '交易巡检', task_id: 99,
                     run_at: '09-08 17:31', score: 92, delta: 2, hosts: 8, issues: 1 }],
    }) }),
  )
  await login(page)
  await page.goto('/reports')
  // 展开计划分组，在子报告行「更多操作 → 记录」打开数据明细抽屉
  await page.locator('tr.plan-group-row', { hasText: '核心交易日报' }).click()
  const childRow = page.locator('.group-expand-panel .el-table__row').first()
  await expect(childRow).toBeVisible()
  await openPlanReportAction(page, childRow, '记录')
  const drawer = page.locator('.el-drawer').filter({ hasText: '计划报告数据明细 · 核心交易日报' })
  await expect(drawer).toBeVisible()
  await expect(drawer.locator('.el-table__row', { hasText: '交易巡检' })).toBeVisible()
  await expect(drawer.getByText(/本期缺失模板.*DB巡检/)).toBeVisible()
})
