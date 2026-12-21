import { test, expect, type Page } from '@playwright/test'

/**
 * Zabbix 当前问题 · AI 功能 E2E
 *
 * 设计原则：
 * - 通过 page.route 拦截并桩化全部 /api/v1/**，包括登录、问题列表、噪音规则、AI 分析端点，
 *   用例完全脱机、确定性，不消耗真实 Zabbix / AI 模型额度。
 * - ai-analyze 端点记录被分析的问题名（聚合组级分析，key=问题名），用于断言「批量/自动只分析真实告警、噪音被跳过」。
 */

const DEFAULT_NOISE = ['虚拟机未运行', 'VMware Tools 未运行']

// 桩数据：2 条真实告警 + 1 条噪音（名称含「虚拟机未运行」）
const PROBLEMS = [
  { eventid: 1001, name: 'CPU 使用率过高', severity: 4, severity_label: '严重', clock: 1700000000, acknowledged: false, hosts: [{ hostid: 'a', name: 'host-a' }] },
  { eventid: 1002, name: '磁盘空间不足', severity: 3, severity_label: '一般严重', clock: 1700000100, acknowledged: false, hosts: [{ hostid: 'b', name: 'host-b' }] },
  { eventid: 2001, name: '虚拟机未运行 on esxi-01', severity: 2, severity_label: '警告', clock: 1700000200, acknowledged: false, hosts: [{ hostid: 'c', name: 'esxi-01' }] },
]

type Analyzed = string[]

function mockBackend(page: Page, analyzed: Analyzed) {
  return page.route('**/api/v1/**', async (route) => {
    const url = route.request().url()
    if (url.includes('/auth/login') || url.includes('/auth/verify')) {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ access_token: 'test-token', username: 'admin', role: 'admin' }) })
    }
    if (url.includes('/reports/zabbix-problem-groups')) {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [] }) })
    }
    if (url.includes('/settings/noise-rules')) {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ rules: DEFAULT_NOISE }) })
    }
    if (url.includes('/reports/zabbix-problems/ai-analyze')) {
      const body = route.request().postDataJSON() as { name?: string; severity_label?: string }
      analyzed.push(String(body.name ?? ''))
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ suggestion: `**测试建议**：处理 ${body.name ?? ''}`, detail: null }) })
    }
    if (url.includes('/reports/zabbix-problems')) {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: PROBLEMS, total: PROBLEMS.length }) })
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({}) })
  })
}

async function login(page: Page) {
  await page.goto('/login')
  await page.locator('#account').fill('admin')
  await page.locator('#password').fill('admin')
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForURL('**/dashboard')
}

function faultPanel(page: Page) {
  return page.locator('.faults-page .panel-card')
}

async function gotoReports(page: Page) {
  // v2.2：Zabbix 当前问题面板已迁至「故障分析」页
  await page.goto('/faults')
  await expect(faultPanel(page).locator('.el-table__row').first()).toBeVisible()
}

test.beforeEach(async ({ page }) => {
  const analyzed: Analyzed = []
  ;(page as any).__analyzed = analyzed
  mockBackend(page, analyzed)
  await login(page)
})

function analyzedOf(page: Page): Analyzed {
  return (page as any).__analyzed as Analyzed
}

// 点击某行「AI 分析」引用按钮：toggleAi 会在首次展开时自动触发 runAi（按需分析），
// 无需再点弹层内按钮（弹层内按钮是「重新分析」用）。调用方随后断言分析结果（问题名或错误提示）。
async function openAndAnalyzeRow(page: Page, row: ReturnType<Page['locator']>) {
  await row.getByRole('button', { name: 'AI 分析' }).first().click()
}

// ── F1：噪音默认折叠，全显后出现噪音行 ───────────────────────────
test('F1 噪音默认折叠，全显后出现噪音行', async ({ page }) => {
  await gotoReports(page)
  const panel = faultPanel(page)
  // 折叠提示可见（唯一 .zbx-noise-fold）
  await expect(panel.locator('.zbx-noise-fold')).toBeVisible()
  // 噪音行不在主表（默认 showNoise=false）
  await expect(panel.locator('.el-table__row', { hasText: '虚拟机未运行' })).toHaveCount(0)
  // 勾选「显示噪音」后噪音行进入主表
  await panel.locator('.noise-toggle').click()
  await expect(panel.locator('.el-table__row', { hasText: '虚拟机未运行' })).toHaveCount(1)
})

