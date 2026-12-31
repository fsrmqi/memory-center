import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { createServer } from 'vite'
import { h } from 'vue'
import { renderToString } from 'vue/server-renderer'

let server
before(async () => {
  server = await createServer({
    server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true },
  })
})
after(async () => { await server?.close() })

async function render(name, props) {
  const { default: component } = await server.ssrLoadModule('/src/components/' + name + '.vue')
  return renderToString(h(component, props))
}

test('反例可复核，来源变更后不提供直接恢复操作', async () => {
  const props = {
    item: {id:'test', revision:3, validity:'needs_review', reusable:false,
      evidence:{changed:false, root_count:1, warnings:[]},
      last_feedback:{outcome:'counterexample',note:'遇到 <script> 字符'}},
    alternatives:[],
  }
  const report = await render('CandidateStatus', props)
  assert.match(report, /待复核 · 暂停复用/)
  assert.match(report, /复核通过，恢复使用/)
  assert.match(report, /发现反例 遇到 &lt;script&gt; 字符/)
  props.item.evidence.changed = true
  assert.doesNotMatch(await render('CandidateStatus', props), /复核通过，恢复使用/)
  props.item.validity = 'withdrawn'
  const withdrawn = await render('CandidateStatus', props)
  assert.match(withdrawn, /已撤回/)
  assert.doesNotMatch(withdrawn, /保存反馈/)
})

test('个人模式不加载已停用的对话模型', async t => {
  globalThis.location=new URL('http://localhost/')
  t.after(()=>{delete globalThis.location})
  const {personalOnly} = await server.ssrLoadModule('/src/api.ts')
  personalOnly.value = true
  const panel = await render('Settings', {section:'models',workspaces:[]})
  assert.doesNotMatch(panel, /普通模型 · 智能整理/)
  personalOnly.value = false
  assert.match(await render('Settings', {section:'models',workspaces:[]}), /普通模型 · 智能整理/)
})

test('统一搜索保留待办、项目不可用状态和游标，不把部分结果当成空库', async t => {
  const {unifiedSearch} = await server.ssrLoadModule('/src/unifiedSearch.ts')
  const original = globalThis.fetch
  t.after(()=>{globalThis.fetch=original})
  globalThis.fetch = async (url, init) => {
    assert.equal(url, '/api/v1/personal/search')
    const body=JSON.parse(init.body)
    assert.deepEqual(body.sources,['record','todo','review','personal_knowledge','wiki','project'])
    assert.equal(body.workspace_id,'ws_test')
    assert.equal(body.per_source,8)
    return Response.json({items:[{source_kind:'todo',id:'t',title:'核对结果',state:'done'}],
      sources:{todo:'partial',project:'unavailable'},next_cursor:'next'})
  }
  const {groups,cursor}=await unifiedSearch('核对','ws_test')
  assert.equal(cursor,'next')
  assert.equal(groups[0].hits[0].location,'已完成')
  assert.ok(groups[1].error)
})

test('速记重试使用原标识，撤销按原记录的修订号归档', async t => {
  const {quickCaptureNote}=await server.ssrLoadModule('/src/world/data/worldStore.ts')
  const {failure,undoAction,clearFeedback}=await server.ssrLoadModule('/src/api.ts')
  const original=globalThis.fetch
  t.after(()=>{globalThis.fetch=original;clearFeedback()})
  const calls=[]
  globalThis.fetch=async (_url,init)=>{
    calls.push(JSON.parse(init.body))
    if(calls.length===1)throw new TypeError('network')
    return Response.json({id:'r1',revision:3})
  }
  assert.equal(await quickCaptureNote('速记','draft-1'),false)
  assert.match(failure.value,/无法连接服务/)
  assert.equal(await quickCaptureNote('速记','draft-1'),true)
  assert.deepEqual(calls[0],calls[1])
  await undoAction.value.run()
  assert.deepEqual(calls[2],{action:'archive',record_id:'r1',revision:3})
})

test('九个活跃项目只请求一次概览，暂停项目不参与',async t=>{
  const world=await server.ssrLoadModule('/src/world/data/worldStore.ts')
  const original=globalThis.fetch
  t.after(()=>{globalThis.fetch=original;world.resetWorldEcosystem()})
  let count=0
  const workspaces=Array.from({length:10},(_,i)=>({workspace_id:'ws_'+i,status:i===9?'paused':'active'}))
  globalThis.fetch=async (url,init)=>{
    assert.equal(url,'/api/v1/overview')
    assert.deepEqual(JSON.parse(init.body).workspace_ids,workspaces.slice(0,9).map(w=>w.workspace_id))
    count++
    return Response.json({jobs:['ws_8'],traces:[{workspace_id:'ws_8',tool:'mc_start'}],
      projects:{ws_8:{memoryCount:2,wikiCount:3,pendingCount:1,letters:[{id:'r',content:'第九个项目'}]}}})
  }
  await world.refreshWorldEcosystem(workspaces)
  assert.equal(count,1)
  assert.equal(world.pendingLetters.value[0].title,'第九个项目')
  assert.equal(world.vitalityByWorkspace.value.ws_8.recentTraceCount,1)
})

