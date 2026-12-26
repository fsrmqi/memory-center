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
const registry = await loadTsModule('../src/world/biomes/registry.ts')
const layout = await loadTsModule('../src/world/data/worldLayout.ts')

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

test('Biome 主题注册表完整且支持按岛屿持久化自定义风格', () => {
  assert.equal(registry.BIOME_LIST.length, 5)
  assert.equal(registry.resolveIslandBiome('project:ws_1', 'cyber-metropolis'), 'cyber-metropolis')

  assert.equal(registry.saveCustomBiome('project:ws_1', 'qingming-scroll'), true)
  assert.equal(registry.resolveIslandBiome('project:ws_1', 'cyber-metropolis'), 'qingming-scroll')

  store.set(registry.BIOME_STORAGE_KEY, '{"project:ws_1":"not-a-biome"}')
  assert.equal(registry.resolveIslandBiome('project:ws_1', 'cyber-metropolis'), 'cyber-metropolis')
})

test('浮空群岛布局在无项目与多项目场景下均生成有效坐标与运行态', () => {
  const empty = layout.buildOverworldIslands([])
  assert.equal(empty.length, 5)
  assert.equal(empty[0].id, 'personal')
  assert.equal(empty[1].defaultBiome, 'qingming-scroll')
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
