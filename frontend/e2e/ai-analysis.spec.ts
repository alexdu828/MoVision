import { test, expect, type Page } from '@playwright/test'
import fs from 'node:fs'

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

async function gotoReports(page: Page) {
  // v2.2：Zabbix 当前问题面板已迁至「故障分析」页
  await page.goto('/faults')
  await expect(page.locator('.zbx-panel .el-table__row').first()).toBeVisible()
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
  // 折叠提示可见（唯一 .zbx-noise-fold）
  await expect(page.locator('.zbx-panel .zbx-noise-fold')).toBeVisible()
  // 噪音行不在主表（默认 noiseFold=true）
  await expect(page.locator('.zbx-panel .el-table__row', { hasText: '虚拟机未运行' })).toHaveCount(0)
  // 切「全显」：点击带 inline-prompt 文本的噪音开关
  await page.locator('.zbx-panel .el-switch:has-text("折叠噪音")').click()
  await expect(page.locator('.zbx-panel .el-table__row', { hasText: '虚拟机未运行' })).toHaveCount(1)
})

// ── F2：批量只分析真实告警，噪音被跳过 ──────────────────────────
test('F2 批量「全部分析（真实告警）」只分析真实告警并跳过噪音', async ({ page }) => {
  await gotoReports(page)
  await page.locator('.zbx-panel').getByTitle(/仅对未被识别为噪音/).click()
  // 成功 toast 提示跳过噪音
  // 成功 toast 提示跳过噪音（聚合组级口径：「组」）
  await expect(page.getByText(/已跳过/).and(page.getByText(/组噪音/))).toBeVisible()
  // 仅真实告警被分析
  const got = [...analyzedOf(page)].sort()
  expect(got).toEqual(['CPU 使用率过高', '磁盘空间不足'].sort())
})

// ── F3：汇总抽屉分母与跳过提示 ──────────────────────────────────
test('F3 汇总抽屉显示「已分析 X / Y 条真实告警（已忽略噪音 N 条）」', async ({ page }) => {
  await gotoReports(page)
  await page.locator('.zbx-panel').getByTitle(/仅对未被识别为噪音/).click()
  await expect(page.getByText(/已跳过/)).toBeVisible()
  // 抽屉已自动打开；断言头部文案
  await expect(page.locator('.el-drawer').getByText(/已分析 2 \/ 2 组真实告警（已忽略噪音 1 组）/)).toBeVisible()
})

// ── F4：逐条按需·含噪音（切全显后噪音行可点 AI 分析）────────────
test('F4 逐条「AI 分析」对噪音告警也按需可用', async ({ page }) => {
  await gotoReports(page)
  // 切全显，让噪音行进入主表
  await page.locator('.zbx-panel .el-switch:has-text("折叠噪音")').click()
  const noiseRow = page.locator('.zbx-panel .el-table__row', { hasText: '虚拟机未运行' })
  await expect(noiseRow).toHaveCount(1)
  // 打开该行 popover（首次展开即自动按需分析该噪音告警）
  await openAndAnalyzeRow(page, noiseRow)
  // 噪音问题名被分析
  await expect.poll(() => analyzedOf(page)).toContain('虚拟机未运行 on esxi-01')
})

// ── F6：自动分析排除噪音 ───────────────────────────────────────
test('F6 自动分析（autoTrigger）只分析真实告警，排除噪音', async ({ page }) => {
  await gotoReports(page)
  // 开启「自动分析」开关
  await page.locator('label.ai-config-item', { hasText: '自动分析' }).locator('.el-switch').click()
  // 触发问题刷新 → loadProblems → maybeAutoTrigger（仅真实告警）
  await page.locator('.zbx-panel').getByRole('button', { name: '刷新' }).click()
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
  const realRow = page.locator('.zbx-panel .el-table__row', { hasText: 'CPU 使用率过高' })
  // 单次点击引用按钮即触发分析（首次展开自动 runAi），500 返回后弹层显示友好错误
  await openAndAnalyzeRow(page, realRow)
  await expect(page.locator('.el-popper').getByText(/AI 分析失败，请检查系统设置中的 AI 模型配置/)).toBeVisible()
})

