import { test, expect, type Locator, type Page } from '@playwright/test'

const STATUS = { status: 'healthy', score: 92, blame_node_id: null, blame_path: [] }
const METRIC_GATEWAY = { itemid: '1003', key_: 'gateway.ping', name: '网关连通性', unit: '' }
const METRIC_ORDER = { itemid: '1002', key_: 'order.latency', name: '订单延迟', unit: 'ms' }
const METRIC_DB = { itemid: '1001', key_: 'system.cpu.util', name: 'CPU 使用率', unit: '%' }
const TRIGGER_GATEWAY = { triggerid: '9003', description: '网关不可达', priority: 5, itemids: ['1003'] }
const TRIGGER_ORDER = { triggerid: '9002', description: '订单延迟过高', priority: 4, itemids: ['1002'] }
const TRIGGER_DB = { triggerid: '9001', description: 'CPU 过高', priority: 4, itemids: ['1001'] }
const HOSTS = [
  { hostid: '101', host: 'gateway-01', name: 'gateway-01', status: '0',
    groups: [{ groupid: '1', name: '接入层' }] },
  { hostid: '102', host: 'order-01', name: 'order-01', status: '0',
    groups: [{ groupid: '1', name: '接入层' }] },
  { hostid: '103', host: 'db-01', name: 'db-01', status: '0',
    groups: [{ groupid: '2', name: '数据库集群' }] },
]
const HOST_GROUPS = [
  { groupid: '1', name: '接入层' },
  { groupid: '2', name: '数据库集群' },
]
const HOST_ITEMS = [
  { itemid: '1001', key_: 'system.cpu.util', name: 'CPU 使用率', units: '%', lastvalue: '12' },
  { itemid: '1002', key_: 'order.latency', name: '订单延迟', units: 'ms', lastvalue: '30' },
  { itemid: '1003', key_: 'gateway.ping', name: '网关连通性', units: '', lastvalue: '1' },
]
const HOST_TRIGGERS = [
  { triggerid: '9001', description: 'CPU 过高', priority: 4, value: '0', itemids: ['1001'],
    item_keys: ['system.cpu.util'], signature: '["CPU 过高",["system.cpu.util"]]' },
  { triggerid: '9002', description: '订单延迟过高', priority: 4, value: '0', itemids: ['1002'],
    item_keys: ['order.latency'], signature: '["订单延迟过高",["order.latency"]]' },
  { triggerid: '9003', description: '网关不可达', priority: 5, value: '0', itemids: ['1003'],
    item_keys: ['gateway.ping'], signature: '["网关不可达",["gateway.ping"]]' },
]
const NODES = [
  {
    id: 1, chain_id: 1, name: '网关', host_id: 101, host_name: 'gateway-01',
    metrics: [METRIC_GATEWAY], triggers: [TRIGGER_GATEWAY], pos_x: 120, pos_y: 140,
    state: { base: 'healthy', final: 'healthy', blame_path: [], score: 95 },
  },
  {
    id: 2, chain_id: 1, name: '订单服务', host_id: 102, host_name: 'order-01',
    metrics: [METRIC_ORDER], triggers: [TRIGGER_ORDER], pos_x: 520, pos_y: 140,
    state: { base: 'healthy', final: 'healthy', blame_path: [], score: 90 },
  },
]
const EDGES = [{
  id: 21, chain_id: 1, source_id: 1, target_id: 2, strength: 'strong',
  item_links: [], source_side: 'right', target_side: 'left', style: null,
}]
const ITEM = {
  id: 1, name: '核心交易链路', description: '测试', critical: false, sort_order: 0,
  root_node_ids: [], node_count: 2, version: 1, status: STATUS, blame_node_name: '',
}
const DETAIL = { ...ITEM, nodes: NODES, edges: EDGES }
const SAVE_DETAIL = {
  ...DETAIL,
  nodes: DETAIL.nodes.map(n => ({ ...n })),
}

const UNKNOWN_STATUS = { status: 'unknown', score: null, blame_node_id: null, blame_path: [] }

/** 模拟 with_status=false：仅返回定义，节点/链路状态为 unknown */
function definitionOnly(detail: Record<string, any>) {
  return {
    ...detail,
    status: { ...UNKNOWN_STATUS },
    nodes: (detail.nodes || []).map((n: any) => ({
      ...n,
      state: { base: 'unknown', final: 'unknown', blame_path: [], score: null },
    })),
  }
}

function mockApi(page: Page) {
  return page.route('**/api/v1/**', (route) => {
    const parsed = new URL(route.request().url())
    const path = parsed.pathname
    const method = route.request().method()
    const withStatus = parsed.searchParams.get('with_status') !== 'false'
    const json = (obj: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(obj) })
    if (method === 'POST' && path === '/api/v1/auth/login')
      return json({ access_token: 't', username: 'admin', role: 'admin' })
    if (path === '/api/v1/business/chains' && method === 'GET') return json([ITEM])
    if (path === '/api/v1/business/chains/1' && method === 'GET')
      return json(withStatus ? DETAIL : definitionOnly(DETAIL))
    if (path === '/api/v1/business/chains/1/status' && method === 'GET')
      return json({ ...DETAIL.status, nodes: Object.fromEntries(DETAIL.nodes.map(n => [n.id, n.state])) })
    if (path === '/api/v1/business/host-items') return json(HOST_ITEMS)
    if (path === '/api/v1/business/host-triggers') return json(HOST_TRIGGERS)
    if (path === '/api/v1/business/icons') return json([])
    if (path === '/api/v1/templates/hosts') return json(HOSTS)
    if (path === '/api/v1/templates/host-groups') return json(HOST_GROUPS)
    if (path === '/api/v1/templates') return json([])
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

async function center(loc: Locator) {
  const b = await loc.boundingBox()
  if (!b) throw new Error('no bounding box')
  return { x: b.x + b.width / 2, y: b.y + b.height / 2, b }
}

function nodeNameInput(page: Page) {
  return page.locator('.biz-drawer .el-form-item').filter({ hasText: '名称' }).locator('input').first()
}

/** SVG 水平/垂直路径的 bbox 高度或宽度为 0，Playwright 认为不可见；改按路径几何中点命中真实鼠标指针 */
async function edgeMidpoint(page: Page, loc: Locator) {
  let pt = { x: 0, y: 0 }
  await expect.poll(async () => {
    pt = await loc.evaluate((el) => {
      const path = el as SVGPathElement
      const p = path.getPointAtLength(path.getTotalLength() / 2)
      const m = path.getScreenCTM()!
      return { x: p.x * m.a + p.y * m.c + m.e, y: p.x * m.b + p.y * m.d + m.f }
    })
    return loc.evaluate((el, point) => {
      const hit = document.elementFromPoint(point.x, point.y)
      const group = el.closest('.biz-edge-group')
      return !!hit && !!group && hit.closest('.biz-edge-group') === group
    }, pt)
  }).toBe(true)
  return pt
}

type MockOpts = {
  saveConflict?: boolean
  failStatusOnce?: boolean
  failLoadOnce?: boolean
  failListStatusOnce?: boolean
  /** 第 from 次（1 开始）及之后的 PUT 请求挂起，直至 promise resolve */
  saveWait?: { from: number; promise: Promise<void> }
  /** 第 from 次（1 开始）及之后的 /status 请求挂起，直至 promise resolve */
  statusWait?: { from: number; promise: Promise<void> }
}

function mockCustomApi(page: Page, detail: Record<string, any>, opts: MockOpts = {}) {
  let stored: Record<string, any> = {
    ...detail,
    nodes: (detail.nodes || []).map((n: any) => ({ ...n })),
    edges: (detail.edges || []).map((e: any) => ({ ...e })),
    annotations: (detail.annotations || []).map((a: any) => ({ ...a })),
  }
  let statusFailsLeft = opts.failStatusOnce ? 1 : 0
  let loadFailsLeft = opts.failLoadOnce ? 1 : 0
  let listStatusFailsLeft = opts.failListStatusOnce ? 1 : 0
  let conflictFailsLeft = opts.saveConflict ? 1 : 0
  let statusCalls = 0
  let saveCalls = 0
  const conflict = (body: Record<string, any>) => route => route.fulfill({
    status: 409, contentType: 'application/json',
    body: JSON.stringify({
      detail: `业务链已被其他用户修改（当前版本 ${stored.version}，提交版本 ${body.version}），请刷新后重试`,
    }),
  })
  return page.route('**/api/v1/**', async (route) => {
    const parsed = new URL(route.request().url())
    const path = parsed.pathname
    const method = route.request().method()
    const withStatus = parsed.searchParams.get('with_status') !== 'false'
    const json = (obj: unknown) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(obj) })
    if (method === 'POST' && path === '/api/v1/auth/login')
      return json({ access_token: 't', username: 'admin', role: 'admin' })
    if (path === '/api/v1/business/chains' && method === 'GET') {
      const { nodes: storedNodes, edges: _edges, ...meta } = stored
      if (listStatusFailsLeft > 0) {
        listStatusFailsLeft -= 1
        return json([{
          ...meta, node_count: storedNodes.length, status: UNKNOWN_STATUS,
          status_error: 'Zabbix 采集失败：zabbix down',
        }])
      }
      return json([{ ...meta, node_count: storedNodes.length }])
    }
    if (path === `/api/v1/business/chains/${detail.id}` && method === 'GET') {
      if (loadFailsLeft > 0) {
        loadFailsLeft -= 1
        return route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: '业务链加载暂时失败' }) })
      }
      return json(withStatus ? stored : definitionOnly(stored))
    }
    if (path === `/api/v1/business/chains/${detail.id}` && method === 'PUT') {
      const body = route.request().postDataJSON() as Record<string, any>
      saveCalls += 1
      if (opts.saveWait && saveCalls >= opts.saveWait.from) await opts.saveWait.promise
      if (conflictFailsLeft > 0) {
        conflictFailsLeft -= 1
        stored = { ...stored, version: (stored.version || 1) + 1, name: `${stored.name}（他人更新）` }
        return conflict(body)(route)
      }
      if (body.version !== stored.version) return conflict(body)(route)
      for (const n of body.nodes || []) {
        if (n.id > 0 && !stored.nodes.some((x: any) => x.id === n.id)) {
          return route.fulfill({
            status: 400, contentType: 'application/json',
            body: JSON.stringify({ detail: '节点不存在或已失效，请刷新后重试' }),
          })
        }
      }
      for (const e of body.edges || []) {
        if (e.id > 0 && !stored.edges.some((x: any) => x.id === e.id)) {
          return route.fulfill({
            status: 400, contentType: 'application/json',
            body: JSON.stringify({ detail: '依赖边不存在或已失效，请刷新后重试' }),
          })
        }
      }
      let nextId = Math.max(0, ...stored.nodes.map((n: any) => n.id), ...stored.edges.map((e: any) => e.id)) + 1
      const idMap = new Map<number, number>()
      for (const n of body.nodes || []) if (n.id <= 0) idMap.set(n.id, nextId++)
      const mapId = (id: number) => (id > 0 ? id : idMap.get(id) ?? id)
      const updatedNodes = (body.nodes || []).map((n: any) => {
        const id = mapId(n.id)
        const old = stored.nodes.find((x: any) => x.id === id)
        return {
          ...n, id, chain_id: detail.id,
          state: old?.state || { base: 'healthy', final: 'healthy', blame_path: [], score: 95 },
        }
      })
      const updatedEdges = (body.edges || []).map((e: any) => ({
        ...e, id: e.id > 0 ? e.id : nextId++, chain_id: detail.id,
        source_id: mapId(e.source_id), target_id: mapId(e.target_id),
      }))
      const rawAnns = (body.annotations || []) as Record<string, any>[]
      const usedAnnIds = new Set<number>(rawAnns.map(a => Number(a.id)).filter(id => id > 0))
      let nextAnnId = Math.max(0, ...usedAnnIds) + 1
      const seenAnnIds = new Set<number>()
      const updatedAnnotations = rawAnns.map(a => {
        let aid = Number(a.id)
        if (!Number.isFinite(aid) || aid <= 0 || seenAnnIds.has(aid)) {
          while (usedAnnIds.has(nextAnnId)) nextAnnId++
          aid = nextAnnId
          usedAnnIds.add(aid)
          nextAnnId++
        }
        seenAnnIds.add(aid)
        return { ...a, id: aid }
      })
      stored = {
        ...stored, ...body, id: detail.id,
        version: (stored.version || 1) + 1,
        nodes: updatedNodes, edges: updatedEdges,
        annotations: updatedAnnotations,
        root_node_ids: (body.root_node_ids || []).map(mapId),
        node_count: updatedNodes.length,
      }
      return json(withStatus ? stored : definitionOnly(stored))
    }
    if (path === `/api/v1/business/chains/${detail.id}/status` && method === 'GET') {
      statusCalls += 1
      if (opts.statusWait && statusCalls >= opts.statusWait.from) await opts.statusWait.promise
      if (statusFailsLeft > 0) {
        statusFailsLeft -= 1
        return route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: '状态服务暂时不可用' }) })
      }
      const statusNodes = Object.fromEntries(stored.nodes.map((n: any) => [n.id, n.state]))
      return json({ ...stored.status, nodes: statusNodes })
    }
    if (path === '/api/v1/business/host-items') return json(HOST_ITEMS)
    if (path === '/api/v1/business/host-triggers') return json(HOST_TRIGGERS)
    if (path === '/api/v1/business/icons') return json([])
    if (path === '/api/v1/templates/hosts') return json(HOSTS)
    if (path === '/api/v1/templates/host-groups') return json(HOST_GROUPS)
    if (path === '/api/v1/templates') return json([])
    return json({})
  })
}

