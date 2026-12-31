import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import ts from 'typescript'

async function loadTsModule(relPath) {
  if (typeof globalThis.Bun !== 'undefined') {
    return import(new URL(relPath, import.meta.url).href)
  }
  const source = fs.readFileSync(new URL(relPath, import.meta.url), 'utf8')
  const js = ts.transpile(source, { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext })
  return import('data:text/javascript;base64,' + Buffer.from(js).toString('base64'))
}

const navigation = await loadTsModule('../src/navigation.ts')
const layout = await loadTsModule('../src/world/data/worldLayout.ts')
const visits = await loadTsModule('../src/world/data/sceneVisits.ts')

const store = new Map()
globalThis.localStorage = {
  getItem: k => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: k => store.delete(k),
}

test('world 路由支持云海总览与子岛大陆深链', () => {
  const overworld = navigation.readRoute('#/world')
  assert.equal(overworld.section, 'world')
  assert.equal(overworld.params.get('island'), null)

  const continent = navigation.readRoute(navigation.routeHash('world', { island: 'wiki', workspace: 'ws_demo' }))
  assert.equal(continent.section, 'world')
  assert.equal(continent.params.get('island'), 'wiki')
  assert.equal(continent.params.get('workspace'), 'ws_demo')
})

test('交付会话时间线与 MCP 握手异常自愈提示准确生成', () => {
  const active = visits.buildSessionTimelineSteps({
    id: 'session_1',
    status: 'active',
    topic: 'auth-v2',
    intent: '统一登录鉴权链路',
    progress: '已完成 token 解析',
    next_step: '补充网关单测',
  })
  assert.equal(active.completedCount, 2)
  assert.equal(active.percent, 67)
  assert.equal(active.steps[0].title, '领受任务 · auth-v2')
  assert.equal(active.steps[2].state, 'running')
  assert.match(active.steps[2].summary, /补充网关单测/)

  const closed = visits.buildSessionTimelineSteps({
    id: 'session_2',
    status: 'closed',
    intent: '修复缓存雪崩',
    outcome: '全量压测通过',
    follow_up: '观察线上命中率',
  })
  assert.equal(closed.completedCount, 3)
  assert.equal(closed.percent, 100)
  assert.match(closed.steps[2].summary, /全量压测通过/)
  assert.match(closed.steps[2].summary, /观察线上命中率/)

  assert.equal(visits.diagnoseTransportErrors([{ id: '1', tool: 'mcp.transport', client: 'unknown', actor: 'u', status: 'rejected', started_at: '' }]), null)
  const hint = visits.diagnoseTransportErrors([
    { id: '1', tool: 'mcp.transport', client: 'unknown', actor: 'u', status: 'rejected', error_code: 'MCP_HTTP_ERROR', started_at: '' },
    { id: '2', tool: 'mcp.transport', client: 'unknown', actor: 'u', status: 'rejected', error_code: 'MCP_HTTP_ERROR', started_at: '' },
  ])
  assert.ok(hint)
  assert.equal(hint.count, 2)
  assert.match(hint.message, /\/mcp/)

  const notFoundHint = visits.diagnoseTransportErrors([
    { id: '1', tool: 'mcp.transport', client: 'unknown', actor: 'u', status: 'rejected', http_status: 404, error_code: 'SESSION_OR_PATH_NOT_FOUND', started_at: '' },
    { id: '2', tool: 'mcp.transport', client: 'unknown', actor: 'u', status: 'rejected', http_status: 404, error_code: 'SESSION_OR_PATH_NOT_FOUND', started_at: '' },
  ])
  assert.match(notFoundHint.message, /HTTP 404/)
  assert.match(notFoundHint.message, /mcp-session-id/)

  const forbiddenHint = visits.diagnoseTransportErrors([
    { id: '1', tool: 'mcp.transport', client: 'unknown', actor: 'u', status: 'rejected', http_status: 403, error_code: 'REQUEST_REJECTED', started_at: '' },
    { id: '2', tool: 'mcp.transport', client: 'unknown', actor: 'u', status: 'rejected', http_status: 403, error_code: 'REQUEST_REJECTED', started_at: '' },
  ])
  assert.match(forbiddenHint.message, /HTTP 403/)
  assert.match(forbiddenHint.message, /Host \/ Origin/)
})