// ── R1：巡检报告列表·勾选多份 → 批量导出 zip（HTML + PDF）──────
// 验证：列表渲染可选行 → 勾选 2 份巡检报告 → 出现「批量导出」按钮 →
// 点击后向 /reports/export-batch 发起 POST（body.items 仅含被勾选项）→
// 浏览器下载到合规命名的 zip（含 HTML + PDF）。
// 注：本用例属于「巡检报告」功能，不在 F1–F12 的 Zabbix AI 测试方案内，故用 R 编号避免与清单 F11 混淆。
const EXPORT_ZIP_B64 =
  'UEsDBBQAAAgAAAAAIQBYZuWIIAAAACAAAAAzAAAA5qC45b+D5Lqk5piT57O757uf5beh5qOAX+aJi+WKqOW3oeajgF8yMDI2MDcyNS5odG1sPGh0bWw+PGJvZHk+cmVwb3J0PC9ib2R5PjwvaHRtbD5QSwMEFAAACAAAAAAhAJj/sRMfAAAAHwAAAC0AAADnlJ/kuqfnjq/looPml6XmiqXmqKHmnb9f5pel5oqlXzIwMjYwNzI0Lmh0bWw8aHRtbD48Ym9keT5kYWlseTwvYm9keT48L2h0bWw+UEsDBBQAAAgAAAAAIQD4yZN/DQAAAA0AAAAyAAAA5qC45b+D5Lqk5piT57O757uf5beh5qOAX+aJi+WKqOW3oeajgF8yMDI2MDcyNS5wZGYlUERGLTEuNCBmYWtlUEsDBBQAAAgAAAAAIQD4yZN/DQAAAA0AAAAsAAAA55Sf5Lqn546v5aKD5pel5oql5qih5p2/X+aXpeaKpV8yMDI2MDcyNC5wZGYlUERGLTEuNCBmYWtlUEsBAhQDFAAACAAAAAAhAFhm5YggAAAAIAAAADMAAAAAAAAAAAAAAIABAAAAAOaguOW/g+S6pOaYk+ezu+e7n+W3oeajgF/miYvliqjlt6Hmo4BfMjAyNjA3MjUuaHRtbFBLAQIUAxQAAAgAAAAAIQCY/7ETHwAAAB8AAAAtAAAAAAAAAAAAAACAAXEAAADnlJ/kuqfnjq/looPml6XmiqXmqKHmnb9f5pel5oqlXzIwMjYwNzI0Lmh0bWxQSwECFAMUAAAIAAAAACEA+MmTfw0AAAANAAAAMgAAAAAAAAAAAAAAgAHbAAAA5qC45b+D5Lqk5piT57O757uf5beh5qOAX+aJi+WKqOW3oeajgF8yMDI2MDcyNS5wZGZQSwECFAMUAAAIAAAAACEA+MmTfw0AAAANAAAALAAAAAAAAAAAAAAAgAE4AQAA55Sf5Lqn546v5aKD5pel5oql5qih5p2/X+aXpeaKpV8yMDI2MDcyNC5wZGZQSwUGAAAAAAQABAB2AQAAjwEAAAAA'

test('R1 勾选多份巡检报告后批量导出 zip（HTML + PDF）', async ({ page }) => {
  // 桩化报告列表数据（其余接口沿用 beforeEach 的默认 mock）
  // 注意 page.route 用正则匹配，避免 glob 因查询串 ?limit=15 失配
  await page.route(/\/api\/v1\/inspections\/tasks/, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      items: [
        { id: 11, template_name: '核心交易系统巡检', trigger_type: 'manual', started_at: '2026-07-25T08:00:00', overall_score: 92, total_hosts: 8, warning_count: 1, error_count: 0, critical_count: 0 },
        { id: 12, template_name: '生产环境日报模板', trigger_type: 'scheduled_daily', started_at: '2026-07-24T02:00:00', overall_score: 85, total_hosts: 12, warning_count: 3, error_count: 0, critical_count: 0 },
      ],
    }) }),
  )
  await page.route(/\/api\/v1\/digests/, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0 }) }),
  )
  await page.route(/\/api\/v1\/reports\/recent-issues/, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }),
  )

  await page.goto('/reports')
  await expect(page.locator('.el-table__row').first()).toBeVisible()

  // 巡检记录列表 = 页面中第一个 el-table（巡检报告页顶部「巡检记录」卡片）
  const reportTable = page.locator('.el-table').first()
  await expect(reportTable.getByText('核心交易系统巡检')).toBeVisible()

  // 勾选两份巡检报告（行内选择列复选框）
  const rowA = reportTable.locator('.el-table__row', { hasText: '核心交易系统巡检' })
  const rowB = reportTable.locator('.el-table__row', { hasText: '生产环境日报模板' })
  await rowA.locator('.el-checkbox').click()
  await rowB.locator('.el-checkbox').click()

  // 选中后「批量导出」按钮出现；捕获下载事件与导出请求
  await expect(page.getByRole('button', { name: /批量导出/ })).toBeVisible()
  const downloadPromise = page.waitForEvent('download')
  const reqPromise = page.waitForRequest(
    (r) => r.url().includes('/reports/export-batch') && r.method() === 'POST',
  )

  // 桩化批量导出后端：返回合法 zip（含 HTML + PDF）
  await page.route(/\/api\/v1\/reports\/export-batch/, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/zip',
      headers: { 'Content-Disposition': "attachment; filename*=UTF-8''patrol_reports_20260725_120000.zip" },
      body: Buffer.from(EXPORT_ZIP_B64, 'base64'),
    }),
  )

  await page.getByRole('button', { name: /批量导出/ }).click()

  // 断言 1：导出请求体仅含被勾选的 2 份巡检报告（周报 id 21 未勾选）
  const req = await reqPromise
  const body = req.postDataJSON()
  expect(body.items).toEqual(
    expect.arrayContaining([
      { kind: 'task', id: 11, period: undefined },
      { kind: 'task', id: 12, period: undefined },
    ]),
  )
  expect(body.items).toHaveLength(2)

  // 断言 2：下载文件名合规（patrol_reports_<时间戳>.zip）
  const download = await downloadPromise
  expect(download.suggestedFilename()).toMatch(/^patrol_reports_.*\.zip$/)

  // 断言 3：下载落盘文件确为合法 zip，且内含 HTML + PDF
  const dlPath = await download.path()
  const raw = fs.readFileSync(dlPath!)
  expect(raw.subarray(0, 2).toString('latin1')).toBe('PK') // zip 文件头
  expect(raw.toString('latin1')).toMatch(/\.html/)          // 含 HTML 报告
  expect(raw.toString('latin1')).toMatch(/\.pdf/)           // 含 PDF 报告
})