const LONG_NAME = '核心支付网关业务节点生产集群超长名称'
const LONG_HOST = 'prod-core-payment-gateway-01.very-long-domain.example.com'
const P1_DETAIL = {
  id: 1, name: '核心交易链路', description: '故障传播与交互测试', critical: true, sort_order: 0,
  root_node_ids: [1], version: 1,
  status: { status: 'critical', score: 35, blame_node_id: 3, blame_path: [1, 2, 3] },
  nodes: [
    {
      id: 1, chain_id: 1, name: LONG_NAME, host_id: 101, host_name: LONG_HOST,
      metrics: [METRIC_GATEWAY], triggers: [TRIGGER_GATEWAY], pos_x: 80, pos_y: 60,
      state: { base: 'critical', final: 'critical', blame_path: [1, 2, 3], score: 35 },
    },
    {
      id: 2, chain_id: 1, name: '订单服务', host_id: 102, host_name: 'order-01',
      metrics: [METRIC_ORDER], triggers: [TRIGGER_ORDER], pos_x: 360, pos_y: 60,
      state: { base: 'error', final: 'error', blame_path: [2, 3], score: 48 },
    },
    {
      id: 3, chain_id: 1, name: '数据库节点', host_id: 103, host_name: 'db-01',
      metrics: [METRIC_DB], triggers: [TRIGGER_DB], pos_x: 640, pos_y: 60,
      state: { base: 'critical', final: 'critical', blame_path: [3], score: 20 },
    },
    {
      id: 4, chain_id: 1, name: '独立报表节点', host_id: 104, host_name: 'report-01',
      metrics: [METRIC_DB], triggers: [TRIGGER_DB], pos_x: 80, pos_y: 360,
      state: { base: 'healthy', final: 'healthy', blame_path: [], score: 98 },
    },
  ],
  edges: [
    {
      id: 31, chain_id: 1, source_id: 1, target_id: 2, strength: 'strong',
      item_links: [], source_side: 'right', target_side: 'left', style: null,
    },
    {
      id: 32, chain_id: 1, source_id: 2, target_id: 3, strength: 'strong',
      item_links: [], source_side: 'right', target_side: 'left', style: null,
    },
    {
      id: 33, chain_id: 1, source_id: 4, target_id: 1, strength: 'weak',
      item_links: [], source_side: 'top', target_side: 'bottom', style: null,
    },
  ],
}

test('业务画布 P0：缩放/平移/拖拽/防重叠/连线反馈/改接', async ({ page }) => {
  await mockApi(page)
  await login(page)
  await page.goto('/business')
  await page.getByText('核心交易链路').click()
  await expect(page.locator('.biz-canvas')).toBeVisible()
  await expect(page.locator('.biz-node')).toHaveCount(2)

  // 初始 fit
  const world = page.locator('.canvas-world')
  const initTransform = await world.getAttribute('transform')
  expect(initTransform).toContain('scale(1)')

  // 缩放按钮
  await page.getByRole('button', { name: '放大' }).click()
  await expect(page.locator('.zoom-label')).toHaveText('125%')
  await page.getByRole('button', { name: '100%' }).click()
  await expect(page.locator('.zoom-label')).toHaveText('100%')

  // 滚轮缩放
  const wrap = page.locator('.canvas-wrap')
  const wb = await wrap.boundingBox()
  if (!wb) throw new Error('no wrap')
  await page.mouse.move(wb.x + 60, wb.y + wb.height - 80)
  await page.mouse.wheel(0, -300)
  await expect(page.locator('.zoom-label')).not.toHaveText('100%')
  await page.getByRole('button', { name: '100%' }).click()

  // 空白拖拽平移
  const beforePan = await world.getAttribute('transform')
  await page.mouse.move(wb.x + 80, wb.y + wb.height - 60)
  await page.mouse.down()
  await page.mouse.move(wb.x + 140, wb.y + wb.height - 30, { steps: 5 })
  await page.mouse.up()
  const afterPan = await world.getAttribute('transform')
  expect(afterPan).not.toBe(beforePan)

  // 空格 + 拖拽平移（工具栏按钮获得焦点时，空格仍用于平移）
  await page.getByRole('button', { name: '适应' }).click()
  const beforeSpacePan = await world.getAttribute('transform')
  await page.keyboard.down('Space')
  await page.mouse.move(wb.x + 80, wb.y + wb.height - 60)
  await page.mouse.down()
  await page.mouse.move(wb.x + 130, wb.y + wb.height - 40, { steps: 5 })
  await page.mouse.up()
  await page.keyboard.up('Space')
  expect(await world.getAttribute('transform')).not.toBe(beforeSpacePan)
  await page.getByRole('button', { name: '适应' }).click()

  // 节点拖拽 + 网格吸附
  const node1 = page.locator('.biz-node').nth(0)
  const t1 = await node1.getAttribute('transform')
  const c1 = await center(node1)
  await page.mouse.move(c1.x, c1.y)
  await page.mouse.down()
  await page.mouse.move(c1.x + 43, c1.y + 26, { steps: 6 })
  await page.mouse.up()
  const t1After = await node1.getAttribute('transform')
  expect(t1After).not.toBe(t1)
  // 43/26 偏移后吸附到 20 网格：120+40=160, 140+20=160
  expect(t1After).toContain('translate(160, 160)')

  // 拖拽中 pointercancel：恢复原坐标
  await page.evaluate(() => {
    const w = window as Window & { __pid?: number }
    window.addEventListener('pointerdown', e => { w.__pid = e.pointerId }, { once: true, capture: true })
  })
  const nc = await center(node1)
  await page.mouse.move(nc.x, nc.y)
  await page.mouse.down()
  await page.mouse.move(nc.x + 50, nc.y + 30, { steps: 5 })
  const pid = await page.evaluate(() => (window as Window & { __pid?: number }).__pid ?? 1)
  await page.evaluate((id) => {
    window.dispatchEvent(new PointerEvent('pointercancel', { pointerId: id, bubbles: true }))
  }, pid)
  await page.mouse.up()
  expect(await node1.getAttribute('transform')).toBe(t1After)

  // 80% 缩放下拖拽：屏幕位移按比例换算为世界位移（32px -> 40 世界单位 -> 吸附到 200,180）
  await page.getByRole('button', { name: '缩小' }).click()
  await expect(page.locator('.zoom-label')).toHaveText('80%')
  const zc = await center(node1)
  await page.mouse.move(zc.x, zc.y)
  await page.mouse.down()
  await page.mouse.move(zc.x + 32, zc.y + 16, { steps: 6 })
  await page.mouse.up()
  expect(await node1.getAttribute('transform')).toContain('translate(200, 180)')
  await page.getByRole('button', { name: '100%' }).click()
  await expect(page.locator('.zoom-label')).toHaveText('100%')

  // 新增节点不重叠
  const existing = await page.locator('.biz-node').evaluateAll(els => els.map(e => e.getAttribute('transform')))
  await page.getByRole('button', { name: '+ 节点' }).click()
  await expect(page.locator('.biz-node')).toHaveCount(3)
  const allT = await page.locator('.biz-node').evaluateAll(els => els.map(e => e.getAttribute('transform')))
  const added = allT.find(t => !existing.includes(t))!
  expect(added).toBeTruthy()
  const m = added.match(/translate\(([-\d.]+), ([-\d.]+)\)/)
  expect(m).toBeTruthy()
  const nx = Number(m![1]); const ny = Number(m![2])
  for (const t of existing) {
    const mm = t.match(/translate\(([-\d.]+), ([-\d.]+)\)/)!
    const ox = Number(mm[1]); const oy = Number(mm[2])
    const overlap = nx < ox + 160 + 24 && nx + 160 + 24 > ox && ny < oy + 64 + 24 && ny + 64 + 24 > oy
    expect(overlap).toBe(false)
  }
  // 关闭新增节点打开的抽屉，避免遮挡后续拖拽
  await page.keyboard.press('Escape')
  await expect(page.locator('.biz-drawer:visible')).toHaveCount(0)
  await page.getByRole('button', { name: '适应' }).click()

  // 非法连线：节点1 -> 节点2（重复边），过程中显示红框与原因，松手不新增边
  const edgeCountBefore = await page.locator('.edge-hit').count()
  const n1 = page.locator('.biz-node').nth(0)
  const n2 = page.locator('.biz-node').nth(1)
  const handleRight = n1.locator('.link-handle-g').nth(1).locator('.link-handle-hit')
  const hp = await center(handleRight)
  const c2 = await center(n2)
  await page.mouse.move(hp.x, hp.y)
  await page.mouse.down()
  await page.mouse.move(c2.x, c2.y, { steps: 8 })
  await expect(page.locator('.node-link-ring.invalid')).toBeVisible()
  await expect(page.locator('.link-reason')).toContainText('已存在')
  await page.mouse.up()
  await expect(page.locator('.link-reason')).toHaveCount(0)
  await expect(page.locator('.edge-hit')).toHaveCount(edgeCountBefore)

  // 合法连线：节点1 -> 新增节点3
  const n3 = page.locator('.biz-node').nth(2)
  const hp2 = await center(page.locator('.biz-node').nth(0).locator('.link-handle-g').nth(1).locator('.link-handle-hit'))
  const c3 = await center(n3)
  await page.mouse.move(hp2.x, hp2.y)
  await page.mouse.down()
  await page.mouse.move(c3.x, c3.y, { steps: 8 })
  await expect(page.locator('.node-link-ring:not(.invalid)')).toBeVisible()
  await page.mouse.up()
  await expect(page.locator('.edge-hit')).toHaveCount(edgeCountBefore + 1)

  // 最后一条边（节点1 -> 节点3）已选中，出现改接端点手柄
  await expect(page.locator('.edge-endpoint')).toHaveCount(2)

  // 改接 target 到节点2（source=节点1；节点1->节点2 已存在，应判非法）
  const epT = page.locator('.edge-endpoint').nth(1)
  const epPos = await center(epT)
  const c2b = await center(page.locator('.biz-node').nth(1))
  await page.mouse.move(epPos.x, epPos.y)
  await page.mouse.down()
  await page.mouse.move(c2b.x, c2b.y, { steps: 8 })
  await expect(page.locator('.node-link-ring.invalid')).toBeVisible()
  await page.mouse.up()
  // 原边仍保留
  await expect(page.locator('.edge-hit')).toHaveCount(edgeCountBefore + 1)

  // 合法改接 source 到节点2：订单服务 -> 业务节点 3
  const epS = page.locator('.edge-endpoint').nth(0)
  const epSpos = await center(epS)
  await page.mouse.move(epSpos.x, epSpos.y)
  await page.mouse.down()
  await page.mouse.move(c2b.x, c2b.y, { steps: 8 })
  await expect(page.locator('.node-link-ring:not(.invalid)')).toBeVisible()
  await page.mouse.up()
  await expect(page.locator('.edge-rel')).toContainText('订单服务')
  await expect(page.locator('.edge-rel')).toContainText('节点 3')
  await expect(page.locator('.edge-hit')).toHaveCount(edgeCountBefore + 1)
})

