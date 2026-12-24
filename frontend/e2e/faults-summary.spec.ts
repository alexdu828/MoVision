import { test, expect, type Page } from '@playwright/test'

/** 故障分析：问题清单选择、排序与整体汇总（脱机 mock 全部 API） */

const PATROL_ISSUES = [
  {
    id: 901, severity: 'critical', severity_label: '严重',
    description: 'db-master — 磁盘使用率：94.2%', host_name: 'db-master', check_name: '磁盘使用率',
    current_value: '94.2%', task_name: '核心交易系统巡检', task_id: 100, alert_count: 5,
    suggestion: '清理日志和临时文件', source: 'patrol', triggered_at: '2026-12-16 08:30',
    is_resolved: false, duration_hours: 3.5, ai_suggestion: '', suggestion_source: 'template',
  },
  {
    id: 902, severity: 'error', severity_label: '错误',
    description: 'erp-app-01 — CPU 使用率：91.0%', host_name: 'erp-app-01', check_name: 'CPU 使用率',
    current_value: '91.0%', task_name: '核心交易系统巡检', task_id: 101, alert_count: 3,
    suggestion: '检查进程负载', source: 'patrol', triggered_at: '2026-12-16 08:00',
    is_resolved: false, duration_hours: 1.2, ai_suggestion: '', suggestion_source: 'template',
  },
]

const ZABBIX_PROBLEMS = [
  { eventid: 1001, name: 'CPU 使用率过高', severity: 4, severity_label: '严重', clock: 1765900000, acknowledged: false, hosts: [{ hostid: 'a', name: 'erp-app-01' }, { hostid: 'b', name: 'erp-app-02' }] },
  { eventid: 1003, name: 'CPU 使用率过高', severity: 4, severity_label: '严重', clock: 1765901000, acknowledged: false, hosts: [{ hostid: 'a', name: 'erp-app-01' }] },
  { eventid: 1004, name: 'CPU 使用率过高', severity: 4, severity_label: '严重', clock: 1765902000, acknowledged: false, hosts: [{ hostid: 'b', name: 'erp-app-02' }] },
  { eventid: 1002, name: '磁盘空间不足', severity: 3, severity_label: '一般严重', clock: 1765899000, acknowledged: true, hosts: [{ hostid: 'c', name: 'db-master' }] },
  { eventid: 2001, name: '虚拟机未运行 on esxi-01', severity: 2, severity_label: '警告', clock: 1765898000, acknowledged: false, hosts: [{ hostid: 'd', name: 'esxi-01' }] },
]

interface SeenSummary {
  bodies: any[]
  followupBodies: string[]
}

function countBy(items: any[], key: string): Record<string, number> {
  const out: Record<string, number> = {}
  for (const item of items) out[item[key]] = (out[item[key]] || 0) + 1
  return out
}

