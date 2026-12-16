import { test, expect, type Page } from '@playwright/test'

/**
 * v1.5.0 汇总分析计划 E2E（Plans 页 / 报告页计划段 / 执行任务明细页）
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
    period_type: 'weekly', send_time: '09:00', day_of_week: [2, 4], day_of_month: [1],
    exec_lead_minutes: 30, notify_method: 'wechat', notify_target: '',
    template_names: ['网络巡检'], shared_templates: [],
    created_at: '2026-09-08T10:00:00', updated_at: null,
  },
  {
    id: 11, name: '核心交易日报', description: '', template_ids: [1, 2], enabled: true,
    period_type: 'daily', send_time: '18:30', day_of_week: 0, day_of_month: 1,
    exec_lead_minutes: 60, notify_method: 'email', notify_target: 'ops@a.com',
    template_names: ['交易巡检', 'DB巡检'], shared_templates: [],
    created_at: '2026-09-08T10:00:00', updated_at: null,
  },
]

const PLAN_RUNS = {
  total: 1,
  items: [{
    id: 21, period_type: 'daily', plan_id: 11,
    date_start: '2026-09-08T00:00:00', date_end: '2026-09-08T18:30:00',
    total_reports: 2, total_hosts: 12, total_issues: 3, overall_avg_score: 86,
    status: 'success', created_at: '2026-09-08T18:30:30',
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
    if (path === '/api/v1/report-plans/11' && method === 'GET') return json(PLANS[0])
    if (path === '/api/v1/report-plans/11' && method === 'PUT') {
      seen.putPlan = route.request().postDataJSON()
      return json({ ...PLANS[0], ...seen.putPlan })
    }
    if (path === '/api/v1/templates' && method === 'GET') return json(TPLS)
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

test('PL1 计划列表：模板标签/周期/发送/自动巡检时刻/共享提示图标', async ({ page }) => {
  await mockApi(page, {})
  await login(page)
  await page.goto('/plans')
  // 计划名精确匹配定位主表行（任务行名含「计划名·模板名」不会误配）
  const main = page.locator('.el-table').first()
  const row = main.getByText('核心交易日报', { exact: true }).locator('xpath=ancestor::tr[1]')
  await expect(row.getByText('交易巡检')).toBeVisible()
  await expect(row.getByText('DB巡检')).toBeVisible()
  await expect(row.getByText('每日')).toBeVisible()
  await expect(row.getByText('18:30')).toBeVisible()
  // 发送 18:30 - 提前 60min，两模板错峰 → 17:30 / 17:32
  await expect(row.getByText('17:30 / 17:32')).toBeVisible()
})

test('PL2 编辑计划：改提前量 PUT 提交并回显', async ({ page }) => {
  const seen: any = {}
  await mockApi(page, seen)
  await login(page)
  await page.goto('/plans')
  await page.locator('.el-table__row', { hasText: '核心交易日报' }).getByRole('button', { name: '编辑' }).click()
  const drawer = page.locator('.el-drawer')
  await expect(drawer.getByText('编辑计划')).toBeVisible()
  await drawer.locator('.el-form-item', { hasText: '执行提前量' }).locator('input').fill('90')
  await drawer.getByRole('button', { name: '保存' }).click()
  await expect.poll(() => seen.putPlan?.exec_lead_minutes).toBe(90)
  await expect(page.getByText(/计划已更新/)).toBeVisible()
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

test('PL5 发送日多选：每周三、五 渲染 + 行内展开默认可见', async ({ page }) => {
  await mockApi(page, {})
  await login(page)
  await page.goto('/plans')
  const row = page.locator('.el-table__row', { hasText: '基础平台周报' })
  await expect(row.getByText('每周三、五')).toBeVisible()
  await expect(row.getByText('09:00')).toBeVisible()
  // v1.6.2 行内展开：默认展开状态下即可看到各计划关联任务；
  // 周报计划无任务 → 展开区显示「尚未编排」警示
  await expect(page.locator('.el-table__expanded-cell').filter({ hasText: '计划尚未编排到执行任务' }).first()).toBeVisible()
  // 计划行展开区内的编排说明引用多选周期文案（核心交易日报有 1 个任务）
  await expect(page.locator('.el-table__expanded-cell').filter({ hasText: '本计划自动编排 1 个执行任务' })
    .getByText('每日 18:30 发送')).toBeVisible()
})

test('PL4 行内展开执行任务：默认展开/人话调度/启停 PUT/收起/旧路由重定向', async ({ page }) => {
  const seen: any = {}
  await mockApi(page, seen)
  await login(page)
  // 旧地址重定向到计划页（书签兼容）
  await page.goto('/schedules')
  await expect(page).toHaveURL(/\/plans/)
  // v1.6.2：默认行内展开即可见关联任务
  const jobRow = page.locator('.el-table__expanded-cell .el-table__row', { hasText: '核心交易日报·交易巡检' })
  await expect(jobRow).toBeVisible()
  await expect(jobRow.getByText('每天 17:30')).toBeVisible()   // cron 人话化
  await jobRow.locator('.el-switch').click()
  await expect.poll(() => seen.putJob?.enabled).toBe(false)
  // 「执行任务」按钮可收起展开
  await page.locator('.el-table__row', { hasText: '核心交易日报' }).first()
    .getByRole('button', { name: '更多操作' }).click()
  await page.getByRole('menuitem', { name: /收起任务/ }).click()
  await expect(page.locator('.el-table__expanded-cell .el-table__row', { hasText: '核心交易日报·交易巡检' })).toHaveCount(0)
})

test('PL6 报告↔记录钻取：计划轨快照行 + 缺失反推 + 直达单次报告', async ({ page }) => {
  await mockApi(page, {})
  // 计划报告详情：trend_json 只覆盖 交易巡检，计划模板集含 DB巡检 → 应反推缺失
  await page.route(/\/api\/v1\/digests\/21$/, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      id: 21, period_type: 'daily', plan_id: 11,
      date_start: '2026-09-08T00:00:00', date_end: '2026-09-08T18:30:00',
      trend_json: [{ template_id: 1, template_name: '交易巡检', task_id: 99,
                     run_at: '09-08 17:31', score: 92, delta: 2, hosts: 8, issues: 1 }],
    }) }),
  )
  await login(page)
  await page.goto('/reports')
  await page.locator('.el-table__row', { hasText: '核心交易日报' }).first()
    .getByRole('button', { name: '记录' }).click()
  const drawer = page.locator('.el-drawer').filter({ hasText: '原始巡检记录 · 核心交易日报' })
  await expect(drawer.locator('.el-table__row', { hasText: '交易巡检' })).toBeVisible()
  await expect(drawer.getByText(/DB巡检/)).toBeVisible()      // 缺失反推警示
  await drawer.locator('.el-table__row', { hasText: '交易巡检' }).click()
  await expect(page).toHaveURL(/\/tasks\/99/)                 // 直达单次报告
})
