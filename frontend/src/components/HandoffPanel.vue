<script setup lang="ts">
import { reactive, ref } from 'vue'
import { action, api } from '../api'
import { confirmAction } from '../confirmation'

const props = defineProps<{workspace:string; name:string}>()
const states = {open:'待接手', claimed:'进行中', done:'已完成'}
type Handoff = {
  id:string; revision:number; goal:string; state:keyof typeof states; owner:string
  facts:string; next_step:string; remaining:string; constraints:string; outcome:string
  acknowledgement?:string; pending_operation:string; last_receipt?:{receipt:string; operation_id:string}
}
const items = ref<Handoff[]>([])
const loaded = ref(false), busy = ref(false), cursor = ref('')
const empty = () => ({goal:'', next_step:'', facts:'', remaining:'', constraints:''})
const draft = reactive(empty())
const notes = reactive<Record<string,string>>({})
let attempt: {signature:string; key:string}|undefined

function request(fields:object) {
  return api('/handoffs','POST',{workspace_id:props.workspace,...fields})
}
async function run(task:()=>Promise<void>, message='') {
  if(busy.value)return
  busy.value=true
  try { await action(task,message) } finally {busy.value=false}
}
function load(append=false) {
  return run(async()=>{
    const page=await request({action:'list',cursor:append?cursor.value:''})
    items.value=append?[...items.value,...page.items]:page.items
    cursor.value=page.next_cursor
    loaded.value=true
  })
}
function open(event:Event) {
  if((event.target as HTMLDetailsElement).open&&!loaded.value) void load()
}
function write(fields:object,item?:Handoff) {
  return run(async()=>{
    const body=item?{...fields,handoff_id:item.id,revision:item.revision}:fields
    const signature=JSON.stringify(body)
    if(attempt?.signature!==signature)attempt={signature,key:crypto.randomUUID()}
    const result:Handoff=await request({...body,idempotency_key:attempt.key})
    attempt=undefined
    if(item){
      Object.assign(item,result)
      delete notes[item.id]
    }else{
      Object.assign(draft,empty())
      items.value=[result,...items.value.filter(row=>row.id!==result.id)]
    }
  },item?'交接已更新':'已创建交接')
}
async function release(item:Handoff){
  if(await confirmAction('其他项目成员可以接手，已记录的事实和限制仍会保留。','交回项目',
    {title:'交回这项工作？',cancel:'保留当前接手人'})){
    await write({action:'release'},item)
  }
}
function proceed(item:Handoff){
  const note=notes[item.id]?.trim()
  if(!note)return
  if(item.pending_operation)return write({action:'reconcile',operation_id:item.pending_operation,receipt:note},item)
  if(item.state==='open')return write({action:'claim',acknowledgement:note},item)
  return write({action:'complete',outcome:note},item)
}
</script>

<template>
  <details class="project-details" @toggle="open">
    <summary>工作交接 · {{ name }}</summary>
    <p class="muted">项目内共享。只填写可分享的事实和回执，请勿粘贴私人会话或密钥。</p>
    <div class="toolbar"><button :disabled="busy" @click="load()">刷新交接</button></div>
    <details>
      <summary>新建交接</summary>
      <form class="form-panel" @submit.prevent="write({action:'create',...draft})">
        <label>工作目标<input required v-model.trim="draft.goal" maxlength="500"></label>
        <label>下一步<textarea required v-model.trim="draft.next_step" rows="2" maxlength="2000"/></label>
        <label>已核实的事实与回执<textarea v-model="draft.facts" rows="2" maxlength="4000"/></label>
        <label>还需确认<input v-model="draft.remaining" maxlength="2000"></label>
        <label>操作限制<input v-model="draft.constraints" maxlength="2000" placeholder="例如，先查已有任务，避免重复提交"></label>
        <button class="primary" :disabled="busy||!loaded||!draft.goal||!draft.next_step">创建交接</button>
      </form>
    </details>
    <p v-if="loaded&&!items.length" class="muted">此项目暂无交接。</p>
    <article class="form-panel" v-for="item in items" :key="item.id">
      <div class="panel-heading"><h3>{{ item.goal }}</h3><strong>{{states[item.state]}}</strong></div>
      <p v-if="item.facts">已核实 · {{item.facts}}</p>
      <p v-if="item.remaining">还需确认 · {{item.remaining}}</p>
      <p v-if="item.next_step">下一步 · {{item.next_step}}</p>
      <p v-if="item.constraints">操作限制 · {{item.constraints}}</p>
      <p v-if="item.acknowledgement">接手说明 · {{item.acknowledgement}}</p>
      <p v-if="item.last_receipt">最近回执 · {{item.last_receipt.operation_id}} · {{item.last_receipt.receipt}}</p>
      <p v-if="item.outcome">结果 · {{item.outcome}}</p>
      <details><summary>交接信息</summary>
        <p>{{item.id}} · 修订 {{item.revision}}</p>
        <p v-if="item.owner">接手人 · {{item.owner==='admin'?'管理员':item.owner}}</p>
      </details>
      <p v-if="item.pending_operation" class="error">外部操作 {{item.pending_operation}} 结果未知。请先核对，勿重复执行。</p>
      <form v-if="item.state==='open'||item.pending_operation||item.state==='claimed'&&item.owner==='admin'" @submit.prevent="proceed(item)">
        <label>{{item.pending_operation?'已核实的操作回执':item.state==='open'?'接手后先核对什么？':'完成结果'}}
          <input required v-model="notes[item.id]" :maxlength="item.pending_operation?2000:item.state==='open'?1000:4000">
        </label>
        <button :disabled="busy||!notes[item.id]?.trim()">{{item.pending_operation?'登记回执':item.state==='open'?'接手':'完成交接'}}</button>
      </form>
      <button v-if="item.state==='claimed'&&!item.pending_operation" :disabled="busy" @click="release(item)">交回项目</button>
    </article>
    <button v-if="cursor" :disabled="busy" @click="load(true)">加载更多交接</button>
  </details>
</template>

<style scoped>
article p {white-space:pre-wrap;overflow-wrap:anywhere}
article form {display:flex;gap:12px;align-items:flex-end}
article label {flex:1}
</style>
