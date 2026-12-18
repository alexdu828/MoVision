import { test, expect, type Page } from '@playwright/test'

/** MCP 配置：设置页列表、测试连接、新增/编辑/启停/删除（脱机 mock 全部 API） */

interface MockServer {
  id: number
  name: string
  description: string
  enabled: boolean
  transport: 'stdio' | 'http' | 'sse'
  command: string
  args: string[]
  url: string
  headers: Record<string, string>
  env: Record<string, string>
  timeout: number
  created_at: string | null
  updated_at: string | null
}

interface SeenMcp {
  testBodies: any[]
  savedTestIds: number[]
  putBodies: any[]
  deletedIds: number[]
  servers: MockServer[]
  nextId: number
}

async function mockApi(page: Page): Promise<SeenMcp> {
  const seen: SeenMcp = {
    testBodies: [],
    savedTestIds: [],
    putBodies: [],
    deletedIds: [],
    servers: [{
      id: 1,
      name: 'ops-tools',
      description: '运维工具箱',
      enabled: true,
      transport: 'stdio',
      command: 'python',
      args: ['-m', 'ops_mcp'],
      url: '',
      headers: {},
      env: { API_TOKEN: '******', LOG_LEVEL: 'info' },
      timeout: 20,
      created_at: null,
      updated_at: null,
    }],
    nextId: 2,
  }

  await page.route('**/api/v1/**', (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname
    const method = route.request().method()
    const json = (obj: any, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(obj) })

    if (method === 'POST' && path === '/api/v1/auth/login')
      return json({ access_token: 't', username: 'admin', role: 'admin' })

    if (path === '/api/v1/settings/mcp-servers' && method === 'GET')
      return json(seen.servers)
    if (path === '/api/v1/settings/mcp-servers' && method === 'POST') {
      const body = route.request().postDataJSON()
      const created: MockServer = {
        id: seen.nextId++,
        name: body.name,
        description: body.description || '',
        enabled: body.enabled !== false,
        transport: body.transport,
        command: body.command || '',
        args: body.args || [],
        url: body.url || '',
        headers: body.headers || {},
        env: body.env || {},
        timeout: body.timeout || 30,
        created_at: null,
        updated_at: null,
      }
      seen.servers.push(created)
      return json(created)
    }
    if (path === '/api/v1/settings/mcp-servers/test' && method === 'POST') {
      const body = route.request().postDataJSON()
      seen.testBodies.push(body)
      return json({
        success: true,
        message: '连接成功，发现 2 个工具',
        tools: [
          { name: 'query_alerts', description: '查询当前告警', openai_name: `mcp__${body.name}__query_alerts` },
          { name: 'get_host', description: '查询主机信息', openai_name: `mcp__${body.name}__get_host` },
        ],
        duration_ms: 42,
      })
    }
    const savedTest = path.match(/^\/api\/v1\/settings\/mcp-servers\/(\d+)\/test$/)
    if (savedTest && method === 'POST') {
      const id = Number(savedTest[1])
      seen.savedTestIds.push(id)
      const server = seen.servers.find((s) => s.id === id)
      return json({
        success: true,
        message: '连接成功，发现 1 个工具',
        tools: [{
          name: 'list_hosts',
          description: '列出主机',
          openai_name: `mcp__${server?.name || 'unknown'}__list_hosts`,
        }],
        duration_ms: 18,
      })
    }
    const item = path.match(/^\/api\/v1\/settings\/mcp-servers\/(\d+)$/)
    if (item && method === 'PUT') {
      const id = Number(item[1])
      const body = route.request().postDataJSON()
      seen.putBodies.push({ id, body })
      const idx = seen.servers.findIndex((s) => s.id === id)
      if (idx >= 0) {
        seen.servers[idx] = {
          ...seen.servers[idx],
          name: body.name,
          description: body.description || '',
          enabled: body.enabled !== false,
          transport: body.transport,
          command: body.command || '',
          args: body.args || [],
          url: body.url || '',
          headers: body.headers || {},
          env: body.env || {},
          timeout: body.timeout || 30,
        }
        return json(seen.servers[idx])
      }
      return json({ detail: 'MCP 服务不存在' }, 404)
    }
    if (item && method === 'DELETE') {
      const id = Number(item[1])
      seen.deletedIds.push(id)
      seen.servers = seen.servers.filter((s) => s.id !== id)
      return json({ ok: true })
    }

    if (path === '/api/v1/settings/noise-rules') return json({ rules: [] })
    if (path.startsWith('/api/v1/settings')) return json({})
    return json({})
  })
  return seen
}

async function loginAndOpenSettings(page: Page) {
  await page.goto('/login')
  await page.locator('#account').fill('admin')
  await page.locator('#password').fill('admin')
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForURL('**/dashboard')
  await page.goto('/settings')
  await page.getByRole('tab', { name: /MCP 配置/ }).click()
  await expect(page.locator('.mcp-panel')).toBeVisible()
}