// ── F2：批量只分析真实告警，噪音被跳过 ──────────────────────────
test('F2 批量「批量分析 Zabbix」只分析真实告警并跳过噪音', async ({ page }) => {
  await gotoReports(page)
  await faultPanel(page).getByTitle(/未被识别为噪音/).click()
  // 成功 toast 提示跳过噪音（聚合组级口径：「组」）
  await expect(page.getByText(/已完成 2 组真实告警的 AI 分析（已跳过 1 组噪音）/)).toBeVisible()
  // 仅真实告警被分析
  const got = [...analyzedOf(page)].sort()
  expect(got).toEqual(['CPU 使用率过高', '磁盘空间不足'].sort())
})

// ── F3：汇总分析范围仅包含当前筛选的真实告警 ────────────────────
test('F3 汇总分析打开抽屉且请求仅含真实告警', async ({ page }) => {
  const summaryBodies: { problems: { title?: string }[] }[] = []
  await page.route('**/api/v1/reports/problems/ai-summary', async (route) => {
    summaryBodies.push(route.request().postDataJSON())
    return route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ suggestion: '测试汇总结论', detail: null }),
    })
  })
  await gotoReports(page)
  await faultPanel(page).getByRole('button', { name: /汇总分析（2）/ }).click()
  const drawer = page.locator('.el-drawer')
  await expect(drawer).toBeVisible()
  await expect(drawer.getByText('当前筛选结果 2 条（巡检报告 0 · Zabbix 2）', { exact: true })).toBeVisible()
  await expect(drawer.getByText('测试汇总结论')).toBeVisible()
  expect(summaryBodies).toHaveLength(1)
  expect((summaryBodies[0].problems.map((p) => p.title) || []).sort())
    .toEqual(['CPU 使用率过高', '磁盘空间不足'].sort())
})

// ── F4：逐条按需·含噪音（切全显后噪音行可点 AI 分析）────────────
test('F4 逐条「AI 分析」对噪音告警也按需可用', async ({ page }) => {
  await gotoReports(page)
  const panel = faultPanel(page)
  // 勾选「显示噪音」，让噪音行进入主表
  await panel.locator('.noise-toggle').click()
  const noiseRow = panel.locator('.el-table__row', { hasText: '虚拟机未运行' })
  await expect(noiseRow).toHaveCount(1)
  // 点击该行 AI 分析按钮（首次点击即自动按需分析该噪音告警并展开行）
  await openAndAnalyzeRow(page, noiseRow)
  // 噪音问题名被分析
  await expect.poll(() => analyzedOf(page)).toContain('虚拟机未运行 on esxi-01')
})

// ── F6：自动分析排除噪音 ───────────────────────────────────────
test('F6 自动分析（autoTrigger）只分析真实告警，排除噪音', async ({ page }) => {
  await gotoReports(page)
  // 打开设置弹层，开启「自动分析」开关
  await page.getByRole('button', { name: /设置/ }).click()
  await page.locator('label.ai-config-item', { hasText: '自动分析' }).locator('.el-switch').click()
  await page.keyboard.press('Escape')
  // 触发问题刷新 → loadAll/loadZabbix → maybeAutoTrigger（仅真实告警）
  await page.locator('.faults-page').getByRole('button', { name: '刷新' }).click()
  await expect.poll(() => [...analyzedOf(page)].sort()).toEqual(['CPU 使用率过高', '磁盘空间不足'].sort())
})

// ── F10：异常·模型未配置时显示友好提示 ─────────────────────────
test('F10 AI 端点 500 时显示友好错误提示', async ({ page }) => {
  // 覆盖 ai-analyze 为 500 且无字符串 detail（最新注册的 route 优先生效），
  // 以验证 UI 的友好中文兜底提示「AI 分析失败，请检查系统设置中的 AI 模型配置」
  await page.route('**/api/v1/reports/zabbix-problems/ai-analyze', (route) =>
    route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({}) }),
  )
  await gotoReports(page)
  const realRow = faultPanel(page).locator('.el-table__row', { hasText: 'CPU 使用率过高' })
  // 单次点击 AI 分析即触发分析，500 返回后展开行内显示友好错误
  await openAndAnalyzeRow(page, realRow)
  await expect(page.locator('.fault-table-wrap .ai-panel').getByText(/AI 分析失败，请检查系统设置中的 AI 模型配置/)).toBeVisible()
})