async function mockApi(page: Page) {
  const seen: SeenSummary = { bodies: [], followupBodies: [] }
  await page.route('**/api/v1/**', (route) => {
    const url = route.request().url()
    const path = new URL(url).pathname
    const method = route.request().method()
    const json = (obj: any, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(obj) })

    if (method === 'POST' && path === '/api/v1/auth/login')
      return json({ access_token: 't', username: 'admin', role: 'admin' })
    if (path === '/api/v1/reports/recent-issues') return json(PATROL_ISSUES)
    if (path === '/api/v1/reports/zabbix-problems') return json({ items: ZABBIX_PROBLEMS, total: ZABBIX_PROBLEMS.length })
    if (path === '/api/v1/reports/zabbix-problem-groups') return json({ items: [] })
    if (path === '/api/v1/faults/resolved')
      return json({ items: [], total: 0, page: 1, page_size: 50, days: 7, source_counts: { patrol: 0, zabbix: 0 }, stats: { patrol_count: 0, zabbix_count: 0, total: 0, mttr_seconds: null }, sync: { cursor_clock: 0, backfill_done: true, status: 'idle', last_error: '', last_synced_at: '', total_events: 0 } })
    if (path === '/api/v1/faults/sync-status')
      return json({ cursor_clock: 0, backfill_done: true, status: 'idle', last_error: '', last_synced_at: '', total_events: 0 })
    if (path === '/api/v1/reports/problems/ai-summary/followup' && method === 'POST') {
      seen.followupBodies.push(route.request().postDataBuffer()?.toString('utf8') || '')
      const turn = seen.followupBodies.length
      return json(turn === 1
        ? {
            conversation_id: 'conv-followup-1',
            answer: '## 判断\n\n- 倾向 **固件降频**，需结合日志确认。',
            html: '<h3>判断</h3><ul class="ai-list"><li>倾向 <strong>固件降频</strong>，需结合日志确认。</li></ul>'
              + '<div class="md-table-wrap"><table class="ai-table"><thead><tr><th>主机</th><th class="md-align-right">使用率</th></tr></thead>'
              + '<tbody><tr><td>db-master</td><td class="md-align-right">94.2%</td></tr></tbody></table></div>',
            tool_calls: [{
              id: 'call_1', server: 'zabbix', tool: 'get_host_cpu',
              arguments: { host: 'db-master' }, result: '{"cpu":91.2}', error: '', duration_ms: 35,
            }],
            mcp_available: true,
          }
        : {
            conversation_id: 'conv-followup-1',
            answer: '## 处置\n\n1. 先核对事件日志时间线\n2. 再观察 CPU 频率',
            html: '<h3>处置</h3><ol class="ai-list"><li>先核对事件日志时间线</li><li>再观察 CPU 频率</li></ol>',
            tool_calls: [],
            mcp_available: true,
          })
    }
    if (path === '/api/v1/reports/problems/ai-summary' && method === 'POST') {
      const body = route.request().postDataJSON()
      seen.bodies.push(body)
      const items = body.problems || []
      return json({
        suggestion: '整体结论：核心资源瓶颈集中在数据库与 CPU，优先处理严重项。',
        detail: {
          summary: '整体结论：核心资源瓶颈集中在数据库与 CPU，优先处理严重项。',
          risk_level: 'high',
          key_findings: ['多条问题共同指向资源容量与负载压力'],
          recommendations: ['优先清理数据库磁盘并扩容', '排查高负载进程并观察'],
          report_markdown: '## 一、故障概览\n\n整体结论：核心资源瓶颈集中在数据库与 CPU，优先处理严重项。\n\n## 二、故障链分析\n\n1. **资源容量与负载压力**：多条问题共同指向资源容量与负载压力。\n\n## 四、处置建议\n\n1. 优先清理数据库磁盘并扩容\n2. 排查高负载进程并观察',
        },
        html: '<h3>一、故障概览</h3><p>整体结论：核心资源瓶颈集中在数据库与 CPU，优先处理严重项。</p><h3>二、故障链分析</h3><ol class="ai-list"><li><strong>资源容量与负载压力</strong>：多条问题共同指向资源容量与负载压力。</li></ol><h3>四、处置建议</h3><ol class="ai-list"><li>优先清理数据库磁盘并扩容</li><li>排查高负载进程并观察</li></ol>',
        stats: {
          total: items.length,
          by_level: { crit: countBy(items, 'level').crit || 0, high: countBy(items, 'level').high || 0, warn: countBy(items, 'level').warn || 0, info: countBy(items, 'level').info || 0 },
          by_source: { patrol: countBy(items, 'source').patrol || 0, zabbix: countBy(items, 'source').zabbix || 0 },
        },
      })
    }
    if (path === '/api/v1/settings/noise-rules') return json({ rules: ['虚拟机未运行', 'VMware Tools 未运行'] })
    if (path.startsWith('/api/v1/settings')) return json({})
    return json({})
  })
  return seen
}

async function login(page: Page) {
  await page.goto('/login')
  await page.locator('#account').fill('admin')
  await page.locator('#password').fill('admin')
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForURL('**/dashboard')
}

