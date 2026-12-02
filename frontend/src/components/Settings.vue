<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { confirmAction } from '../confirmation'
import { action, api, type Workspace, type Item } from '../api'

import Pagination from './Pagination.vue'
import { usePagination } from '../pagination'
const serverOrigin = location.origin
const localHttp = JSON.stringify({ mcpServers: { 'memory-center': { url: serverOrigin + '/mcp' } } }, null, 2)
const localStdio = JSON.stringify({ mcpServers: { 'memory-center': { command: 'memory-center-mcp', env: { MEMORY_CENTER_URL: serverOrigin + '/mcp' } } } }, null, 2)

const props = defineProps<{ section: 'models' | 'credentials'; workspaces: Workspace[]; local?: boolean }>()

const settings = ref({ url: '', model: '', protocol: 'ollama', dimensions: 1024 })
const rerank = ref({enabled:false,url:'',model:''})
async function saveRerank(){await action(async()=>{await api('/rerank-model','PUT',rerank.value)},'重排设置已保存')}
const chat = ref({url:'',model:'',protocol:'ollama',max_tokens:4096})
const jobSettings = ref({max_projects:1,max_queued:0,max_file_workers:0})
const backend = ref('')
const runtime = ref<any>(null)
const items = ref<Item[]>([])
const pager=usePagination(()=>items.value)
const selected = ref<string[]>([])
const name = ref('')
const writable = ref(false)
const personal = ref<''|'read'|'write'>('')
const issued = ref<any>(null)
const busy = ref(false)
const hostNames = {magpie:'Magpie',codex:'Codex',claude:'Claude Code',stdio:'stdio'}
type ConnectionHost = keyof typeof hostNames
const host = ref<ConnectionHost|''>('')
try {
  const saved = localStorage.getItem('mc:agent:client')
  if (saved && Object.hasOwn(hostNames,saved)) host.value=saved as ConnectionHost
} catch { /* The selector still works when browser storage is unavailable. */ }
watch(host, value=>{
  try { localStorage.setItem('mc:agent:client',value) } catch { /* Optional preference. */ }
  checked.value=undefined
  void testConnection()
})
const checking = ref(false)
let checkSequence = 0
const checked = ref<{ready:boolean; observed:boolean; traceAvailable:boolean}>()
const connectionText = computed(()=>{
  const endpoint = serverOrigin + '/mcp'
  if (!host.value) return ''
  if (host.value==='magpie') return endpoint
  if (host.value==='codex') return '[mcp_servers.memory-center]\nurl = ' + JSON.stringify(endpoint)
  if (host.value==='stdio') return localStdio
  return localHttp
})
async function testConnection() {
  const currentRequest = ++checkSequence
  const selectedHost = host.value
  checking.value=true
  try {
    const service = await api('/service/status')
    let observed=false, traceAvailable=false
    try {
      const rows = await api('/call-traces?status=succeeded&page_size=20&start='+encodeURIComponent(new Date(Date.now()-86400000).toISOString()))
      const matches:Record<string,RegExp> = {magpie:/magpie/i,codex:/codex/i,claude:/claude/i}
      observed = Boolean(matches[selectedHost] && rows.items.some((row:Item)=>matches[selectedHost].test(row.client)))
      traceAvailable=true
    } catch { /* 探测服务可达时，诊断权限不影响服务状态。 */ }
    if (currentRequest===checkSequence) checked.value={ready:service.ready,observed,traceAvailable}
  } catch {
    if (currentRequest===checkSequence) checked.value={ready:false,observed:false,traceAvailable:false}
  } finally {
    if (currentRequest===checkSequence) checking.value=false
  }
}
function copyConnection() {
  return action(async()=>{
    if (!navigator.clipboard) throw new Error('此浏览器暂不可自动复制，可以从配置框手动复制。')
    await navigator.clipboard.writeText(connectionText.value)
  },'已复制连接配置')
}