test('业务画布 P1：长文本截断与原生提示、故障传播路径高亮与定位', async ({ page }) => {
  await mockCustomApi(page, P1_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(4)

  // 长名称 / 长主机按显示宽度截断，完整信息进入原生 <title>
  const firstNode = page.locator('.biz-node').nth(0)
  const shownName = await firstNode.locator('.node-name').textContent()
  expect(shownName).toContain('…')
  expect(shownName).not.toBe(LONG_NAME)
  const shownSub = await firstNode.locator('.node-sub').textContent()
  expect(shownSub).toContain('…')
  expect(shownSub!.startsWith(LONG_HOST.slice(0, shownSub!.length - 1))).toBe(true)
  const nodeTip = firstNode.locator('title').first()
  await expect(nodeTip).toContainText(LONG_NAME)
  await expect(nodeTip).toContainText(LONG_HOST)
  await expect(nodeTip).toContainText('1 项指标 · 1 个触发器')
  await expect(nodeTip).toContainText('状态：严重（35 分）')

  // blame_path = [1,2,3]：仅 1→2、2→3 高亮，非路径边 4→1 不流动
  await expect(page.locator('.biz-edge.fault')).toHaveCount(2)
  await expect(page.locator('.biz-edge[marker-end]')).toHaveCount(0)
  await expect(page.locator('.edge-cap.hollow-circle')).toHaveCount(6)
  await expect(page.locator('.edge-cap.fault')).toHaveCount(4)
  await expect(page.locator('.biz-edge-group.fault > title')).toHaveCount(2)
  await expect(page.locator('.biz-edge-group.fault > title').first()).toContainText('故障传播路径')
  await expect(page.locator('.edge-flow')).toHaveCount(3)
  await expect(page.locator('.edge-flow.fault')).toHaveCount(2)
  await expect(page.locator('.biz-edge-group:not(.fault) .edge-flow')).toHaveCount(1)
  await expect(page.locator('.canvas-legend')).toContainText('故障传播路径')
  await expect(page.locator('.canvas-legend')).toContainText('根节点')
  await expect(page.locator('.page-head-actions')).toContainText('短板：数据库节点')

  // 短板定位：聚焦传播路径节点（4 个节点 fit 后缩放约 0.96，路径 3 节点可放大到 1.2）
  const world = page.locator('.canvas-world')
  const beforeLocate = await world.getAttribute('transform')
  await page.locator('.status-locate').click()
  await expect.poll(async () => world.getAttribute('transform')).not.toBe(beforeLocate)
  await expect(world).toHaveAttribute('transform', /scale\(1\.2\)/)

  // 选中故障边时蓝色选中态优先于红色故障态
  const faultMid = await edgeMidpoint(page, page.locator('.biz-edge-group.fault .edge-hit').first())
  await page.mouse.click(faultMid.x, faultMid.y)
  await expect(page.locator('.biz-drawer')).toBeVisible()
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('依赖边配置')
  await expect(page.locator('.biz-edge.fault.active')).toHaveCount(1)
  await expect(page.locator('.edge-flow.active.fault')).toHaveCount(1)
  await page.keyboard.press('Escape')
  await expect(page.locator('.biz-node.selected, .biz-edge.active')).toHaveCount(0)
  await expect(page.locator('.edge-flow')).toHaveCount(3)
})

test('业务画布 P1：hover 反馈、拖拽即选抽屉避让、键盘微调与删除', async ({ page }) => {
  await mockCustomApi(page, P1_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(4)

  // 节点 hover 描边增强
  const n4 = page.locator('.biz-node').nth(3)
  const n4Box = n4.locator('.node-box')
  const sw0 = parseFloat(await n4Box.evaluate(el => getComputedStyle(el).strokeWidth))
  await n4.hover()
  await expect.poll(async () => parseFloat(await n4Box.evaluate(el => getComputedStyle(el).strokeWidth))).toBeGreaterThan(sw0)

  // 边 hover 出现高亮底层
  const edgeGroup = page.locator('.biz-edge-group').nth(2)
  const edgeHover = edgeGroup.locator('.edge-hover')
  expect(parseFloat(await edgeHover.evaluate(el => getComputedStyle(el).opacity))).toBe(0)
  const edgeMid = await edgeMidpoint(page, edgeGroup.locator('.edge-hit'))
  await page.mouse.move(edgeMid.x, edgeMid.y)
  await expect.poll(async () => parseFloat(await edgeHover.evaluate(el => getComputedStyle(el).opacity))).toBeGreaterThan(0.05)

  // 初始在抽屉覆盖区的右侧节点：选中后自动平移进可见区域
  const world = page.locator('.canvas-world')
  const beforeSelect = await world.getAttribute('transform')
  const n3 = page.locator('.biz-node').nth(2)
  await n3.click()
  await expect(page.locator('.biz-drawer')).toBeVisible()
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('节点配置')
  await expect.poll(async () => world.getAttribute('transform')).not.toBe(beforeSelect)
  await page.waitForTimeout(400)
  const drawerBox = await page.locator('.biz-drawer').boundingBox()
  const n3Box = await n3.boundingBox()
  const headBox = await page.locator('.page-head').boundingBox()
  expect(drawerBox && n3Box && headBox).toBeTruthy()
  expect(drawerBox!.y).toBeGreaterThanOrEqual(headBox!.y + headBox!.height - 1)
  expect(n3Box!.x + n3Box!.width).toBeLessThanOrEqual(drawerBox!.x)

  // 拖拽开始即切换抽屉内容，松手后目标节点仍避让抽屉
  const n2 = page.locator('.biz-node').nth(1)
  const c2 = await center(n2)
  await page.mouse.move(c2.x, c2.y)
  await page.mouse.down()
  await page.mouse.move(c2.x + 30, c2.y + 15, { steps: 5 })
  await expect(page.locator('.biz-drawer')).toBeVisible()
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('节点配置')
  await expect(page.locator('.biz-node.selected')).toHaveCount(1)
  await expect(page.getByText('未保存', { exact: true })).toBeVisible()
  await page.mouse.up()
  await expect.poll(async () => {
    const nb = await n2.boundingBox()
    const db = await page.locator('.biz-drawer').boundingBox()
    return !!(nb && db && nb.x + nb.width <= db.x)
  }).toBe(true)

  // Esc 取消选中并关闭抽屉
  await page.keyboard.press('Escape')
  await expect(page.locator('.biz-node.selected')).toHaveCount(0)
  await expect(page.locator('.biz-drawer:visible')).toHaveCount(0)

  // 方向键按网格移动，Shift 四分之一网格微调
  await n4.click()
  await expect(page.locator('.biz-node.selected')).toHaveCount(1)
  await expect(n4).toHaveAttribute('transform', /translate\(80, 360\)/)
  await page.keyboard.press('ArrowRight')
  await expect(n4).toHaveAttribute('transform', /translate\(100, 360\)/)
  await page.keyboard.press('Shift+ArrowDown')
  await expect(n4).toHaveAttribute('transform', /translate\(100, 365\)/)

  // Delete 弹确认：取消不删除，确认后删除
  await page.keyboard.press('Delete')
  const delBox = page.locator('.el-message-box').filter({ hasText: '删除节点' })
  await expect(delBox).toBeVisible()
  await delBox.getByRole('button', { name: '取消' }).click()
  await expect(delBox).toBeHidden()
  await expect(page.locator('.biz-node')).toHaveCount(4)
  await page.keyboard.press('Delete')
  const delBox2 = page.locator('.el-message-box').filter({ hasText: '删除节点' })
  await expect(delBox2).toBeVisible()
  await delBox2.getByRole('button', { name: '确定' }).click()
  await expect(page.locator('.biz-node')).toHaveCount(3)
})

test('业务画布 P1：深链 / 刷新恢复 / beforeunload 与离开路由拦截', async ({ page }) => {
  await mockCustomApi(page, DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page).toHaveURL(/\/business\/1$/)
  await expect(page.locator('.biz-canvas')).toBeVisible()
  await expect(page.locator('.biz-node')).toHaveCount(2)

  // 刷新后按 URL 深链重新进入画布
  await page.reload()
  await expect(page).toHaveURL(/\/business\/1$/)
  await expect(page.locator('.biz-node')).toHaveCount(2)

  // 未修改时 beforeunload 不拦截
  const cleanBlocked = await page.evaluate(() => {
    const ev = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(ev)
    return ev.defaultPrevented
  })
  expect(cleanBlocked).toBe(false)

  await page.locator('.biz-node').nth(0).click()
  await page.keyboard.press('ArrowRight')
  await expect(page.getByText('未保存', { exact: true })).toBeVisible()
  const dirtyBlocked = await page.evaluate(() => {
    const ev = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(ev)
    return ev.defaultPrevented
  })
  expect(dirtyBlocked).toBe(true)

  // 跨路由离开（onBeforeRouteLeave）：取消停留，确认后跳转
  await page.getByRole('link', { name: '巡检模板' }).click()
  const leaveBox = page.locator('.el-message-box').filter({ hasText: '未保存' })
  await expect(leaveBox).toBeVisible()
  await leaveBox.getByRole('button', { name: '取消' }).click()
  await expect(leaveBox).toBeHidden()
  await expect(page).toHaveURL(/\/business\/1$/)
  await expect(page.locator('.biz-canvas')).toBeVisible()
  await page.getByRole('link', { name: '巡检模板' }).click()
  await page.locator('.el-message-box').filter({ hasText: '未保存' }).getByRole('button', { name: '确定' }).click()
  await expect(page).toHaveURL(/\/templates$/)

  // 返回列表按钮：取消停留，确认后回列表并清理深链
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await page.locator('.biz-node').nth(0).click()
  await page.keyboard.press('ArrowLeft')
  await expect(page.getByText('未保存', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '返回', exact: true }).click()
  const backBox = page.locator('.el-message-box').filter({ hasText: '未保存' })
  await expect(backBox).toBeVisible()
  await backBox.getByRole('button', { name: '取消' }).click()
  await expect(backBox).toBeHidden()
  await expect(page).toHaveURL(/\/business\/1$/)
  await expect(page.locator('.biz-canvas')).toBeVisible()
  await page.getByRole('button', { name: '返回', exact: true }).click()
  await page.locator('.el-message-box').filter({ hasText: '未保存' }).getByRole('button', { name: '确定' }).click()
  await expect(page).toHaveURL(/\/business$/)
  await expect(page.locator('.clickable-row')).toHaveCount(1)

  // 浏览器后退触发的同路由参数变化同样拦截 dirty，取消后 URL 回到深链
  await page.locator('.clickable-row').click()
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await page.locator('.biz-node').nth(0).click()
  await page.keyboard.press('ArrowRight')
  await expect(page.getByText('未保存', { exact: true })).toBeVisible()
  await page.evaluate(() => window.history.back())
  const navBox = page.locator('.el-message-box').filter({ hasText: '未保存' })
  await expect(navBox).toBeVisible()
  await navBox.getByRole('button', { name: '取消' }).click()
  await expect(navBox).toBeHidden()
  await expect(page).toHaveURL(/\/business\/1$/)
  await expect(page.locator('.biz-canvas')).toBeVisible()
})

test('业务画布 P1：超过 200 条边时关闭流动动画', async ({ page }) => {
  const manyEdges = Array.from({ length: 201 }, (_, i) => ({
    id: 100 + i, chain_id: 1, source_id: 1, target_id: 2, strength: 'strong',
    item_links: [], source_side: 'right', target_side: 'left', style: null,
  }))
  const manyDetail = {
    ...P1_DETAIL,
    nodes: P1_DETAIL.nodes.slice(0, 2),
    edges: manyEdges,
    status: { ...P1_DETAIL.status, blame_node_id: 2, blame_path: [1, 2] },
  }
  await mockCustomApi(page, manyDetail)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-edge.fault')).toHaveCount(201)
  await expect(page.locator('.edge-flow')).toHaveCount(0)
  await page.locator('.biz-node').nth(0).click()
  await expect(page.locator('.biz-drawer')).toBeVisible()
  await expect(page.locator('.edge-flow')).toHaveCount(0)
})

test('业务画布 P2：多选/框选/拖动/对齐/复制粘贴/撤销重做/批量删除', async ({ page }) => {
  await mockCustomApi(page, P1_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(4)
  const n1 = page.locator('.biz-node').nth(0)
  const n2 = page.locator('.biz-node').nth(1)
  const n3 = page.locator('.biz-node').nth(2)
  const n4 = page.locator('.biz-node').nth(3)

  // Shift 点击多选
  await n2.click()
  await n3.click({ modifiers: ['Shift'] })
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('多选（2 项）')
  await expect(page.locator('.biz-node.selected')).toHaveCount(2)

  // 多选整体拖动并吸附到网格
  const c2 = await center(n2)
  await page.mouse.move(c2.x, c2.y)
  await page.mouse.down()
  await page.mouse.move(c2.x + 43, c2.y + 26, { steps: 5 })
  await page.mouse.up()
  await expect(n2).toHaveAttribute('transform', /translate\(400, 80\)/)
  await expect(n3).toHaveAttribute('transform', /translate\(680, 80\)/)
  await expect(page.locator('.biz-node.selected')).toHaveCount(2)
  await page.keyboard.press('Control+z')
  await expect(n2).toHaveAttribute('transform', /translate\(360, 60\)/)
  await expect(n3).toHaveAttribute('transform', /translate\(640, 60\)/)

  // 三节点垂直等距 + 左对齐（先选底部的 n4，避免抽屉打开后小地图移动到左下遮挡）
  await page.keyboard.press('Escape')
  await expect(page.locator('.biz-drawer:visible')).toHaveCount(0)
  await n4.click()
  await n2.click({ modifiers: ['Shift'] })
  await n3.click({ modifiers: ['Shift'] })
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('多选（3 项）')
  await page.getByRole('button', { name: '垂直等距' }).click()
  await expect(n3).toHaveAttribute('transform', /translate\(640, 220\)/)
  await page.getByRole('button', { name: '左对齐' }).click()
  for (const node of [n2, n3, n4]) {
    await expect(node).toHaveAttribute('transform', /translate\(80, /)
  }

  // 批量删除确认并撤销恢复（焦点回到画布节点，避免抽屉控件接管 Delete）
  await n3.focus()
  await page.keyboard.press('Delete')
  const batchBox = page.locator('.el-message-box').filter({ hasText: '批量删除' })
  await expect(batchBox).toBeVisible()
  await batchBox.getByRole('button', { name: '确定' }).click()
  await expect(page.locator('.biz-node')).toHaveCount(1)
  await expect(page.locator('.biz-edge-group')).toHaveCount(0)
  await page.keyboard.press('Control+z')
  await expect(page.locator('.biz-node')).toHaveCount(4)
  await expect(page.locator('.biz-edge-group')).toHaveCount(3)

  // 复制粘贴选中的节点与内部依赖边
  await page.keyboard.press('Escape')
  await n2.click()
  await n3.click({ modifiers: ['Shift'] })
  await page.keyboard.press('Control+c')
  await page.keyboard.press('Control+v')
  await expect(page.locator('.biz-node')).toHaveCount(6)
  await expect(page.locator('.biz-edge-group')).toHaveCount(4)
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('多选（2 项）')

  // 工具栏撤销/重做与快捷键一致
  const undoBtn = page.getByRole('button', { name: '撤销' })
  const redoBtn = page.getByRole('button', { name: '重做' })
  await undoBtn.click()
  await expect(page.locator('.biz-node')).toHaveCount(4)
  await expect(page.locator('.biz-edge-group')).toHaveCount(3)
  await expect(redoBtn).toBeEnabled()
  await redoBtn.click()
  await expect(page.locator('.biz-node')).toHaveCount(6)
  await page.keyboard.press('Control+z')
  await expect(page.locator('.biz-node')).toHaveCount(4)
  await page.keyboard.press('Control+Shift+z')
  await expect(page.locator('.biz-node')).toHaveCount(6)
  await page.keyboard.press('Control+z')
  await expect(page.locator('.biz-node')).toHaveCount(4)

  // Shift 拖空白框选 n1/n2 及其边
  await page.keyboard.press('Escape')
  const b1 = await n1.boundingBox()
  const b2 = await n2.boundingBox()
  expect(b1 && b2).toBeTruthy()
  await page.keyboard.down('Shift')
  await page.mouse.move(b1!.x - 25, b1!.y - 25)
  await page.mouse.down()
  await page.mouse.move(b2!.x + b2!.width + 25, b2!.y + b2!.height + 25, { steps: 6 })
  await page.mouse.up()
  await page.keyboard.up('Shift')
  await expect(page.locator('.biz-node.selected')).toHaveCount(2)
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('多选（3 项）')
})

test('业务画布 P3：保存携带 version 并在成功后递增', async ({ page }) => {
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, SAVE_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  await page.locator('.biz-node').nth(0).click()
  await nodeNameInput(page).fill('网关A')
  await expect(page.getByText('未保存', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('已保存', { exact: true })).toBeVisible()
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  expect(putBodies.length).toBe(1)
  expect(putBodies[0].version).toBe(1)

  await page.locator('.biz-node').nth(0).click()
  await nodeNameInput(page).fill('网关B')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect.poll(() => putBodies.length).toBe(2)
  expect(putBodies[1].version).toBe(2)
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
})

test('业务画布 P0：编辑后自动异步保存，连续输入合并并保留选中态', async ({ page }) => {
  const putBodies: Record<string, any>[] = []
  const putUrls: string[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) {
      putBodies.push(req.postDataJSON())
      putUrls.push(req.url())
    }
  })
  await mockCustomApi(page, SAVE_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  await page.locator('.biz-node').nth(0).click()
  const input = nodeNameInput(page)
  await input.fill('自动保存A')
  await expect(page.getByText('未保存', { exact: true })).toBeVisible()
  await page.waitForTimeout(300)
  expect(putBodies.length).toBe(0)

  await expect.poll(() => putBodies.length).toBe(1)
  expect(new URL(putUrls[0]).searchParams.get('with_status')).toBe('false')
  expect(putBodies[0].version).toBe(1)
  expect(putBodies[0].nodes.find((n: any) => n.id === 1).name).toBe('自动保存A')
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  await expect(input).toHaveValue('自动保存A')
  await expect(page.locator('.biz-node.selected')).toHaveCount(1)

  // 防抖窗口内的连续输入合并为一次保存
  await input.fill('自动保存B')
  await input.fill('自动保存C')
  await expect.poll(() => putBodies.length).toBe(2)
  expect(putBodies[1].version).toBe(2)
  expect(putBodies[1].nodes.find((n: any) => n.id === 1).name).toBe('自动保存C')
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  expect(putBodies.length).toBe(2)
})

test('业务画布 P0：保存进行中继续编辑会串行保存并使用最新版本', async ({ page }) => {
  let releaseSave!: () => void
  const saveGate = new Promise<void>(resolve => { releaseSave = resolve })
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, SAVE_DETAIL, { saveWait: { from: 1, promise: saveGate } })
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  await page.locator('.biz-node').nth(0).click()
  const input = nodeNameInput(page)
  await input.fill('第一次')
  await expect.poll(() => putBodies.length).toBe(1)
  await input.fill('第二次')
  await expect(page.getByText('未保存', { exact: true })).toBeVisible()
  // 首个请求仍挂起时防抖计时到达，保存应进入 pending 而不是并发提交旧版本
  await page.waitForTimeout(1100)
  expect(putBodies.length).toBe(1)

  releaseSave()
  await expect.poll(() => putBodies.length).toBe(2)
  expect(putBodies[1].version).toBe(2)
  expect(putBodies[1].nodes.find((n: any) => n.id === 1).name).toBe('第二次')
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  await expect(page.locator('.canvas-banner.conflict')).toBeHidden()
  await expect(input).toHaveValue('第二次')
})

test('业务画布 P0：自动保存新建节点后替换临时 ID 并继续自动保存', async ({ page }) => {
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, SAVE_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  const drawer = page.locator('.biz-drawer')
  await page.getByRole('button', { name: '+ 节点' }).click()
  await drawer.locator('.el-form-item').filter({ hasText: /^主机/ }).locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: 'order-01' }).click()
  await drawer.locator('.el-form-item').filter({ hasText: /^监控项/ }).locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: '订单延迟' }).click()
  await drawer.locator('.el-drawer__header').click()
  await drawer.locator('.el-form-item').filter({ hasText: /^健康触发器/ }).locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: '订单延迟过高' }).click()
  await drawer.locator('.el-drawer__header').click()

  await expect.poll(() => putBodies.length).toBe(1)
  expect(putBodies[0].nodes.find((n: any) => n.id <= 0)).toBeTruthy()
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  await expect(page.locator('.biz-node')).toHaveCount(3)
  await expect(page.locator('.biz-node.selected')).toHaveCount(1)
  await expect(drawer.locator('.el-drawer__title')).toHaveText('节点配置')
  await expect(drawer).toContainText('订单延迟')
  await expect(drawer).toContainText('订单延迟过高')

  await nodeNameInput(page).fill('新节点改名')
  await expect.poll(() => putBodies.length).toBe(2)
  const renamed = putBodies[1].nodes.find((n: any) => n.name === '新节点改名')
  expect(renamed).toBeTruthy()
  expect(renamed.id).toBeGreaterThan(0)
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  expect(putBodies.length).toBe(2)
})