test('FS1 勾选问题后整体汇总仅分析勾选项并展示归并结论', async ({ page }) => {
  const seen = await mockApi(page)
  await login(page)
  await page.goto('/faults')
  const rows = page.locator('.panel-card .el-table__body .el-table__row')
  await expect(rows).toHaveCount(4)

  const patrolRow = rows.filter({ hasText: 'db-master — 磁盘使用率：94.2%' })
  const zabbixRow = rows.filter({ hasText: '磁盘空间不足' })
  await patrolRow.locator('.el-checkbox').click()
  await zabbixRow.locator('.el-checkbox').click()
  await expect(page.locator('.panel-card-title')).toContainText('已选 2 条')
  await expect(page.locator('.selection-bar')).toContainText('后续汇总仅分析已选问题')

  await page.getByRole('button', { name: /汇总分析（2）/ }).click()
  const drawer = page.locator('.el-drawer')
  await expect(drawer.locator('.summary-title')).toHaveText('深度根因分析')
  await expect(drawer.locator('.summary-card')).toContainText('整体结论：核心资源瓶颈')
  await expect(drawer.locator('.summary-card')).toContainText('多条问题共同指向资源容量')
  await expect(drawer.locator('.summary-meta')).toContainText('共 2 条')
  await expect(drawer.locator('.summary-risk')).toContainText('风险 高')
  await expect(drawer.locator('.summary-markdown h3')).toHaveCount(3)
  await expect(drawer.locator('.summary-markdown li').first()).toHaveCSS('display', 'list-item')
  await expect(drawer.locator('.followup-mcp-chip')).toContainText('MCP 工具预留')
  expect(seen.bodies).toHaveLength(1)
  expect(seen.bodies[0].problems).toHaveLength(2)
  expect(seen.bodies[0].problems.map((p: any) => p.title).sort()).toEqual([
    'db-master — 磁盘使用率：94.2%', '磁盘空间不足',
  ].sort())
  // 不再是逐组清单：抽屉里不列未选中的告警主机
  await expect(drawer).not.toContainText('erp-app-02')
})

test('FS2 未勾选时按当前筛选结果整体汇总，并可按数值/次数排序', async ({ page }) => {
  const seen = await mockApi(page)
  await login(page)
  await page.goto('/faults')
  const rows = page.locator('.panel-card .el-table__body .el-table__row')
  await expect(rows).toHaveCount(4)

  // 来源筛选：仅巡检报告 2 条
  await page.getByRole('button', { name: /巡检报告/ }).click()
  await expect(rows).toHaveCount(2)
  await page.getByRole('button', { name: /汇总分析（2）/ }).click()
  const drawer = page.locator('.el-drawer')
  await expect(drawer.locator('.summary-meta')).toContainText('当前筛选结果 2 条')
  await expect(drawer.locator('.summary-meta')).toContainText('巡检 2 · Zabbix 0')
  expect(seen.bodies[0].problems).toHaveLength(2)
  expect(seen.bodies[0].problems.every((p: any) => p.source === 'patrol')).toBe(true)
  await page.keyboard.press('Escape')

  // 清掉来源筛选，按「当前值 / 次数」升序：磁盘空间不足(1 次) 应排第一
  await page.locator('.seg-btn').filter({ hasText: /^全部/ }).click()
  await expect(rows).toHaveCount(4)
  const valueHeader = page.locator('.panel-card .el-table__header th').filter({ hasText: '当前值 / 次数' })
  await valueHeader.click({ position: { x: 20, y: 20 } })
  await expect(rows.first()).toContainText('磁盘空间不足')
  await valueHeader.click({ position: { x: 20, y: 20 } })
  await expect(rows.first()).toContainText('db-master — 磁盘使用率：94.2%')

  // 级别升序：严重项排前；主机/对象升序：db-master 排前
  const levelHeader = page.locator('.panel-card .el-table__header th').filter({ hasText: '级别' })
  await levelHeader.click({ position: { x: 20, y: 20 } })
  await expect(rows.nth(0).locator('.sev-crit')).toBeVisible()
  await expect(rows.nth(1).locator('.sev-crit')).toBeVisible()
  const hostsHeader = page.locator('.panel-card .el-table__header th').filter({ hasText: '主机 / 对象' })
  await hostsHeader.click({ position: { x: 20, y: 20 } })
  await expect(rows.nth(0)).toContainText('db-master')
})