test('寻脉在两种视图共用来源定位，保留同名项目结果的文件位置和完整片段', async t => {
  const { unifiedSearch, readSearchHit, searchDestination } = await server.ssrLoadModule('/src/unifiedSearch.ts')
  const content = 'a'.repeat(350) + ' end'
  const requests = []
  const originalFetch = globalThis.fetch
  t.after(() => { globalThis.fetch = originalFetch })
  globalThis.fetch = async (url, options) => {
    const body = JSON.parse(options.body)
    requests.push({url, body})
    if (url.endsWith('/assistant_knowledge')) return Response.json({content:'Wiki 正文'})
    return Response.json({sources:{project:'top_k',wiki:'top_k'},items:[
      {source_kind:'project',id:'chunk1',workspace_id:'ws_demo',title:'Demo.java',line:1,excerpt:'first'},
      {source_kind:'project',id:'chunk2',workspace_id:'ws_demo',title:'Demo.java',line:42,excerpt:content},
      {source_kind:'wiki',id:'guide.md',title:'指南',excerpt:'摘要'},
    ]})
  }
  const {groups} = await unifiedSearch('demo','ws_demo','',true)
  const [,second] = groups[0].hits
  assert.equal(requests[0].body.full_text,true)
  assert.equal(await readSearchHit(second),content)
  assert.equal(searchDestination(second,'another').workspace,'ws_demo')
  assert.match(second.location,/第 42 行/)
  assert.equal(requests.length,1)
  assert.equal(await readSearchHit(groups[1].hits[0]),'Wiki 正文')
  assert.deepEqual(requests[1].body.parameters,{action:'read',path:'guide.md'})
  for (const [source,view] of Object.entries({review:'reviews',todo:'today',record:'records',personal_knowledge:'candidates'})) {
    assert.equal(searchDestination({source},'').personalView,view)
  }
})

test('主题模式默认跟随系统并实时响应 prefers-color-scheme 变化', async t => {
  const listeners = new Set()
  const mq = {
    matches: true,
    addEventListener: (_type, cb) => listeners.add(cb),
    removeEventListener: (_type, cb) => listeners.delete(cb),
  }
  const store = new Map()
  const attrs = new Map()
  const prevWindow = globalThis.window
  const prevDocument = globalThis.document
  const prevStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: {
      getItem: k => store.get(k) ?? null,
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: k => store.delete(k),
    },
  })
  globalThis.window = { matchMedia: () => mq }
  globalThis.document = {
    documentElement: { dataset: {}, style: {} },
    head: { appendChild() {} },
    querySelectorAll: () => [{ setAttribute: (k, v) => attrs.set(k, v), removeAttribute: k => attrs.delete(k) }],
    createElement: () => ({ setAttribute() {}, name: '', content: '' }),
  }
  t.after(() => {
    globalThis.window = prevWindow
    globalThis.document = prevDocument
    if (prevStorage) Object.defineProperty(globalThis, 'localStorage', prevStorage)
    else delete globalThis.localStorage
  })

  const theme = await server.ssrLoadModule('/src/world/themeMode.ts')
  assert.equal(theme.themePreference.value, 'system')
  assert.equal(theme.astralMode.value, true)
  assert.equal(globalThis.document.documentElement.dataset.mcTheme, 'astral')
  assert.equal(globalThis.document.documentElement.dataset.mcThemeMode, 'system')
  assert.equal(attrs.get('content'), '#08101b')

  mq.matches = false
  for (const cb of listeners) cb({ matches: false })
  await Promise.resolve()
  assert.equal(theme.astralMode.value, false)
  assert.equal(globalThis.document.documentElement.dataset.mcTheme, 'celadon')
  assert.equal(attrs.get('content'), '#efe8d5')

  theme.setThemePreference('dark')
  await Promise.resolve()
  assert.equal(theme.astralMode.value, true)
  assert.equal(store.get('mc.theme.preference.v1'), 'dark')
  assert.equal(globalThis.document.documentElement.dataset.mcThemeMode, 'dark')

  theme.cycleThemePreference()
  assert.equal(theme.themePreference.value, 'system')
  assert.equal(theme.astralMode.value, false)
})