test('业务画布 P0：删除已保存节点后撤销恢复临时 ID、实时状态并继续保存', async ({ page }) => {
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, SAVE_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(page.locator('.biz-edge-group')).toHaveCount(1)
  const gateway = page.locator('.biz-node').filter({ hasText: '网关' })
  await expect(gateway.locator('.node-score')).toHaveText('95')

  await gateway.click()
  await page.keyboard.press('Delete')
  const delBox = page.locator('.el-message-box').filter({ hasText: '删除节点' })
  await expect(delBox).toBeVisible()
  await delBox.getByRole('button', { name: '确定' }).click()
  await expect(page.locator('.biz-node')).toHaveCount(1)
  await expect(page.locator('.biz-edge-group')).toHaveCount(0)
  await expect.poll(() => putBodies.length).toBe(1)
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()

  await page.getByRole('button', { name: '撤销' }).click()
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(page.locator('.biz-edge-group')).toHaveCount(1)
  await expect(page.locator('.biz-node').filter({ hasText: '网关' }).locator('.node-score'))
    .toHaveText('95', { timeout: 1500 })

  await expect.poll(() => putBodies.length).toBe(2)
  const restoredNode = putBodies[1].nodes.find((n: any) => n.name === '网关')
  expect(restoredNode?.id).toBeLessThan(0)
  expect(putBodies[1].edges).toHaveLength(1)
  expect(putBodies[1].edges[0].id).toBeLessThan(0)
  expect(putBodies[1].edges[0].source_id).toBe(restoredNode.id)
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  await expect(page.locator('.canvas-banner.error')).toBeHidden()
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(page.locator('.biz-edge-group')).toHaveCount(1)
})

test('业务画布 P0：自动保存响应替换临时 ID 时不中断进行中的节点拖拽', async ({ page }) => {
  let releaseSave!: () => void
  const saveGate = new Promise<void>(resolve => { releaseSave = resolve })
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, SAVE_DETAIL, { saveWait: { from: 1, promise: saveGate } })
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  const drawer = page.locator('.biz-drawer')
  await page.getByRole('button', { name: '+ 节点' }).click()
  await expect(page.locator('.biz-node')).toHaveCount(3)
  await drawer.locator('.el-form-item').filter({ hasText: /^主机/ }).locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: 'order-01' }).click()
  await drawer.locator('.el-form-item').filter({ hasText: /^监控项/ }).locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: '订单延迟' }).click()
  await drawer.locator('.el-drawer__header').click()
  await drawer.locator('.el-form-item').filter({ hasText: /^健康触发器/ }).locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: '订单延迟过高' }).click()
  await drawer.locator('.el-drawer__header').click()
  await expect.poll(() => putBodies.length).toBe(1)
  expect(putBodies[0].nodes.some((n: any) => n.id <= 0)).toBe(true)
  await drawer.locator('.el-drawer__close-btn').click()
  await expect(page.locator('.biz-drawer:visible')).toHaveCount(0)

  const added = page.locator('.biz-node').filter({ hasText: '节点 3' })
  const start = await center(added)
  const responsePromise = page.waitForResponse(res =>
    res.request().method() === 'PUT' && res.url().includes('/business/chains/1'))
  await page.mouse.move(start.x, start.y)
  await page.mouse.down()
  await page.mouse.move(start.x + 30, start.y + 20, { steps: 4 })
  const transformBefore = await added.getAttribute('transform')

  releaseSave()
  await responsePromise
  await expect(page.getByRole('button', { name: '保存', exact: true })).not.toHaveClass(/is-loading/)
  const transformAfterSave = await added.getAttribute('transform')
  expect(transformAfterSave).toBe(transformBefore)

  await page.mouse.move(start.x + 90, start.y + 70, { steps: 5 })
  const transformAfterMove = await added.getAttribute('transform')
  expect(transformAfterMove).not.toBe(transformAfterSave)
  await page.mouse.up()

  await expect.poll(() => putBodies.length).toBe(2)
  const moved = putBodies[1].nodes.find((n: any) => n.name === '节点 3')
  expect(moved?.id).toBeGreaterThan(0)
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
})