onMounted(() => action(async () => {
  if (props.section==='credentials') {
    if (!props.local) items.value=(await api('/credentials')).items
    else await testConnection()
    return
  }
  const [value,r,c,j] = await Promise.all([api('/models'),api('/rerank-model'),api('/chat-model'),api('/job-settings')])
  backend.value=value.backend
  if(r.items[0])rerank.value={enabled:r.items[0].enabled,url:r.items[0].url,model:r.items[0].model}
  if(c.items[0])chat.value={url:c.items[0].url,model:c.items[0].model,protocol:c.items[0].protocol,max_tokens:c.items[0].max_tokens}
  jobSettings.value={max_projects:j.max_projects,max_queued:j.max_queued,max_file_workers:j.max_file_workers??0}
  if(value.items[0]){
    const m=value.items[0]
    settings.value={url:m.url,model:m.model,protocol:m.protocol,dimensions:m.dimensions}
  }
  try{runtime.value=await api('/service/status')}catch{runtime.value=null}
}, ''))

async function save() { await action(async () => { await api('/models', 'PUT', settings.value) }, '模型已保存，已有项目需重新索引') }
async function test() { busy.value = true; await action(async () => { await api('/models/test', 'POST', settings.value) }, '模型连接与向量维度验证通过'); busy.value = false }
async function saveChat(){await action(async()=>{await api('/chat-model','PUT',chat.value)},'普通模型已保存，无需重新索引')}
async function testChat(){busy.value=true;await action(async()=>{await api('/chat-model/test','POST',chat.value)},'普通模型连接验证通过');busy.value=false}
async function saveJobs(){await action(async()=>{await api('/job-settings','PUT',jobSettings.value)},'并发设置已生效；已有任务继续执行')}
async function issue() { await action(async () => { issued.value = await api('/credentials', 'POST', { name: name.value, workspace_ids: selected.value, writable: writable.value, personal: personal.value }); items.value = (await api('/credentials')).items }, '凭据已创建，请保存一次性令牌') }
async function revoke(item: Item) { if(!await confirmAction(`使用“${item.name}”凭据的客户端将无法继续访问，重新连接需要创建新凭据。`,'撤销凭据',{title:'撤销这个连接凭据？',cancel:'保留凭据',destructive:true}))return; await action(async () => { await api('/credentials/' + item.id, 'DELETE'); items.value = (await api('/credentials')).items }, '凭据已撤销') }
function connection() { return JSON.stringify({ mcpServers: { 'memory-center': { url: serverOrigin + '/mcp', headers: { Authorization: 'Bearer ' + issued.value.token } } } }, null, 2) }
</script>