test('FS3 深度根因分析可带附件多轮追问并回传上下文', async ({ page }) => {
  const seen = await mockApi(page)
  await login(page)
  await page.goto('/faults')
  await page.getByRole('button', { name: /汇总分析（4）/ }).click()
  const drawer = page.locator('.el-drawer')
  await expect(drawer.locator('.summary-card')).toContainText('整体结论：核心资源瓶颈')
  await expect(drawer.locator('.summary-followup')).toBeVisible()
  await expect(drawer.locator('.followup-empty')).toContainText('支持 PNG/JPG/WEBP/GIF 图片')

  await drawer.locator('.followup-file-input').setInputFiles({
    name: 'event.log', mimeType: 'text/plain', buffer: Buffer.from('CPU throttled at 10:00'),
  })
  await expect(drawer.locator('.followup-draft')).toContainText('event.log')
  await drawer.locator('.summary-followup textarea').fill('请结合日志判断根因')
  await drawer.getByRole('button', { name: /^发送$/ }).click()

  await expect(drawer.locator('.followup-msg.is-user')).toContainText('请结合日志判断根因')
  await expect(drawer.locator('.followup-msg.is-user')).toContainText('event.log')
  await expect(drawer.locator('.followup-msg.is-assistant .summary-markdown h3')).toContainText('判断')
  await expect(drawer.locator('.followup-msg.is-assistant')).toContainText('固件降频')
  await expect(drawer.locator('.followup-msg.is-assistant .summary-markdown table.ai-table')).toContainText('94.2%')
  await expect(drawer.locator('.followup-msg.is-assistant .summary-markdown td.md-align-right')).toHaveText('94.2%')
  await expect(drawer.locator('.followup-mcp-chip')).toContainText('MCP 已接入')
  const tool = drawer.locator('.followup-tool')
  await expect(tool).toHaveCount(1)
  await expect(tool.locator('.followup-tool-summary')).toContainText('zabbix · get_host_cpu')
  await tool.locator('.followup-tool-summary').click()
  await expect(tool.locator('.followup-tool-pre').last()).toContainText('91.2')
  await expect(drawer.locator('.followup-draft')).toHaveCount(0)
  await expect(drawer.locator('.summary-followup textarea')).toHaveValue('')

  expect(seen.followupBodies).toHaveLength(1)
  const first = seen.followupBodies[0]
  expect(first).toContain('name="question"')
  expect(first).toContain('请结合日志判断根因')
  expect(first).toContain('name="context"')
  expect(first).toContain('"report_markdown"')
  expect(first).toContain('核心资源瓶颈')
  expect(first).toContain('name="files"')
  expect(first).toContain('filename="event.log"')
  expect(first).toContain('CPU throttled at 10:00')
  expect(first).not.toContain('name="conversation_id"')

  // 第二轮追问：带上会话 id 与前文（含首轮附件名）
  await drawer.locator('.summary-followup textarea').fill('下一步如何处置？')
  await drawer.locator('.summary-followup textarea').press('Control+Enter')
  await expect(drawer.locator('.followup-msg.is-assistant')).toHaveCount(2)
  await expect(drawer.locator('.followup-msg.is-assistant').last()).toContainText('先核对事件日志时间线')
  expect(seen.followupBodies).toHaveLength(2)
  const second = seen.followupBodies[1]
  expect(second).toContain('name="conversation_id"')
  expect(second).toContain('conv-followup-1')
  expect(second).toContain('请结合日志判断根因')
  expect(second).toContain('[本轮附件：event.log]')
  expect(second).toContain('倾向 **固件降频**')
})