test('业务画布：复制节点可改名称主机并保留全部配置参数', async ({ page }) => {
  const putBodies: Record<string, unknown>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, SAVE_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  const drawer = page.locator('.biz-drawer')
  await page.locator('.biz-node').nth(1).click()
  await expect(drawer.locator('.el-drawer__title')).toHaveText('节点配置')
  await expect(nodeNameInput(page)).toHaveValue('订单服务')
  await page.getByRole('button', { name: '复制节点' }).click()
  await expect(page.locator('.biz-node')).toHaveCount(3)

  // 复制后可修改名称与主机，监控项/触发器/图标等其它配置保持不变
  await nodeNameInput(page).fill('订单服务副本')
  await drawer.locator('.el-form-item').filter({ hasText: /^主机/ }).locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: 'db-01' }).click()
  await expect(drawer).toContainText('订单延迟')
  await expect(drawer).toContainText('订单延迟过高')

  // 保留的监控项/触发器仍可修改，图标也可修改
  const metricItem = drawer.locator('.el-form-item').filter({ hasText: /^监控项/ })
  await metricItem.locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: 'CPU 使用率' }).click()
  await metricItem.locator('.el-tag').filter({ hasText: '订单延迟' }).locator('.el-tag__close').click()
  await drawer.locator('.el-drawer__header').click()
  const triggerItem = drawer.locator('.el-form-item').filter({ hasText: /^健康触发器/ })
  await triggerItem.locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: 'CPU 过高' }).click()
  await triggerItem.locator('.el-tag').filter({ hasText: '订单延迟过高' }).locator('.el-tag__close').click()
  await drawer.locator('.el-drawer__header').click()
  await drawer.locator('button[title="数据库"]').click()
  type SavedNode = {
    id: number; name: string; host_id: number | null; host_name: string
    metrics: unknown[]; triggers: { triggerid: string; itemids: string[] }[]; icon: string
  }
  await expect.poll(() => {
    const last = putBodies[putBodies.length - 1] as { nodes?: SavedNode[] } | undefined
    const copied = last?.nodes?.find(n => n.name === '订单服务副本')
    return copied ? `${copied.host_id}|${copied.icon}|${copied.metrics.length}|${copied.triggers.length}` : ''
  }).toBe('103|preset:database|1|1')
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  const body = putBodies[putBodies.length - 1] as { nodes: SavedNode[] }
  const copied = body.nodes.find(n => n.name === '订单服务副本')
  expect(copied).toBeTruthy()
  expect(copied!.name).toBe('订单服务副本')
  expect(copied!.host_id).toBe(103)
  expect(copied!.host_name).toBe('db-01')
  expect(copied!.metrics).toEqual([METRIC_DB])
  expect(copied!.triggers).toHaveLength(1)
  expect(copied!.triggers[0].triggerid).toBe('9001')
  expect(copied!.triggers[0].itemids).toEqual(['1001'])
  expect(copied!.icon).toBe('preset:database')
})


test('业务画布：群组节点展示图标、主机数量与异常主机 tooltip', async ({ page }) => {
  const groupTrigger = {
    triggerid: '9001', description: 'CPU 过高', priority: 4, itemids: [],
    item_keys: ['system.cpu.util'], signature: '["CPU 过高",["system.cpu.util"]]',
  }
  const groupDetail = {
    ...DETAIL,
    nodes: [{
      id: 1, chain_id: 1, name: '数据库集群', target_type: 'host_group',
      host_id: 103, host_name: 'db-01', host_group_id: 2, host_group_name: '数据库集群',
      icon: 'preset:database', metrics: [METRIC_DB], triggers: [groupTrigger],
      pos_x: 120, pos_y: 140,
      state: {
        base: 'critical', final: 'critical', blame_path: [], score: 20,
        group_host_count: 2, group_abnormal_hosts: ['db-02'], group_unknown_hosts: [],
      },
    }],
    edges: [],
  }
  await mockCustomApi(page, groupDetail)
  await login(page)
  await page.goto('/business/1')
  const node = page.locator('.biz-node')
  await expect(node).toHaveCount(1)
  await expect(node.locator('.node-icon path')).toHaveCount(3)
  await expect(node.locator('.node-group-mark')).toHaveText('组')
  await expect(node.locator('title').first()).toContainText('主机数量：2 台')
  await expect(node.locator('title').first()).toContainText('异常主机：db-02')
  await node.click()
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('节点配置')
  await expect(nodeNameInput(page)).toHaveValue('数据库集群')
  await expect(page.locator('.biz-drawer')).toContainText('基准主机')
  await expect(page.locator('.biz-drawer')).toContainText('数据库集群')
})


test('业务画布 P3：409 冲突保留本地草稿，刷新后按新版本保存', async ({ page }) => {
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, SAVE_DETAIL, { saveConflict: true })
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  await page.locator('.biz-node').nth(0).click()
  const nameInput = nodeNameInput(page)
  await nameInput.fill('本地草稿')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  const banner = page.locator('.canvas-banner.conflict')
  await expect(banner).toBeVisible()
  await expect(banner).toContainText('已被其他用户修改')
  await expect(page.getByText('未保存', { exact: true })).toBeVisible()
  expect(putBodies.length).toBe(1)
  expect(putBodies[0].version).toBe(1)

  // 冲突后未丢草稿：当前输入仍是本地修改
  await banner.getByRole('button', { name: '继续编辑' }).click()
  await expect(banner).toBeHidden()
  await expect(nameInput).toHaveValue('本地草稿')

  // 重新保存仍冲突，随后丢弃本地刷新到他人版本
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(banner).toBeVisible()
  await banner.getByRole('button', { name: '丢弃本地并刷新' }).click()
  await expect(banner).toBeHidden()
  await expect(page.getByText('核心交易链路（他人更新）').first()).toBeVisible()
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()

  // 刷新后版本为 2，再次保存携带版本 2
  await page.locator('.biz-node').nth(0).click()
  await nodeNameInput(page).fill('刷新后编辑')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect.poll(() => putBodies.length).toBe(3)
  expect(putBodies[2].version).toBe(2)
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
})

test('业务画布 P3：节点配置可选择主机/监控项/触发器且选项不展示内部 ID', async ({ page }) => {
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  const drawer = page.locator('.biz-drawer')
  await page.locator('.biz-node').nth(0).click()
  await expect(drawer.locator('.el-drawer__title')).toHaveText('节点配置')
  await expect(drawer).toContainText('网关连通性')
  await expect(drawer).toContainText('网关不可达')
  await expect(drawer).not.toContainText('1003')
  await expect(drawer).not.toContainText('9003')

  await page.getByRole('button', { name: '+ 节点' }).click()
  await expect(drawer.locator('.el-drawer__title')).toHaveText('节点配置')
  await drawer.locator('.el-form-item').filter({ hasText: /^主机/ }).locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: 'order-01' }).click()

  await drawer.locator('.el-form-item').filter({ hasText: /^监控项/ }).locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: '订单延迟' }).click()
  await drawer.locator('.el-drawer__header').click()
  await drawer.locator('.el-form-item').filter({ hasText: /^健康触发器/ }).locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: '订单延迟过高' }).click()
  await drawer.locator('.el-drawer__header').click()

  await expect(drawer).toContainText('订单延迟')
  await expect(drawer).toContainText('订单延迟过高')
  await expect(drawer).not.toContainText('1002')
  await expect(drawer).not.toContainText('9002')
  await expect(page.getByText('未保存', { exact: true })).toBeVisible()
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  await expect.poll(() => putBodies.length).toBeGreaterThan(0)
  const added = putBodies[0].nodes.find((n: any) => n.id <= 0)
  expect(added.host_id).toBe(102)
  expect(added.metrics).toEqual([{ itemid: '1002', key_: 'order.latency', name: '订单延迟', unit: 'ms' }])
  expect(added.triggers).toEqual([TRIGGER_ORDER])
  expect(added).not.toHaveProperty('node_type')
  expect(added).not.toHaveProperty('template_ids')
})

test('业务画布 P3：重复边在保存前被前端拦截', async ({ page }) => {
  let putCount = 0
  page.on('request', req => { if (req.method() === 'PUT') putCount += 1 })
  const dupDetail = { ...SAVE_DETAIL, edges: [...EDGES, { ...EDGES[0], id: 22 }] }
  await mockCustomApi(page, dupDetail)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await page.locator('.biz-node').nth(0).click()
  await nodeNameInput(page).fill('改个名')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('依赖关系重复：同一对节点之间只能有一条依赖边')).toBeVisible()
  expect(putCount).toBe(0)
})

test('业务画布 P3：非法监控项关联在保存前被前端拦截', async ({ page }) => {
  let putCount = 0
  page.on('request', req => { if (req.method() === 'PUT') putCount += 1 })
  const badLinkDetail = {
    ...SAVE_DETAIL,
    edges: [{ ...EDGES[0], item_links: [{ source_key: 'gateway.ping', target_key: 'order.missing' }] }],
  }
  await mockCustomApi(page, badLinkDetail)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await page.locator('.biz-node').nth(0).click()
  await nodeNameInput(page).fill('再改名')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('监控项级关联的目标监控项「所选监控项」不属于节点「订单服务」')).toBeVisible()
  expect(putCount).toBe(0)
})

test('业务画布 P3：节点未选择监控项或健康触发器时保存被拦截', async ({ page }) => {
  let putCount = 0
  page.on('request', req => { if (req.method() === 'PUT') putCount += 1 })
  const noMetrics = {
    ...SAVE_DETAIL,
    nodes: SAVE_DETAIL.nodes.map((n, i) => (i === 0 ? { ...n, metrics: [] } : n)),
  }
  await mockCustomApi(page, noMetrics)
  await login(page)
  await page.goto('/business/1')
  await page.locator('.biz-node').nth(0).click()
  await nodeNameInput(page).fill('网关2')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('节点「网关2」未选择监控项')).toBeVisible()
  expect(putCount).toBe(0)

  await page.goto('/business')
  const noTriggers = {
    ...SAVE_DETAIL,
    nodes: SAVE_DETAIL.nodes.map((n, i) => (i === 1 ? { ...n, triggers: [] } : n)),
  }
  await mockCustomApi(page, noTriggers)
  await page.goto('/business/1')
  await page.locator('.biz-node').nth(1).click()
  await nodeNameInput(page).fill('订单2')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('节点「订单2」未选择健康触发器')).toBeVisible()
  expect(putCount).toBe(0)
})

test('业务链列表：状态采集错误显示提示并可重试', async ({ page }) => {
  await mockCustomApi(page, DETAIL, { failListStatusOnce: true })
  await login(page)
  await page.goto('/business')

  const retry = page.locator('.status-retry')
  await expect(retry).toBeVisible()
  await expect(retry).toContainText('状态刷新失败，重试')
  await expect(retry).toHaveAttribute('title', 'Zabbix 采集失败：zabbix down')
  await retry.click()
  await expect(retry).toBeHidden()
  await expect(page.locator('.biz-canvas')).toHaveCount(0)
})

test('业务画布 P3：状态刷新失败显示局部错误并可重试', async ({ page }) => {
  await mockCustomApi(page, DETAIL, { failStatusOnce: true })
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  // 首屏定义的自动状态刷新失败后显示局部错误，可重试
  const retry = page.locator('.status-retry')
  await expect(retry).toBeVisible()
  await expect(retry).toContainText('状态刷新失败')
  await retry.click()
  await expect(retry).toBeHidden()
})

