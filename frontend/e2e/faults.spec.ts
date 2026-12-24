import { test, expect, type Page } from '@playwright/test'

/** 故障分析页 E2E：巡检报告问题 + Zabbix 活跃问题统一归集、筛选、展开与 AI 分析 */

const PATROL_ISSUES = [
  {
    id: 901, severity: 'critical', severity_label: '严重',
    description: 'db-master — 磁盘使用率：94.2%', host_name: 'db-master', check_name: '磁盘使用率',
    current_value: '94.2%', task_name: '核心交易系统巡检', task_id: 100, alert_count: 5,
    suggestion: '清理日志和临时文件，考虑扩容存储', source: 'patrol',
    triggered_at: '2026-12-16 08:30', is_resolved: false, duration_hours: 3.5,
    ai_suggestion: '', suggestion_source: 'template',
  },
  {
    id: 902, severity: 'error', severity_label: '错误',
    description: 'erp-app-01 — CPU 使用率：91.0%', host_name: 'erp-app-01', check_name: 'CPU 使用率',
    current_value: '91.0%', task_name: '核心交易系统巡检', task_id: 101, alert_count: 3,
    suggestion: '检查进程负载，考虑扩容或优化代码', source: 'patrol',
    triggered_at: '2026-12-16 08:00', is_resolved: false, duration_hours: 1.2,
    ai_suggestion: '应用 erp-app-01 的 CPU 持续高于阈值，建议先排查高负载进程。', suggestion_source: 'ai',
  },
]

const ZABBIX_PROBLEMS = [
  { eventid: 1001, name: 'CPU 使用率过高', severity: 4, severity_label: '严重', clock: 1765900000, acknowledged: false, hosts: [{ hostid: 'a', name: 'erp-app-01' }, { hostid: 'b', name: 'erp-app-02' }] },
  { eventid: 1003, name: 'CPU 使用率过高', severity: 4, severity_label: '严重', clock: 1765901000, acknowledged: false, hosts: [{ hostid: 'a', name: 'erp-app-01' }] },
  { eventid: 1004, name: 'CPU 使用率过高', severity: 4, severity_label: '严重', clock: 1765902000, acknowledged: false, hosts: [{ hostid: 'b', name: 'erp-app-02' }] },
  { eventid: 1002, name: '磁盘空间不足', severity: 3, severity_label: '一般严重', clock: 1765899000, acknowledged: true, hosts: [{ hostid: 'c', name: 'db-master' }] },
  { eventid: 2001, name: '虚拟机未运行 on esxi-01', severity: 2, severity_label: '警告', clock: 1765898000, acknowledged: false, hosts: [{ hostid: 'd', name: 'esxi-01' }] },
]

const RESOLVED_PROBLEMS = [
  { eventid: 3001, recovery_eventid: 4001, name: '磁盘空间不足', severity: 3, severity_label: '一般严重', clock: 1765900000, r_clock: 1765903600, duration_seconds: 3600, acknowledged: true, hosts: [{ hostid: 'c', name: 'db-master' }] },
  { eventid: 3002, recovery_eventid: 4002, name: 'CPU 使用率过高', severity: 4, severity_label: '严重', clock: 1765900000, r_clock: 1765907200, duration_seconds: 7200, acknowledged: false, hosts: [{ hostid: 'a', name: 'erp-app-01' }, { hostid: 'b', name: 'erp-app-02' }] },
]