test('FS4 窄屏追问与长附件名不产生横向溢出', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await mockApi(page)
  await login(page)
  await page.goto('/faults')
  await page.getByRole('button', { name: /汇总分析（4）/ }).click()
  const drawer = page.locator('.el-drawer')
  await expect(drawer.locator('.summary-followup')).toBeVisible()

  const longName = 'prod-db-master-cpu-throttling-event-2026-12-18-very-long-log-file-name.log'
  await drawer.locator('.followup-file-input').setInputFiles({
    name: longName, mimeType: 'text/plain', buffer: Buffer.from('CPU throttled at 10:00'),
  })
  await expect(drawer.locator('.followup-draft')).toContainText(longName.slice(0, 20))
  await drawer.locator('.summary-followup textarea').fill('窄屏布局检查')

  const geometry = await drawer.evaluate((root) => {
    const rootRect = root.getBoundingClientRect()
    const draft = root.querySelector('.followup-draft') as HTMLElement
    const draftName = root.querySelector('.followup-draft-name') as HTMLElement
    const actions = root.querySelector('.followup-actions') as HTMLElement
    const buttons = Array.from(actions.querySelectorAll('button')).map((el) => {
      const r = el.getBoundingClientRect()
      return { left: r.left, right: r.right, width: r.width }
    })
    const draftRect = draft.getBoundingClientRect()
    const nameRect = draftName.getBoundingClientRect()
    return {
      rootLeft: rootRect.left,
      rootRight: rootRect.right,
      drawerOverflow: root.scrollWidth - root.clientWidth,
      draftRight: draftRect.right,
      draftWidth: draftRect.width,
      nameEllipsis: draftName.scrollWidth > draftName.clientWidth,
      nameRight: nameRect.right,
      buttons,
    }
  })
  expect(geometry.drawerOverflow).toBeLessThanOrEqual(1)
  expect(geometry.draftRight).toBeLessThanOrEqual(geometry.rootRight + 1)
  expect(geometry.nameRight).toBeLessThanOrEqual(geometry.rootRight + 1)
  expect(geometry.nameEllipsis).toBe(true)
  expect(geometry.buttons).toHaveLength(2)
  for (const button of geometry.buttons) {
    expect(button.left).toBeGreaterThanOrEqual(geometry.rootLeft - 1)
    expect(button.right).toBeLessThanOrEqual(geometry.rootRight + 1)
  }

  await drawer.getByRole('button', { name: /^发送$/ }).click()
  await expect(drawer.locator('.followup-msg.is-assistant .summary-markdown table.ai-table')).toBeVisible()
  const after = await drawer.evaluate((root) => {
    const rootRect = root.getBoundingClientRect()
    const bubble = root.querySelector('.followup-msg.is-assistant .followup-bubble') as HTMLElement
    const tableWrap = root.querySelector('.md-table-wrap') as HTMLElement
    const actions = root.querySelector('.followup-actions') as HTMLElement
    const buttons = Array.from(actions.querySelectorAll('button')).map((el) => el.getBoundingClientRect())
    return {
      rootLeft: rootRect.left,
      rootRight: rootRect.right,
      drawerOverflow: root.scrollWidth - root.clientWidth,
      bubbleRight: bubble.getBoundingClientRect().right,
      tableRight: tableWrap.getBoundingClientRect().right,
      buttons: buttons.map((r) => ({ left: r.left, right: r.right })),
    }
  })
  expect(after.drawerOverflow).toBeLessThanOrEqual(1)
  expect(after.bubbleRight).toBeLessThanOrEqual(after.rootRight + 1)
  expect(after.tableRight).toBeLessThanOrEqual(after.rootRight + 1)
  for (const button of after.buttons) {
    expect(button.left).toBeGreaterThanOrEqual(after.rootLeft - 1)
    expect(button.right).toBeLessThanOrEqual(after.rootRight + 1)
  }
})