test('业务画布 P0：直链首屏先渲染定义，状态异步补齐且不拉列表', async ({ page }) => {
  let releaseStatus!: () => void
  const statusGate = new Promise<void>(resolve => { releaseStatus = resolve })
  const listRequests: string[] = []
  const detailRequests: string[] = []
  const statusRequests: string[] = []
  page.on('request', req => {
    if (req.method() !== 'GET') return
    const u = new URL(req.url())
    if (u.pathname === '/api/v1/business/chains') listRequests.push(req.url())
    if (u.pathname === '/api/v1/business/chains/1') detailRequests.push(req.url())
    if (u.pathname === '/api/v1/business/chains/1/status') statusRequests.push(req.url())
  })
  await mockCustomApi(page, DETAIL, { statusWait: { from: 1, promise: statusGate } })
  await login(page)
  listRequests.length = 0
  detailRequests.length = 0
  statusRequests.length = 0
  await page.goto('/business/1')

  // /status 挂起时画布已按定义渲染（unknown 状态）
  await expect(page.locator('.biz-canvas')).toBeVisible()
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(page.locator('.biz-edge-group')).toHaveCount(1)
  await expect(page.locator('.canvas-status')).toContainText('未知')
  await expect.poll(() => statusRequests.length).toBe(1)
  expect(listRequests).toHaveLength(0)
  expect(detailRequests).toHaveLength(1)
  expect(new URL(detailRequests[0]).searchParams.get('with_status')).toBe('false')

  // 放行状态后异步补齐节点与链路状态
  releaseStatus()
  await expect(page.locator('.canvas-status')).toContainText('健康')
  await expect(page.locator('.canvas-status')).toContainText('92 分')
})

test('业务画布 P0：保存不等待实时状态，PUT 带 with_status=false 并异步刷新', async ({ page }) => {
  let releaseStatus!: () => void
  const statusGate = new Promise<void>(resolve => { releaseStatus = resolve })
  const putUrls: string[] = []
  let statusRequests = 0
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putUrls.push(req.url())
    if (req.method() === 'GET' && new URL(req.url()).pathname === '/api/v1/business/chains/1/status') statusRequests++
  })
  await mockCustomApi(page, SAVE_DETAIL, { statusWait: { from: 2, promise: statusGate } })
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(page.locator('.canvas-status')).toContainText('健康')

  await page.locator('.biz-node').first().click()
  await nodeNameInput(page).fill('网关2')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect.poll(() => putUrls.length).toBe(1)
  expect(new URL(putUrls[0]).searchParams.get('with_status')).toBe('false')
  // 状态刷新仍挂起，保存流程已结束且保留旧状态
  await expect(page.getByText('已保存', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '保存', exact: true })).toBeDisabled()
  await expect.poll(() => statusRequests).toBe(2)
  await expect(page.locator('.canvas-status')).toContainText('健康')
  releaseStatus()
  await expect(page.locator('.canvas-status')).toContainText('健康')
  await expect(page.locator('.status-retry')).toBeHidden()
})

test('业务画布 P3：加载失败保留画布错误提示并可重试', async ({ page }) => {
  await mockCustomApi(page, DETAIL, { failLoadOnce: true })
  await login(page)
  await page.goto('/business/1')
  const panel = page.locator('.canvas-error-panel')
  await expect(panel).toBeVisible()
  await expect(panel).toContainText('加载业务链失败')
  await panel.getByRole('button', { name: '重试' }).click()
  await expect(panel).toBeHidden()
  await expect(page.locator('.biz-node')).toHaveCount(2)
})

test('业务画布 P2：自动布局/网格吸附/小地图/键盘可达性与减少动效', async ({ page }) => {
  await mockCustomApi(page, P1_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(4)
  const n1 = page.locator('.biz-node').nth(0)
  const n2 = page.locator('.biz-node').nth(1)
  const n3 = page.locator('.biz-node').nth(2)
  const n4 = page.locator('.biz-node').nth(3)

  // 自动分层布局：4 -> 1 -> 2 -> 3 从左到右分层
  await page.getByRole('button', { name: '整理布局' }).click()
  await expect(n4).toHaveAttribute('transform', /translate\(80, 80\)/)
  await expect(n1).toHaveAttribute('transform', /translate\(320, 80\)/)
  await expect(n2).toHaveAttribute('transform', /translate\(560, 80\)/)
  await expect(n3).toHaveAttribute('transform', /translate\(800, 80\)/)
  await page.keyboard.press('Control+z')
  await expect(n1).toHaveAttribute('transform', /translate\(80, 60\)/)

  // 网格显示开关
  const bg = page.locator('.canvas-bg')
  await expect(bg).toHaveAttribute('fill', 'url(#biz-grid)')
  const gridBtn = page.getByRole('button', { name: '网格' })
  await gridBtn.click()
  await expect(bg).toHaveAttribute('fill', 'none')
  await expect(gridBtn).toHaveAttribute('aria-pressed', 'false')
  await gridBtn.click()
  await expect(bg).toHaveAttribute('fill', 'url(#biz-grid)')

  // 关闭吸附后拖拽不取整，撤销恢复；再开启吸附拖拽落在网格
  const snapBtn = page.getByRole('button', { name: '吸附' })
  await snapBtn.click()
  await expect(snapBtn).toHaveAttribute('aria-pressed', 'false')
  let c1 = await center(n1)
  await page.mouse.move(c1.x, c1.y)
  await page.mouse.down()
  await page.mouse.move(c1.x + 43, c1.y + 26, { steps: 5 })
  await page.mouse.up()
  await expect(n1).toHaveAttribute('transform', /translate\(123, 86\)/)
  await page.keyboard.press('Control+z')
  await snapBtn.click()
  c1 = await center(n1)
  await page.mouse.move(c1.x, c1.y)
  await page.mouse.down()
  await page.mouse.move(c1.x + 43, c1.y + 26, { steps: 5 })
  await page.mouse.up()
  await expect(n1).toHaveAttribute('transform', /translate\(120, 80\)/)
  await page.keyboard.press('Control+z')
  await page.keyboard.press('Escape')
  await expect(page.locator('.biz-drawer:visible')).toHaveCount(0)

  // 小地图可见，点击后视口平移
  const minimap = page.locator('.canvas-minimap')
  await expect(minimap).toBeVisible()
  await expect(page.locator('.canvas-wrap')).not.toHaveClass(/has-drawer/)
  await minimap.scrollIntoViewIfNeeded()
  const world = page.locator('.canvas-world')
  const beforePan = await world.getAttribute('transform')
  const mb = await minimap.boundingBox()
  expect(mb).toBeTruthy()
  await page.mouse.click(mb!.x + mb!.width * 0.8, mb!.y + mb!.height * 0.8)
  await expect.poll(async () => world.getAttribute('transform')).not.toBe(beforePan)

  // 键盘可达性：节点/边可聚焦、ARIA 标注、Enter 打开配置
  await expect(n2).toHaveAttribute('tabindex', '0')
  await expect(n2).toHaveAttribute('role', 'button')
  await expect(n2).toHaveAttribute('aria-label', /订单服务/)
  const edgeGroup = page.locator('.biz-edge-group').first()
  await expect(edgeGroup).toHaveAttribute('tabindex', '0')
  await expect(edgeGroup).toHaveAttribute('aria-label', /依赖/)
  await edgeGroup.focus()
  await page.keyboard.press('Enter')
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('依赖边配置')
  await page.keyboard.press('Escape')
  await expect(page.locator('.biz-drawer:visible')).toHaveCount(0)
  await n2.focus()
  await page.keyboard.press('Enter')
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('节点配置')

  // 键盘替代手柄连线：当前节点（source）依赖选定目标
  await n1.click()
  await expect(page.locator('.link-quick')).toBeVisible()
  await page.locator('.link-quick .el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: '数据库节点' }).click()
  await page.getByRole('button', { name: '添加依赖' }).click()
  await expect(page.locator('.biz-edge-group')).toHaveCount(4)
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('依赖边配置')

  // prefers-reduced-motion 下关闭边流动动画
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect(page.locator('.edge-flow').first()).toHaveCSS('display', 'none')
})

test('业务画布：节点角点缩放、抽屉尺寸重置与持久化', async ({ page }) => {
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, SAVE_DETAIL)
  await login(page)
  await page.goto('/business/1')
  const node = page.locator('.biz-node').nth(0)
  const box = node.locator('.node-box')
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(box).toHaveAttribute('width', '160')
  await expect(box).toHaveAttribute('height', '64')

  await node.click()
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('节点配置')
  await expect(node.locator('.node-resize-handle')).toHaveCount(4)

  // 拖右下角缩放；松手后只生成一步历史，可撤销/重做
  const handle = node.locator('.node-resize-handle').nth(3)
  const hb = await handle.boundingBox()
  expect(hb).toBeTruthy()
  const hx = hb!.x + hb!.width / 2
  const hy = hb!.y + hb!.height / 2
  await page.mouse.move(hx, hy)
  await page.mouse.down()
  await page.mouse.move(hx + 80, hy + 48, { steps: 6 })
  await page.mouse.up()
  const resizedW = Number(await box.getAttribute('width'))
  const resizedH = Number(await box.getAttribute('height'))
  expect(resizedW).toBeGreaterThan(160)
  expect(resizedH).toBeGreaterThan(64)
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(page.locator('.biz-edge-group')).toHaveCount(1)

  await page.keyboard.press('Control+z')
  await expect(box).toHaveAttribute('width', '160')
  await expect(box).toHaveAttribute('height', '64')
  await page.keyboard.press('Control+Shift+z')
  await expect(box).toHaveAttribute('width', String(resizedW))
  await expect(box).toHaveAttribute('height', String(resizedH))

  // 抽屉精确输入与重置
  const size = page.locator('.biz-drawer .el-form-item').filter({ hasText: '尺寸' })
  const inputs = size.locator('input')
  await inputs.nth(0).fill('320')
  await inputs.nth(0).press('Tab')
  await inputs.nth(1).fill('180')
  await inputs.nth(1).press('Tab')
  await expect(box).toHaveAttribute('width', '320')
  await expect(box).toHaveAttribute('height', '180')
  await page.getByRole('button', { name: '重置', exact: true }).click()
  await expect(box).toHaveAttribute('width', '160')
  await expect(box).toHaveAttribute('height', '64')

  // 保存载荷携带尺寸，刷新后从已保存数据恢复
  await inputs.nth(0).fill('320')
  await inputs.nth(0).press('Tab')
  await inputs.nth(1).fill('180')
  await inputs.nth(1).press('Tab')
  await expect(box).toHaveAttribute('width', '320')
  await expect(box).toHaveAttribute('height', '180')
  await expect.poll(() => {
    const last = putBodies[putBodies.length - 1]
    const saved = (last?.nodes as any[] | undefined)?.find(n => n.id === 1)
    return saved ? `${saved.width}x${saved.height}` : ''
  }).toBe('320x180')
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  const savedNode = ((putBodies[putBodies.length - 1].nodes as any[]).find(n => n.id === 1))
  expect(savedNode.width).toBe(320)
  expect(savedNode.height).toBe(180)
  await page.reload()
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(page.locator('.biz-node').nth(0).locator('.node-box')).toHaveAttribute('width', '320')
  await expect(page.locator('.biz-node').nth(0).locator('.node-box')).toHaveAttribute('height', '180')
})

test('业务画布：节点框背景/边框色设置、重置、选中优先级与保存恢复', async ({ page }) => {
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, SAVE_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  const node = page.locator('.biz-node').nth(0)
  const box = node.locator('.node-box')
  const css = (prop: 'fill' | 'stroke') => box.evaluate((el, p) => getComputedStyle(el)[p], prop)
  const defaultFill = await css('fill')
  const defaultStroke = await css('stroke')
  await node.click()
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('节点配置')
  const selectedStroke = await css('stroke')
  expect(selectedStroke).not.toBe(defaultStroke)

  const setColor = async (index: number, hex: string) => {
    const picker = page.locator('.biz-drawer .node-style-row .el-color-picker').nth(index)
    await picker.locator('.el-color-picker__trigger').click()
    const panel = page.locator('.el-color-picker__panel:visible')
    await panel.locator('.el-color-picker-panel__footer input').fill(hex)
    await panel.getByRole('button', { name: '确定', exact: true }).click()
    await expect(panel).toBeHidden()
  }
  const closeDrawer = async () => {
    await page.locator('.biz-drawer .el-drawer__close-btn').click()
    await expect(page.locator('.biz-drawer:visible')).toHaveCount(0)
  }
  await setColor(0, '#fef3c7')
  await setColor(1, '#16a34a')
  await expect.poll(() => css('fill')).toBe('rgb(254, 243, 199)')
  // 选中态蓝色边框优先于自定义边框色
  await expect.poll(() => css('stroke')).toBe(selectedStroke)

  await closeDrawer()
  await expect.poll(() => css('fill')).toBe('rgb(254, 243, 199)')
  await expect.poll(() => css('stroke')).toBe('rgb(22, 163, 74)')

  // 分别恢复默认背景/边框
  await node.click()
  await page.getByRole('button', { name: '恢复背景', exact: true }).click()
  await page.getByRole('button', { name: '恢复边框', exact: true }).click()
  await closeDrawer()
  await expect.poll(() => css('fill')).toBe(defaultFill)
  await expect.poll(() => css('stroke')).toBe(defaultStroke)

  // 保存并刷新恢复
  await node.click()
  await setColor(0, '#fef3c7')
  await setColor(1, '#16a34a')
  await closeDrawer()
  await expect.poll(() => {
    const last = putBodies[putBodies.length - 1]
    const saved = (last?.nodes as any[] | undefined)?.find(n => n.id === 1)
    return saved?.style ? JSON.stringify(saved.style) : ''
  }).toBe(JSON.stringify({ fill: '#fef3c7', stroke: '#16a34a' }))
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  const savedNode = ((putBodies[putBodies.length - 1].nodes as any[]).find(n => n.id === 1))
  expect(savedNode.style).toEqual({ fill: '#fef3c7', stroke: '#16a34a' })

  await page.reload()
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect.poll(() => css('fill')).toBe('rgb(254, 243, 199)')
  await expect.poll(() => css('stroke')).toBe('rgb(22, 163, 74)')
})

test('业务画布：近距离节点自然曲线平滑无过冲', async ({ page }) => {
  const detail = {
    ...SAVE_DETAIL,
    nodes: SAVE_DETAIL.nodes.map((n, i) => ({ ...n, pos_x: i === 0 ? 120 : 300, pos_y: i === 0 ? 140 : 156 })),
    edges: SAVE_DETAIL.edges.map(e => ({ ...e, style: { shape: 'curve' } })),
  }
  await mockCustomApi(page, detail)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)
  const base = page.locator('.biz-edge')
  await expect(base).toHaveCount(1)
  const d = await base.getAttribute('d')
  expect(d).toBeTruthy()
  const nums = d!.match(/-?\d+(?:\.\d+)?/g)!.map(Number)
  expect(nums).toHaveLength(8)
  const [x1, y1, c1x, c1y, c2x, c2y, x2, y2] = nums
  expect(x1).toBeLessThan(x2)
  expect(c1x).toBeGreaterThanOrEqual(x1 - 0.01)
  expect(c1x).toBeLessThanOrEqual(x2 + 0.01)
  expect(c2x).toBeGreaterThanOrEqual(x1 - 0.01)
  expect(c2x).toBeLessThanOrEqual(x2 + 0.01)
  expect(c1x).toBeLessThanOrEqual(c2x + 0.01)
  expect(c1y).toBeCloseTo(y1, 1)
  expect(c2y).toBeCloseTo(y2, 1)
})