test('浮空群岛布局在无项目与多项目场景下均生成有效坐标与运行态', () => {
  const empty = layout.buildOverworldIslands([])
  assert.equal(empty.length, 5)
  assert.equal(empty[0].id, 'personal')
  assert.equal(empty[4].id, 'project:__empty__')

  const workspaces = [
    {
      workspace_id: 'ws_order',
      name: 'Order Cloud',
      root: '/repo/order',
      status: 'active',
      revision: 1,
      index_status: 'ready',
      services: [
        { service_id: 's1', name: 'order-api', path: 'order-api', type: 'spring' },
        { service_id: 's2', name: 'order-worker', path: 'order-worker', type: 'spring' },
      ],
    },
    {
      workspace_id: 'ws_pay',
      name: 'Payment Core',
      root: '/repo/pay',
      status: 'active',
      revision: 1,
      index_status: 'stale',
      services: [{ service_id: 'p1', name: 'pay-svc', path: 'pay-svc', type: 'spring' }],
    },
  ]
  const populated = layout.buildOverworldIslands(
    workspaces,
    new Set(['ws_pay']),
    { ws_order: { wikiCount: 8, memoryCount: 15, pendingCount: 2 } }
  )
  const personalIsland = populated.find(i => i.id === 'personal')
  const orderIsland = populated.find(i => i.id === 'project:ws_order')
  const payIsland = populated.find(i => i.id === 'project:ws_pay')
  assert.equal(personalIsland.badgeCount, 2)
  assert.ok(orderIsland)
  assert.equal(orderIsland.serviceCount, 2)
  assert.equal(orderIsland.status, 'ready')
  assert.equal(orderIsland.prosperity, 3)
  assert.ok(payIsland)
  assert.equal(payIsland.status, 'running')
})

test('子岛大陆生成器为各类浮岛生成对应的 2D 业务抽屉映射', () => {
  const islands = layout.buildOverworldIslands([
    {
      workspace_id: 'ws_order',
      name: 'Order Cloud',
      root: '/repo/order',
      status: 'active',
      revision: 1,
      services: [{ service_id: 's1', name: 'order-api', path: 'order-api', type: 'spring' }],
    },
  ])

  const wikiBuildings = layout.buildContinentBuildings(islands.find(i => i.id === 'wiki'), 'ws_order')
  assert.ok(wikiBuildings.some(b => b.drawer.section === 'wiki'))
  assert.ok(wikiBuildings.some(b => b.drawer.section === 'memory'))
  assert.ok(wikiBuildings.some(b => b.drawer.section === 'wiki-sources'))

  const projBuildings = layout.buildContinentBuildings(islands.find(i => i.id === 'project:ws_order'), 'ws_order')
  assert.ok(projBuildings.some(b => b.drawer.section === 'projects'))
  assert.ok(projBuildings.some(b => b.name === 'order-api'))
})

test('场景来访 Agent 匹配与聚合准确区分项目、工具与状态', () => {
  const traces = [
    { id: 't1', tool: 'mc_lookup', client: 'Codex', actor: 'local', workspace_id: 'ws_order', status: 'succeeded', started_at: '2026-12-28T12:00:00Z', duration_ms: 42 },
    { id: 't2', tool: 'mc_analyze', client: 'Codex', actor: 'local', workspace_id: 'ws_order', status: 'failed', started_at: '2026-12-28T12:02:00Z', duration_ms: 120 },
    { id: 't3', tool: 'assistant_todo', client: 'Claude', actor: 'cred_1', status: 'succeeded', started_at: '2026-12-28T12:03:00Z', duration_ms: 18, caller: { identity_assurance: 'credential' } },
    { id: 't4', tool: 'assistant_skill', client: 'Cursor', actor: 'local', status: 'succeeded', started_at: '2026-12-28T11:50:00Z', duration_ms: 12 },
  ]

  const orderHits = traces.filter(t => visits.matchTraceToScene(t, { islandKind: 'project', workspace: 'ws_order' }))
  assert.deepEqual(orderHits.map(t => t.id), ['t1', 't2'])

  const personalHits = traces.filter(t => visits.matchTraceToScene(t, { section: 'personal', personalView: 'today' }))
  assert.deepEqual(personalHits.map(t => t.id), ['t3'])

  const skillHits = traces.filter(t => visits.matchTraceToScene(t, { islandKind: 'skills' }))
  assert.deepEqual(skillHits.map(t => t.id), ['t4'])

  const transportRow = { id: 't5', tool: 'mcp.transport', client: 'unknown', actor: 'unverified', status: 'rejected', started_at: '2026-12-28T12:04:00Z' }
  assert.equal(visits.matchTraceToScene(transportRow, { islandKind: 'project' }), false)
  assert.equal(visits.matchTraceToScene(transportRow, { section: 'projects' }), false)
  assert.equal(visits.matchTraceToScene(transportRow, { islandKind: 'system' }), true)

  assert.equal(visits.friendlyToolName('mcp.transport'), 'MCP 连接握手 / 传输')

  const summary = visits.summarizeAgentVisits(orderHits)
  assert.equal(summary.length, 1)
  assert.equal(summary[0].client, 'Codex')
  assert.equal(summary[0].count, 2)
  assert.equal(summary[0].failedCount, 1)
  assert.equal(summary[0].lastStatus, 'failed')
  assert.equal(visits.friendlyToolName('mc_lookup'), '查询代码与知识')
  assert.equal(visits.formatRelativeTime('2026-12-28T12:00:00Z', Date.parse('2026-12-28T12:03:00Z')), '3 分钟前')
})