<template>
  <template v-if="section === 'models'">
    <div class="page-title">
      <div>
        <h1>模型设置</h1>
        <p>分别配置检索向量模型与用于整理 Wiki、记忆的普通模型。</p>
      </div>
      <span class="state">{{ backend === 'postgresql' ? 'PostgreSQL + pgvector' : 'SQLite 轻量存储' }}</span>
    </div>

    <section class="form-panel">
      <form @submit.prevent="save">
        <h2>向量模型</h2>
        <label>嵌入协议
          <select v-model="settings.protocol">
            <option value="ollama">Ollama</option>
            <option value="openai">OpenAI-compatible</option>
          </select>
        </label>
        <label>服务地址<input v-model="settings.url" placeholder="例如 http://host.docker.internal:11434"></label>
        <label>模型名称<input v-model="settings.model" placeholder="填写已安装模型的名称"></label>
        <details><summary>高级参数</summary><label>向量维度<input type="number" v-model.number="settings.dimensions" min="1" max="4096"></label></details>
        <p class="muted">不填写模型时只启用关键词与代码事实检索。模型需预先安装；远程模型会接收待嵌入文本。密钥由服务环境变量 MEMORY_CENTER_MODEL_API_KEY 提供，不在页面保存。</p>
        <div class="actions">
          <button type="button" @click="test" :disabled="busy">{{ busy ? '正在验证…' : '验证连接' }}</button>
          <button class="primary">保存模型</button>
        </div>
      </form>
    </section>

    <section class="form-panel"><form @submit.prevent="saveChat"><h2>普通模型 · 智能整理</h2>
      <label>模型协议<select v-model="chat.protocol"><option value="ollama">Ollama</option><option value="openai">OpenAI-compatible</option></select></label>
      <label>服务地址<input v-model="chat.url" placeholder="Ollama 根地址，或 OpenAI-compatible 的 /v1 地址"></label>
      <label>模型名称<input v-model="chat.model" placeholder="填写可用于对话的模型名称"></label>
      <details><summary>高级参数</summary><label>最大输出 Token<input type="number" v-model.number="chat.max_tokens" min="256" max="32768"></label></details>
      <p class="muted">用于整理已保存的 Wiki 和记忆；结果先预览，再确认保存。远程模型会收到你选中的正文。密钥通过服务环境变量 MEMORY_CENTER_CHAT_API_KEY 提供。</p>
      <div class="actions"><button type="button" @click="testChat" :disabled="busy">{{busy?'正在验证…':'验证普通模型'}}</button><button class="primary" :disabled="busy">保存普通模型</button></div>
    </form></section>
    <details class="form-panel"><summary>检索排序设置</summary><form @submit.prevent="saveRerank"><label class="check"><input type="checkbox" v-model="rerank.enabled">启用重排</label><label>服务地址<input v-model="rerank.url" placeholder="提供 /rerank 的服务根地址"></label><label>重排模型<input v-model="rerank.model"></label><p class="muted">对已授权的召回候选重排；失败会注明降级并保留原排序。密钥由 MEMORY_CENTER_RERANK_API_KEY 提供。</p><button class="primary">保存重排配置</button></form></details>
    <details class="form-panel"><summary>后台任务性能设置</summary><form @submit.prevent="saveJobs">
      <label>同时索引的项目数<input type="number" v-model.number="jobSettings.max_projects" min="1" max="64"></label>
      <label>排队任务上限<input type="number" v-model.number="jobSettings.max_queued" min="0" max="100000"></label>
      <label>每项目解析进程数<input type="number" v-model.number="jobSettings.max_file_workers" min="0" max="64"></label>
      <p class="muted">默认按运行环境 CPU 自动选择项目并发，排队上限 0 表示不限。每项目解析进程数 0 表示按配置的并发项目数预留同一份 CPU 预算（项目进程本身占一个槽位），填正数作为每项目上限，实际分配仍受全局 CPU 预算约束。降低并发不终止现有任务，新任务按新配置调度。</p>
      <button class="primary">保存并发设置</button>
    </form></details>
    <details class="form-panel" v-if="runtime">
      <summary>运行环境详情</summary>
      <p class="muted">版本 {{ runtime.version }}（{{ runtime.stage === 'stable' ? '正式版' : '开发测试版' }}）。同一数据目录同时只允许一个服务实例，重复启动会在就绪前被拒绝。</p>
      <p class="muted">存储后端：{{ runtime.storage.backend === 'postgresql' ? 'PostgreSQL + pgvector' : 'SQLite 轻量模式' }}。{{ runtime.storage.note }}</p>
      <p class="muted">索引软上限：文件 {{ runtime.index_limits.max_files || '不限' }} 个 / 累计 {{ runtime.index_limits.max_total_mib || '不限' }} MiB / 单文件 {{ runtime.index_limits.max_file_mib || '不限' }} MiB。{{ runtime.index_limits.allow_large_index ? '当前已允许超限索引。' : '默认不限制；显式配置上限后超限会失败，可设置 MEMORY_CENTER_ALLOW_LARGE_INDEX=1 后重新索引。' }}</p>
      <p class="muted">索引内存上限 {{ runtime.index_limits.memory_limit_mib ? runtime.index_limits.memory_limit_mib + ' MiB' : '未设置' }}；索引超时 {{ runtime.index_limits.timeout_seconds ? runtime.index_limits.timeout_seconds + ' 秒' : '未设置' }}。</p>
    </details>
  </template>

  <template v-else-if="local">
    <div class="page-title">
      <div>
        <h1>连接 Agent</h1>
        <p>本机免认证：所有已接入项目与全部工具均可使用。</p>
      </div>
    </div>
    <section class="form-panel">
      <h2>选择客户端</h2>
      <label>你在用什么？
        <select v-model="host">
          <option value="" disabled>选择客户端</option>
          <option value="magpie">Magpie</option><option value="codex">Codex</option>
          <option value="claude">Claude Code</option><option value="stdio">仅支持 stdio 的客户端</option>
        </select>
      </label>
      <p v-if="host==='magpie'">在 Magpie 的 MCP 资源库添加这个地址，再为目标 Agent 开启。</p>
      <p v-else-if="host==='codex'">如需直连，将此配置加到 Codex 的 MCP 配置中，再刷新会话。</p>
      <p v-else-if="host">将这个配置添加到所选客户端，再刷新会话。</p>
      <div class="actions">
        <button v-if="host" class="primary" @click="copyConnection">复制 {{hostNames[host]}} 配置</button>
        <button :disabled="checking" @click="testConnection">{{checking?'正在检查…':host?'刷新连接状态':'检查服务'}}</button>
      </div>
      <p v-if="checked" role="status">
        {{checked.ready?'服务可用。':'服务暂未就绪，请检查是否已启动。'}}
        {{checked.ready&&host?(checked.observed?'已收到客户端自报的成功调用。':checked.traceAvailable?'还没收到此客户端的调用。连接后请让它查询一次服务状态。':'尚未验证客户端调用。'):''}}
      </p>
      <details v-if="host"><summary>查看连接配置</summary><textarea readonly rows="6" aria-label="连接配置" :value="connectionText"></textarea></details>
    </section>
  </template>

  <template v-else>
    <div class="page-title">
      <div>
        <h1>连接 Agent</h1>
        <p>分配项目范围与读写权限，凭据可随时撤销。</p>
      </div>
    </div>
    <section class="form-panel">
      <form @submit.prevent="issue">
        <label>凭据名称<input v-model="name" required maxlength="120"></label>
        <fieldset>
          <legend>允许访问的项目</legend>
          <label v-for="workspace in workspaces" :key="workspace.workspace_id" class="check">
            <input v-model="selected" :value="workspace.workspace_id" type="checkbox">{{ workspace.name }}
          </label>
        </fieldset>
        <label class="check"><input type="checkbox" v-model="writable">允许会话、记忆、Wiki 写入与索引任务</label>
        <label>个人空间
          <select v-model="personal">
            <option value="">无权限</option><option value="read">只读</option><option value="write">读写</option>
          </select>
        </label>
        <button class="primary" :disabled="!selected.length&&!personal">创建凭据</button>
      </form>
      <section v-if="issued" class="issued">
        <h2>一次性连接配置</h2>
        <p>关闭页面前保存到客户端私有配置。</p>
        <textarea readonly rows="9" :value="connection()" aria-label="MCP 连接配置"></textarea>
        <button @click="issued = null">隐藏令牌</button>
      </section>
    </section>
    <div class="table-wrap">
      <table>
        <thead>
          <tr><th>名称</th><th>项目范围</th><th>项目权限</th><th>个人空间</th><th>状态</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="item in pager.rows.value" :key="item.id">
            <td>{{ item.name }}</td>
            <td>{{ item.workspace_ids.map((id: string) => workspaces.find(w => w.workspace_id === id)?.name || id).join('、') }}</td>
            <td>{{ item.workspace_ids.length ? (item.writable ? '读写' : '只读') : '无权限' }}</td>
            <td>{{ item.personal==='write'?'读写':item.personal==='read'?'只读':'无权限' }}</td>
            <td>{{ item.revoked ? '已撤销' : '有效' }}</td>
            <td><button class="danger" v-if="!item.revoked" @click="revoke(item)">撤销</button></td>
          </tr>
        </tbody>
      </table>
    </div>
    <Pagination :page="pager.page.value" :page-size="pager.pageSize.value" :total="pager.total.value" :pages="pager.pages.value" label="MCP 凭据" @change="pager.page.value=$event" @size="pager.pageSize.value=$event;pager.reset()"/>
  </template>
</template>