test('业务画布：边线型/点划线/彩虹样式保存恢复与流动动画', async ({ page }) => {
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  const detail = {
    ...SAVE_DETAIL,
    nodes: SAVE_DETAIL.nodes.map((n, i) => ({ ...n, pos_y: i === 0 ? 120 : 280 })),
    edges: SAVE_DETAIL.edges.map(e => ({ ...e })),
  }
  await mockCustomApi(page, detail)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)
  const base = page.locator('.biz-edge')
  const flow = page.locator('.edge-flow')
  await expect(base).toHaveCount(1)
  await expect(flow).toHaveCount(1)
  await expect(flow).toHaveCSS('animation-name', /^edge-flow/)
  await expect(flow).toHaveCSS('animation-duration', '1.8s')
  // 端点默认两端空心圆点（不带箭头 marker）
  await expect(page.locator('.edge-cap.hollow-circle')).toHaveCount(2)
  expect(await base.evaluate(el => el.hasAttribute('marker-start') || el.hasAttribute('marker-end'))).toBe(false)

  const openEdgeDrawer = async () => {
    const mid = await edgeMidpoint(page, page.locator('.edge-hit').first())
    await page.mouse.click(mid.x, mid.y)
    await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('依赖边配置')
  }
  await openEdgeDrawer()
  for (const label of ['正交折线', '圆角折线', '弧线']) {
    await expect(page.locator('.biz-drawer .el-radio').filter({ hasText: label })).toBeVisible()
  }

  const pickShape = async (label: string) => {
    await page.locator('.biz-drawer .el-radio').filter({ hasText: label }).click()
    const d = await base.getAttribute('d')
    expect(d).toBeTruthy()
    return d!
  }
  const orthoD = await pickShape('正交折线')
  expect(orthoD).toContain('L')
  expect(orthoD).not.toMatch(/[CQ]/)
  expect(orthoD.split('L')).toHaveLength(6)
  const roundedD = await pickShape('圆角折线')
  expect(roundedD).toContain('Q')
  expect(roundedD).toContain('L')
  const arcD = await pickShape('弧线')
  expect(arcD).toMatch(/^M .+ Q .+ .+$/)
  expect(arcD).not.toContain('L')
  const curveD = await pickShape('自然曲线')
  expect(curveD).toContain('C')
  const lineD = await pickShape('直线')
  expect(lineD).toMatch(/^M .+ L .+$/)

  // 最终保留圆角折线 + 点划线 + 彩虹
  await pickShape('圆角折线')
  await page.locator('.edge-style-row').filter({ hasText: '虚实' }).locator('.el-select').click()
  await page.locator('.el-select-dropdown__item:visible').filter({ hasText: '点划线' }).click()
  await page.locator('.edge-style-row').filter({ hasText: '彩虹' }).locator('.el-switch').click()
  // 选中态优先于彩虹/点划线
  await expect(page.locator('.edge-cap.active')).toHaveCount(2)
  expect(await base.getAttribute('style')).not.toContain('biz-edge-rainbow')

  await page.keyboard.press('Escape')
  await expect(page.locator('.biz-drawer:visible')).toHaveCount(0)
  await expect(base).toHaveAttribute('d', roundedD)
  await expect(page.locator('.edge-cap.active')).toHaveCount(0)
  const rainbowCapStroke = await page.locator('.edge-cap').first().evaluate(el => getComputedStyle(el).stroke)
  expect(rainbowCapStroke).toContain('biz-edge-rainbow-id-21')
  await expect(base).toHaveClass(/dash-flow/)
  await expect(base).toHaveCSS('animation-name', /^edge-dash-flow/)
  await expect(base).toHaveCSS('animation-duration', '1.2s')
  const dash = await base.evaluate(el => getComputedStyle(el).strokeDasharray)
  expect(dash).toContain('10px')
  expect(dash).toContain('2px')
  const gradient = page.locator('#biz-edge-rainbow-id-21')
  await expect(gradient).toHaveCount(1)
  await expect(gradient).toHaveAttribute('gradientUnits', 'userSpaceOnUse')
  await expect(gradient.locator('stop')).toHaveCount(5)
  const stopColors = await gradient.locator('stop').evaluateAll(els => els.map(el => getComputedStyle(el).stopColor))
  expect(stopColors.every(c => !!c && c !== 'none')).toBe(true)
  expect(new Set(stopColors).size).toBeGreaterThan(1)
  const stroke = await base.evaluate(el => getComputedStyle(el).stroke)
  expect(stroke).toContain('biz-edge-rainbow-id-21')
  await expect(flow).toHaveClass(/rainbow/)
  const flowStroke = await flow.evaluate(el => getComputedStyle(el).stroke)
  expect(flowStroke).toMatch(/rgba?\(255, 255, 255/)

  await expect.poll(() => {
    const last = putBodies[putBodies.length - 1]
    return last?.edges?.[0]?.style ? JSON.stringify(last.edges[0].style) : ''
  }).toBe(JSON.stringify({ shape: 'rounded', dash: 'dashdot', rainbow: true }))
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  expect(putBodies[putBodies.length - 1].edges[0].style).toEqual({
    shape: 'rounded', dash: 'dashdot', rainbow: true,
  })

  await page.reload()
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(base).toHaveAttribute('d', roundedD)
  const rainbowCapAfter = await page.locator('.edge-cap').first().evaluate(el => getComputedStyle(el).stroke)
  expect(rainbowCapAfter).toContain('biz-edge-rainbow-id-21')
  await expect(page.locator('#biz-edge-rainbow-id-21 stop')).toHaveCount(5)
  const dashAfter = await base.evaluate(el => getComputedStyle(el).strokeDasharray)
  expect(dashAfter).toContain('10px')
  await expect(page.locator('.edge-flow.rainbow')).toHaveCount(1)

  // 刷新后选中态仍覆盖彩虹：端点/描边回到蓝色
  await openEdgeDrawer()
  await expect(page.locator('.edge-cap.active')).toHaveCount(2)
  expect(await base.getAttribute('style')).not.toContain('biz-edge-rainbow')
  await page.keyboard.press('Escape')

  // 减少动态偏好同时停用流动层与虚线底边动画
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect(flow).toHaveCSS('display', 'none')
  await expect(base).toHaveCSS('animation-name', 'none')
})

test('业务画布：边端点默认两端空心圆点，可配置并保存恢复', async ({ page }) => {
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, SAVE_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  const base = page.locator('.biz-edge')
  await expect(page.locator('.edge-cap.hollow-circle')).toHaveCount(2)
  expect(await base.evaluate(el => el.hasAttribute('marker-start') || el.hasAttribute('marker-end'))).toBe(false)
  const hollow = await page.locator('.edge-cap.hollow-circle').first().evaluate(el => {
    const cs = getComputedStyle(el)
    return { fill: cs.fill, stroke: cs.stroke }
  })
  expect(hollow.fill).not.toBe('none')
  expect(hollow.stroke).not.toBe('none')
  expect(hollow.fill).not.toBe(hollow.stroke)

  const mid = await edgeMidpoint(page, page.locator('.edge-hit').first())
  await page.mouse.click(mid.x, mid.y)
  await expect(page.locator('.biz-drawer .el-drawer__title')).toHaveText('依赖边配置')

  const sourceRow = page.locator('.edge-style-row').filter({ hasText: '起点' })
  const targetRow = page.locator('.edge-style-row').filter({ hasText: '终点' })
  const pickEndpoint = async (row: Locator, label: string) => {
    await row.locator('.el-select').click()
    const controls = await row.locator('input[role="combobox"]').getAttribute('aria-controls')
    expect(controls).toBeTruthy()
    const listbox = page.locator(`#${controls}`)
    await expect(listbox).toBeVisible()
    await listbox.getByRole('option', { name: label, exact: true }).click()
    await expect(listbox).toBeHidden()
  }

  // 源端切为箭头：marker-start 生效；目标端仍为空心圆点
  await pickEndpoint(sourceRow, '箭头')
  await expect(base).toHaveAttribute('marker-start', 'url(#biz-arrow-active)')
  expect(await base.getAttribute('marker-end')).toBeNull()
  await expect(page.locator('.edge-cap.hollow-circle')).toHaveCount(1)

  // 目标端也切为箭头：两端箭头，不再渲染圆点
  await pickEndpoint(targetRow, '箭头')
  await expect(base).toHaveAttribute('marker-start', 'url(#biz-arrow-active)')
  await expect(base).toHaveAttribute('marker-end', 'url(#biz-arrow-active)')
  await expect(page.locator('.edge-cap')).toHaveCount(0)

  // 源端改为实心圆点：仅目标端保留箭头，便于保存恢复验证
  await pickEndpoint(sourceRow, '实心圆点')
  expect(await base.getAttribute('marker-start')).toBeNull()
  await expect(base).toHaveAttribute('marker-end', 'url(#biz-arrow-active)')
  await expect(page.locator('.edge-cap.solid-circle')).toHaveCount(1)

  // 点击抽屉标题移出 select 焦点，再按 Esc 关闭配置面板
  await page.locator('.biz-drawer .el-drawer__title').click()
  await page.keyboard.press('Escape')
  await expect(page.locator('.biz-drawer:visible')).toHaveCount(0)
  await expect(base).toHaveAttribute('marker-end', 'url(#biz-arrow)')

  await expect.poll(() => {
    const last = putBodies[putBodies.length - 1]
    return last?.edges?.[0]?.style ? JSON.stringify(last.edges[0].style) : ''
  }).toBe(JSON.stringify({ source_endpoint: 'solid-circle', target_endpoint: 'arrow' }))
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  expect(putBodies[putBodies.length - 1].edges[0].style).toEqual({
    source_endpoint: 'solid-circle',
    target_endpoint: 'arrow',
  })

  await page.reload()
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(page.locator('.edge-cap.solid-circle')).toHaveCount(1)
  await expect(page.locator('.edge-cap.hollow-circle')).toHaveCount(0)
  await expect(page.locator('.biz-edge')).toHaveAttribute('marker-end', 'url(#biz-arrow)')
  expect(await page.locator('.biz-edge').getAttribute('marker-start')).toBeNull()
})

