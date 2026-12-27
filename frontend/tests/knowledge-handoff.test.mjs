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