function mockApi(page: Page, seen: { ai?: any; dispose?: any; batch?: any }, resolved: typeof RESOLVED_PROBLEMS = RESOLVED_PROBLEMS) {
  return page.route('**/api/v1/**', (route) => {
    const url = route.request().url()
    const path = new URL(url).pathname
    const method = route.request().method()
    const json = (obj: any) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(obj) })

    if (method === 'POST' && path === '/api/v1/auth/login')
      return json({ access_token: 't', username: 'admin', role: 'admin' })
    if (path === '/api/v1/reports/recent-issues') return json(PATROL_ISSUES)
    if (path === '/api/v1/reports/zabbix-problems') return json({ items: ZABBIX_PROBLEMS, total: ZABBIX_PROBLEMS.length })
    if (path === '/api/v1/reports/zabbix-resolved-problems') return json({ items: resolved, total: resolved.length, days: 7 })
    if (path === '/api/v1/faults/resolved') {
      const sp = new URL(url).searchParams
      const kw = (sp.get('keyword') || '').toLowerCase()
      const src = sp.get('source') || 'all'
      const lv = sp.get('level') || 'all'
      const sevMap: Record<number, string> = { 4: 'crit', 3: 'high', 2: 'warn', 1: 'info', 0: 'info' }
      let items = resolved.map((r) => ({
        source: 'zabbix', key: `zabbix-rec-${r.recovery_eventid}`,
        title: r.name, severity: sevMap[Number(r.severity)] || 'info', severity_raw: r.severity,
        severity_label: r.severity_label, clock: r.clock, r_clock: r.r_clock,
        duration_seconds: r.duration_seconds, acknowledged: r.acknowledged,
        hosts: r.hosts, eventid: String(r.eventid), recovery_eventid: String(r.recovery_eventid),
        problem_eventid: String(r.eventid), host_group_ids: [],
      }))
      if (src !== 'all') items = items.filter((i) => i.source === src)
      if (lv !== 'all') items = items.filter((i) => i.severity === lv)
      if (kw) items = items.filter((i) => (i.title + ' ' + (i.hosts || []).map((h: any) => h.name).join(' ')).toLowerCase().includes(kw))
      items.sort((a, b) => b.r_clock - a.r_clock)
      const page = Number(sp.get('page') || 1)
      const size = Number(sp.get('page_size') || 50)
      const total = items.length
      items = items.slice((page - 1) * size, page * size)
      return json({
        items, total, page, page_size: size, days: Number(sp.get('days') || 7),
        source_counts: { patrol: 0, zabbix: total },
        stats: { patrol_count: 0, zabbix_count: total, total, mttr_seconds: total === 2 ? 5400 : null },
        sync: { cursor_clock: 0, backfill_done: true, status: 'idle', last_error: '', last_synced_at: '2026-12-17 12:00:00', total_events: total },
      })
    }
    if (path === '/api/v1/faults/sync-status')
      return json({ cursor_clock: 0, backfill_done: true, status: 'idle', last_error: '', last_synced_at: '2026-12-17 12:00:00', total_events: resolved.length })
    if (path === '/api/v1/reports/zabbix-problem-groups') return json({ items: [] })
    if (path === '/api/v1/reports/zabbix-problems/ai-analyze' && method === 'POST') {
      seen.ai = route.request().postDataJSON()
      return json({ suggestion: 'AI 建议：优先排查 erp-app-01 高负载进程并观察 10 分钟。', detail: null })
    }
    if (path === '/api/v1/faults/patrol-cases/batch' && method === 'POST') {
      const body = route.request().postDataJSON()
      seen.batch = body
      return json({ saved: (body.items || []).length, ids: (body.items || []).map((_: any, i: number) => i + 1) })
    }
    if (path === '/api/v1/faults/patrol-cases' && method === 'POST') {
      const body = route.request().postDataJSON()
      seen.dispose = body
      return json({
        id: 1, source_key: body.source_key, title: body.title, host_name: body.host_name,
        check_name: body.check_name, severity: body.severity, status: body.completed ? 'pending_recovery' : 'disposing',
        owner: 'admin', root_cause: body.root_cause || '', action: body.action || '',
        verify_note: body.verify_note || '', disposed_at: '2026-12-24 10:00:00', logs: [],
      })
    }
    if (path === '/api/v1/settings/noise-rules') return json({ rules: ['虚拟机未运行', 'VMware Tools 未运行'] })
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

test('FA1 故障分析：菜单入口 + 巡检/Zabbix 问题统一归集与折叠噪音', async ({ page }) => {
  await mockApi(page, {})
  await login(page)
  await page.goto('/dashboard')
  await page.getByRole('link', { name: '故障分析' }).click()
  await expect(page).toHaveURL(/\/faults/)
  await expect(page.getByRole('heading', { name: '故障分析' })).toBeVisible()

  // 巡检问题 2 条 + Zabbix 非噪音 2 组（1 条噪音默认折叠）
  await expect(page.locator('.stat-strip')).toContainText('巡检报告问题')
  const rows = page.locator('.panel-card .el-table__body .el-table__row')
  await expect(rows).toHaveCount(4)
  // 默认按最近发生时间倒序展示
  await expect(rows.nth(0)).toContainText('db-master — 磁盘使用率：94.2%')
  await expect(rows.nth(1)).toContainText('erp-app-01 — CPU 使用率：91.0%')
  await expect(rows.nth(2)).toContainText('CPU 使用率过高')
  await expect(rows.nth(3)).toContainText('磁盘空间不足')
  const patrolRow = rows.filter({ hasText: 'db-master — 磁盘使用率：94.2%' })
  await expect(patrolRow.getByText('巡检报告')).toBeVisible()
  await expect(patrolRow.getByText('严重')).toBeVisible()
  await expect(rows.filter({ hasText: 'CPU 使用率过高' })).toContainText('高频')
  await expect(rows.filter({ hasText: '虚拟机未运行' })).toHaveCount(0)

  // 来源分段筛选
  await page.getByRole('button', { name: /巡检报告/ }).click()
  await expect(rows).toHaveCount(2)
  await page.locator('.seg-btn').filter({ hasText: /^全部/ }).click()
  // 关键词搜索
  await page.getByPlaceholder('搜索问题、主机或指标').fill('erp-app-01')
  await expect(rows).toHaveCount(2)
  await page.getByPlaceholder('搜索问题、主机或指标').fill('')

  // 整行点击展开巡检问题：处理建议 + AI 徽标 + 查看报告跳转入口
  await patrolRow.locator('.issue-title').click()
  const detail = page.locator('.el-table__expanded-cell').filter({ hasText: 'db-master · 磁盘使用率' })
  await expect(detail).toContainText('清理日志和临时文件')
  await expect(detail).toContainText('核心交易系统巡检')
  await expect(detail.getByRole('button', { name: /查看巡检报告/ })).toBeVisible()
})

test('FA2 故障分析：展开 Zabbix 告警并执行 AI 分析', async ({ page }) => {
  const seen: { ai?: any } = {}
  await mockApi(page, seen)
  await login(page)
  await page.goto('/faults')

  const zbxRow = page.locator('.panel-card .el-table__body .el-table__row').filter({ hasText: 'CPU 使用率过高' })
  await expect(zbxRow).toContainText('erp-app-01')
  await zbxRow.getByRole('button', { name: 'AI 分析' }).click()
  await expect(page.locator('.el-table__expanded-cell').filter({ hasText: 'AI 建议：优先排查 erp-app-01' })).toBeVisible()
  await expect.poll(() => seen.ai?.name).toBe('CPU 使用率过高')
  expect(seen.ai?.hosts?.length).toBe(2)
  expect(seen.ai?.count).toBe(3)
})

test('FA3 故障分析：已处理故障独立 tab 展示恢复列表并支持筛选', async ({ page }) => {
  await mockApi(page, {})
  await login(page)
  await page.goto('/faults')

  await expect(page.getByRole('tab', { name: /现有问题/ })).toBeVisible()
  await page.getByRole('tab', { name: /已处理故障/ }).click()
  await expect(page.getByPlaceholder('搜索已处理故障或主机')).toBeVisible()

  const statStrip = page.locator('.stat-strip')
  await expect(statStrip).toContainText('已处理故障')
  await expect(statStrip.locator('.stat-strip-item').filter({ hasText: '已处理故障' })).toContainText('2')
  await expect(statStrip.locator('.stat-strip-item').filter({ hasText: '平均 MTTR' })).toContainText('1.5 小时')

  const rows = page.locator('.panel-card .el-table__body .el-table__row')
  await expect(rows).toHaveCount(2)
  await expect(page.locator('.panel-card .el-table__header-wrapper')).not.toContainText('确认状态')
  await expect(rows.nth(0)).toContainText('CPU 使用率过高')
  await rows.nth(0).locator('.issue-title').click()
  const resolvedDetail = page.locator('.el-table__expanded-cell').filter({ hasText: '恢复事件 ID' })
  await expect(resolvedDetail).toContainText('4002')
  await expect(resolvedDetail).toContainText('erp-app-01')
  const diskRow = rows.filter({ hasText: '磁盘空间不足' })
  await expect(diskRow).toContainText('db-master')
  await expect(diskRow).toContainText('1.0 小时')
  const cpuRow = rows.filter({ hasText: 'CPU 使用率过高' })
  await expect(cpuRow).toContainText('严重')
  await expect(cpuRow).toContainText('erp-app-01')

  await page.getByPlaceholder('搜索已处理故障或主机').fill('db-master')
  await expect(rows).toHaveCount(1)
  await expect(rows.first()).toContainText('磁盘空间不足')
  await page.getByPlaceholder('搜索已处理故障或主机').fill('')

  await page.getByRole('tab', { name: /现有问题/ }).click()
  await expect(rows).toHaveCount(4)
})

test('FA5 故障分析：筛选无结果空态、显示噪音与清空筛选', async ({ page }) => {
  await mockApi(page, {})
  await login(page)
  await page.goto('/faults')
  const rows = page.locator('.panel-card .el-table__body .el-table__row')
  const search = page.getByPlaceholder('搜索问题、主机或指标')
  await expect(rows).toHaveCount(4)

  await search.fill('不存在的关键词')
  await expect(page.locator('.fault-empty')).toContainText('没有符合当前筛选条件的问题')
  await page.locator('.fault-empty').getByRole('button', { name: '清空筛选' }).click()
  await expect(search).toHaveValue('')
  await expect(rows).toHaveCount(4)

  await search.fill('虚拟机未运行')
  await expect(page.locator('.fault-empty')).toContainText('1 组噪音已折叠')
  await page.locator('.fault-empty').getByRole('button', { name: '显示噪音' }).click()
  await expect(rows).toHaveCount(1)
  await expect(rows.first()).toContainText('虚拟机未运行')
  await search.fill('')
  await page.locator('.el-checkbox').filter({ hasText: '显示噪音' }).click()
  await expect(rows).toHaveCount(4)
})

test('FA4 故障分析：已处理故障空态提示', async ({ page }) => {
  await mockApi(page, {}, [])
  await login(page)
  await page.goto('/faults')

  await page.getByRole('tab', { name: /已处理故障/ }).click()
  await expect(page.locator('.panel-card .el-table__empty-text')).toContainText('近 7 天无已处理故障')
  await expect(page.locator('.panel-card .el-table__body .el-table__row')).toHaveCount(0)
  const statStrip = page.locator('.stat-strip')
  await expect(statStrip.locator('.stat-strip-item').filter({ hasText: '已处理故障' })).toContainText('0')
  await expect(statStrip.locator('.stat-strip-item').filter({ hasText: '平均 MTTR' })).toContainText('—')
})

test('FA6 故障分析：巡检问题登记处置并提交', async ({ page }) => {
  const seen: { dispose?: any } = {}
  await mockApi(page, seen)
  await login(page)
  await page.goto('/faults')

  const row = page.locator('.panel-card .el-table__body .el-table__row').filter({ hasText: 'db-master — 磁盘使用率：94.2%' })
  await row.getByRole('button', { name: '登记处置' }).click()
  const dialog = page.locator('.el-dialog').filter({ hasText: '登记故障处置' })
  await expect(dialog).toBeVisible()
  await dialog.getByPlaceholder('例如：磁盘日志未清理 / 业务流量突增').fill('日志未清理')
  await dialog.getByPlaceholder('记录已执行或计划执行的处置动作').fill('清理日志并扩容')
  await dialog.getByRole('button', { name: '保存' }).click()
  await expect.poll(() => seen.dispose?.action).toBe('清理日志并扩容')
  expect(seen.dispose?.root_cause).toBe('日志未清理')
  expect(seen.dispose?.source_key).toContain('db-master:磁盘使用率')
})

test('FA7 故障分析：批量选择巡检问题并统一处置', async ({ page }) => {
  const seen: { batch?: any } = {}
  await mockApi(page, seen)
  await login(page)
  await page.goto('/faults')

  await page.getByRole('button', { name: /选择巡检问题（2）/ }).click()
  await expect(page.locator('.selection-bar')).toContainText('巡检问题 2 条可批量处置')
  await page.getByRole('button', { name: /批量处置（2）/ }).click()
  const dialog = page.locator('.el-dialog').filter({ hasText: '批量处置巡检故障' })
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('本次共处置 2 条')
  await dialog.getByPlaceholder('例如：批量机器日志未清理').fill('巡检策略原因')
  await dialog.getByPlaceholder('记录适用于这批问题的处置动作').fill('批量清理并扩容')
  await dialog.getByRole('button', { name: '批量保存' }).click()
  await expect.poll(() => seen.batch?.action).toBe('批量清理并扩容')
  expect(seen.batch?.items?.length).toBe(2)
  expect(seen.batch?.root_cause).toBe('巡检策略原因')
})