test('业务画布：注释组件编辑/拖拽缩放/复制删除与保存恢复', async ({ page }) => {
  const putBodies: Record<string, any>[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && req.url().includes('/business/chains/1')) putBodies.push(req.postDataJSON())
  })
  await mockCustomApi(page, SAVE_DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  const drawer = page.locator('.biz-drawer')
  const note = page.locator('.biz-annotation.annotation-note')
  await page.getByRole('button', { name: '+注释', exact: true }).click()
  await expect(note).toHaveCount(1)
  await expect(drawer.locator('.el-drawer__title')).toHaveText('注释框设置')

  // 编辑标题/正文/颜色/对齐/字号
  const titleInput = drawer.locator('.el-form-item').filter({ hasText: '标题' }).locator('input')
  await titleInput.fill('发布窗口')
  const textArea = drawer.locator('.el-form-item').filter({ hasText: '文本内容' }).locator('textarea')
  await textArea.fill('仅工作日变更')
  await drawer.locator('.annotation-color-btn[title="黄色"]').click()
  await drawer.locator('.el-radio-button').filter({ hasText: '居中' }).click()
  const fontInput = drawer.locator('.el-form-item').filter({ hasText: '字号' }).locator('input')
  await fontInput.fill('18')
  await fontInput.press('Tab')
  await expect(note.locator('.annotation-title').first()).toHaveText('发布窗口')
  await expect(note.locator('.annotation-title').first()).toHaveAttribute('text-anchor', 'middle')
  await expect(note.locator('.annotation-body').first()).toHaveText('仅工作日变更')
  await expect(note.locator('.annotation-note-box')).toHaveAttribute('style', /--c-warning/)

  // 编辑后直接点击画布组件，键盘微调与撤销仍可用
  const beforeNudge = await note.getAttribute('transform')
  await note.click({ position: { x: 24, y: 20 } })
  await page.keyboard.press('ArrowRight')
  await expect.poll(() => note.getAttribute('transform')).not.toBe(beforeNudge)
  await page.keyboard.press('Control+z')
  await expect(note).toHaveAttribute('transform', beforeNudge!)

  // 其余三种装饰组件均可创建，且不影响节点/边数量
  await page.getByRole('button', { name: '+分组框', exact: true }).click()
  await expect(page.locator('.biz-annotation.annotation-frame')).toHaveCount(1)
  await expect(drawer.locator('.el-drawer__title')).toHaveText('分组框设置')
  await page.getByRole('button', { name: '+文本', exact: true }).click()
  await expect(page.locator('.biz-annotation.annotation-text')).toHaveCount(1)
  await expect(drawer.locator('.el-drawer__title')).toHaveText('文本标签设置')
  await page.getByRole('button', { name: '+分隔线', exact: true }).click()
  await expect(page.locator('.biz-annotation.annotation-divider')).toHaveCount(1)
  await expect(drawer.locator('.el-drawer__title')).toHaveText('分隔线设置')
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(page.locator('.biz-edge-group')).toHaveCount(1)
  await expect(page.locator('.minimap-annotation')).toHaveCount(4)

  // 适应画布后选中注释，拖拽移动并撤销
  await page.getByRole('button', { name: '适应', exact: true }).click()
  await note.click({ position: { x: 24, y: 20 } })
  await expect(drawer.locator('.el-drawer__title')).toHaveText('注释框设置')
  const beforeDrag = await note.getAttribute('transform')
  const nb = await note.boundingBox()
  expect(nb).toBeTruthy()
  await page.mouse.move(nb!.x + 28, nb!.y + 20)
  await page.mouse.down()
  await page.mouse.move(nb!.x + 68, nb!.y + 40, { steps: 5 })
  await page.mouse.up()
  const afterDrag = await note.getAttribute('transform')
  expect(afterDrag).not.toBe(beforeDrag)
  await page.keyboard.press('Control+z')
  await expect(note).toHaveAttribute('transform', beforeDrag!)

  // 拖右下角手柄缩放注释
  const noteBox = note.locator('.annotation-note-box')
  const beforeW = Number(await noteBox.getAttribute('width'))
  const beforeH = Number(await noteBox.getAttribute('height'))
  const handle = page.locator('.annotation-selection-overlay .annotation-resize-handle').nth(3)
  const hb = await handle.boundingBox()
  expect(hb).toBeTruthy()
  await page.mouse.move(hb!.x + hb!.width / 2, hb!.y + hb!.height / 2)
  await page.mouse.down()
  await page.mouse.move(hb!.x + hb!.width / 2 + 50, hb!.y + hb!.height / 2 + 30, { steps: 5 })
  await page.mouse.up()
  expect(Number(await noteBox.getAttribute('width'))).toBeGreaterThan(beforeW)
  expect(Number(await noteBox.getAttribute('height'))).toBeGreaterThan(beforeH)

  // 复制粘贴、删除与撤销
  await page.keyboard.press('Control+c')
  await page.keyboard.press('Control+v')
  await expect(note).toHaveCount(2)
  await page.keyboard.press('Delete')
  await expect(note).toHaveCount(1)
  await page.keyboard.press('Control+z')
  await expect(note).toHaveCount(2)
  await note.nth(1).click({ position: { x: 20, y: 20 } })
  await page.keyboard.press('Delete')
  await expect(note).toHaveCount(1)

  // 自动保存载荷包含四个装饰组件，节点与边保持不变
  await expect.poll(() => {
    const last = putBodies[putBodies.length - 1]
    const anns = (last?.annotations || []) as any[]
    const note = anns.find(a => a.type === 'note')
    return anns.length === 4 && note?.title === '发布窗口' && note?.text === '仅工作日变更'
      && note?.width > beforeW && note?.height > beforeH ? 'ok' : ''
  }).toBe('ok')
  await expect(page.getByText('未保存', { exact: true })).toBeHidden()
  const body = putBodies[putBodies.length - 1]
  const annotations = body.annotations as any[]
  expect(annotations).toHaveLength(4)
  expect(annotations.map(a => a.type).sort()).toEqual(['divider', 'frame', 'note', 'text'])
  const savedNote = annotations.find(a => a.type === 'note')
  expect(savedNote).toMatchObject({
    title: '发布窗口', text: '仅工作日变更', color: 'amber', align: 'center', font_size: 18,
  })
  expect(savedNote.width).toBeGreaterThan(beforeW)
  expect(savedNote.height).toBeGreaterThan(beforeH)
  expect(body.nodes).toHaveLength(2)
  expect(body.edges).toHaveLength(1)

  // 刷新后从已保存数据恢复装饰组件
  await page.reload()
  await expect(page.locator('.biz-annotation')).toHaveCount(4)
  await expect(page.locator('.biz-annotation.annotation-note .annotation-title').first()).toHaveText('发布窗口')
  await expect(page.locator('.biz-node')).toHaveCount(2)
  await expect(page.locator('.biz-edge-group')).toHaveCount(1)
})

test('业务画布：全屏编辑保留操作栏与抽屉，Esc 先收面板再退出', async ({ page }) => {
  await mockCustomApi(page, DETAIL)
  await login(page)
  await page.goto('/business/1')
  await expect(page.locator('.biz-node')).toHaveCount(2)

  const stage = page.locator('.canvas-stage')
  const wrap = page.locator('.canvas-wrap')
  const viewport = page.viewportSize()!
  const wrapBefore = await wrap.boundingBox()
  expect(wrapBefore).toBeTruthy()

  // 已选中节点时进入全屏：抽屉应随画布顶部重新定位，不遮挡页面操作栏
  await page.locator('.biz-node').first().click()
  await expect(page.locator('.biz-drawer')).toBeVisible()
  await page.getByRole('button', { name: '全屏编辑', exact: true }).click()
  await expect(stage).toHaveClass(/is-fullscreen/)
  await expect(page.locator('body')).toHaveClass(/canvas-fullscreen-active/)
  await expect(page.getByRole('button', { name: '退出全屏编辑', exact: true })).toBeVisible()
  await expect(page.locator('.canvas-stage .el-alert')).toHaveCount(0)

  const stageBox = await stage.boundingBox()
  expect(stageBox).toBeTruthy()
  expect(Math.abs(stageBox!.x)).toBeLessThan(1)
  expect(Math.abs(stageBox!.y)).toBeLessThan(1)
  expect(Math.abs(stageBox!.width - viewport.width)).toBeLessThan(1)
  expect(Math.abs(stageBox!.height - viewport.height)).toBeLessThan(1)

  const wrapAfter = await wrap.boundingBox()
  expect(wrapAfter!.height).toBeGreaterThan(wrapBefore!.height)

  // 页面操作栏持续可用，保存不被抽屉遮挡
  await expect(page.getByRole('button', { name: '+ 节点' })).toBeVisible()
  await expect(page.getByRole('button', { name: '刷新状态' })).toBeVisible()
  const saveBtn = page.getByRole('button', { name: '保存', exact: true })
  await expect(saveBtn).toBeVisible()
  const drawer = page.locator('.biz-drawer')
  await expect.poll(async () => {
    const db = await drawer.boundingBox()
    const wb = await wrap.boundingBox()
    return db && wb ? Math.abs(db.y - wb.y) < 1 : false
  }).toBe(true)
  const drawerBox = await drawer.boundingBox()
  const saveBox = await saveBtn.boundingBox()
  expect(drawerBox!.y + 1).toBeGreaterThanOrEqual(wrapAfter!.y)
  expect(saveBox!.y + saveBox!.height).toBeLessThanOrEqual(drawerBox!.y + 1)

  // 全屏内继续编辑并保存
  await nodeNameInput(page).fill('全屏编辑网关')
  await expect(saveBtn).toBeEnabled()
  await saveBtn.click()
  await expect(page.getByText('已保存', { exact: true })).toBeVisible()
  await expect.poll(async () => {
    const box = await wrap.boundingBox()
    return box ? Math.abs(box.y - drawerBox!.y) < 1 : false
  }).toBe(true)

  // 第一次 Esc 仅收起配置面板，仍保持全屏；第二次 Esc 退出全屏
  await page.keyboard.press('Escape')
  await expect(page.locator('.biz-drawer:visible')).toHaveCount(0)
  await expect(stage).toHaveClass(/is-fullscreen/)
  await page.keyboard.press('Escape')
  await expect(stage).not.toHaveClass(/is-fullscreen/)
  await expect(page.locator('body')).not.toHaveClass(/canvas-fullscreen-active/)
  await expect(page.getByRole('button', { name: '全屏编辑', exact: true })).toBeVisible()

  // 工具栏按钮可再次进入并退出全屏
  await page.getByRole('button', { name: '全屏编辑', exact: true }).click()
  await expect(stage).toHaveClass(/is-fullscreen/)
  await page.getByRole('button', { name: '退出全屏编辑', exact: true }).click()
  await expect(stage).not.toHaveClass(/is-fullscreen/)
})