test('MCP1 设置页展示列表并测试已保存连接预览工具', async ({ page }) => {
  const seen = await mockApi(page)
  await loginAndOpenSettings(page)

  const row = page.locator('.mcp-panel .el-table__row').filter({ hasText: 'ops-tools' })
  await expect(row).toContainText('python -m ops_mcp')
  await expect(row).toContainText('已启用')
  await expect(row).toContainText('环境变量 2 个')
  await expect(row).not.toContainText('******')

  await row.getByRole('button', { name: '测试连接' }).click()
  const dialog = page.locator('.el-dialog').filter({ hasText: '测试结果 - ops-tools' })
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('发现工具（1）')
  await expect(dialog).toContainText('list_hosts')
  await expect(dialog).toContainText('mcp__ops-tools__list_hosts')
  expect(seen.savedTestIds).toEqual([1])
})

test('MCP2 新增 HTTP 服务：表单测试连接并预览工具，保存后出现在列表', async ({ page }) => {
  const seen = await mockApi(page)
  await loginAndOpenSettings(page)

  await page.getByRole('button', { name: '新增 MCP 服务' }).click()
  const dialog = page.locator('.el-dialog').filter({ hasText: '新增 MCP 服务' })
  await expect(dialog).toBeVisible()

  await dialog.getByPlaceholder(/ops-tools/).fill('web-tools')
  await dialog.getByPlaceholder('用途说明（可选）').fill('Web 工具服务')
  await dialog.locator('.el-radio-button', { hasText: 'Streamable HTTP' }).click()
  await dialog.getByPlaceholder('https://mcp.example.com/mcp').fill('https://mcp.example.com/mcp?token=******')
  await dialog.getByRole('button', { name: /添加请求头/ }).click()
  await dialog.locator('input[placeholder*="请求头名"]').fill('Authorization')
  await dialog.locator('input[placeholder*="请求头值"]').fill('Bearer secret-token')

  await dialog.getByRole('button', { name: /测试连接/ }).click()
  await expect(dialog).toContainText('发现工具（2）')
  await expect(dialog).toContainText('query_alerts')
  await expect(dialog).toContainText('mcp__web-tools__query_alerts')
  expect(seen.testBodies).toHaveLength(1)
  expect(seen.testBodies[0]).toMatchObject({
    name: 'web-tools',
    transport: 'http',
    url: 'https://mcp.example.com/mcp?token=******',
    headers: { Authorization: 'Bearer secret-token' },
    timeout: 30,
  })

  await dialog.getByRole('button', { name: '保存' }).click()
  await expect(dialog).toBeHidden()
  const row = page.locator('.mcp-panel .el-table__row').filter({ hasText: 'web-tools' })
  await expect(row).toContainText('Web 工具服务')
  await expect(row).toContainText('HTTP')
  await expect(row).toContainText('https://mcp.example.com/mcp?token=******')
})

test('MCP3 编辑/启停/删除已保存服务并携带掩码密钥', async ({ page }) => {
  const seen = await mockApi(page)
  await loginAndOpenSettings(page)

  // 编辑：保留掩码值原样提交，仅改说明
  const row = page.locator('.mcp-panel .el-table__row').filter({ hasText: 'ops-tools' })
  await row.getByRole('button', { name: '编辑' }).click()
  const editDialog = page.locator('.el-dialog').filter({ hasText: '编辑 MCP 服务' })
  await expect(editDialog).toBeVisible()
  await expect(editDialog.locator('input[placeholder*="变量值"]').first()).toHaveValue('******')
  await editDialog.getByPlaceholder('用途说明（可选）').fill('运维工具箱（更新）')
  await editDialog.getByRole('button', { name: '保存' }).click()
  await expect(editDialog).toBeHidden()
  expect(seen.putBodies).toHaveLength(1)
  expect(seen.putBodies[0].id).toBe(1)
  expect(seen.putBodies[0].body.description).toBe('运维工具箱（更新）')
  expect(seen.putBodies[0].body.env).toEqual({ API_TOKEN: '******', LOG_LEVEL: 'info' })

  // 启停：点击开关停用
  const updatedRow = page.locator('.mcp-panel .el-table__row').filter({ hasText: 'ops-tools' })
  await expect(updatedRow).toContainText('运维工具箱（更新）')
  await updatedRow.locator('.el-switch').click()
  await expect(updatedRow).toContainText('已停用')
  expect(seen.putBodies).toHaveLength(2)
  expect(seen.putBodies[1].body.enabled).toBe(false)

  // 删除：确认弹窗
  await updatedRow.getByRole('button', { name: '删除' }).click()
  const confirmBox = page.locator('.el-message-box')
  await expect(confirmBox).toContainText('确定删除 MCP 服务「ops-tools」')
  await confirmBox.getByRole('button', { name: '删除' }).click()
  await expect(page.locator('.mcp-panel .el-table__row').filter({ hasText: 'ops-tools' })).toHaveCount(0)
  await expect(page.locator('.mcp-panel .el-table__empty-text')).toContainText('尚未配置 MCP 服务')
  expect(seen.deletedIds).toEqual([1])
})
