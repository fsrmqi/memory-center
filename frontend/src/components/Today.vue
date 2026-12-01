<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { action, api } from '../api'

type Source = {id:string; revision:number}
type RecordSource = Source & {content:string}
type Todo = {id:string; title:string; due_at:string; state:'open'|'done'; revision:number; source:Source|null}
type TodoPage = {items:Todo[]; next_cursor:string}

const props = defineProps<{source?:RecordSource}>()
const emit = defineEmits<{ 'clear-source':[]; 'open-record':[id:string]; 'capture':[] }>()
const title = ref(props.source?.content.trim().split(/\r?\n/,1)[0].slice(0,160) || '')
const due = ref('')
const items = ref<Todo[]>([])
const cursor = ref('')
const state = ref<Todo['state']>('open')
const busy = ref(false)
const loaded = ref(false)
const editing = ref('')
const newDue = ref('')
let createRequest: {signature:string; key:string} | undefined
const dayEnd = computed(() => new Date().setHours(24,0,0,0))

function request(body:unknown) {
  return api('/personal/todos','POST',body)
}
async function load(next = '') {
  const result:TodoPage = await request({action:'list',state:state.value,cursor:next})
  items.value = next ? [...items.value,...result.items] : result.items
  cursor.value = result.next_cursor
  loaded.value = true
}
async function run(work:()=>Promise<void>, message = '') {
  if (busy.value) return
  busy.value = true
  try { await action(work,message) } finally { busy.value = false }
}
function switchState(next:Todo['state']) {
  if (next===state.value) return
  void run(async()=>{
    state.value = next
    items.value = []
    cursor.value = ''
    editing.value = ''
    loaded.value = false
    await load()
  })
}
function utc(value:string) {
  return value ? new Date(value).toISOString() : ''
}
function localInput(value:string) {
  if (!value) return ''
  const date = new Date(value)
  date.setMinutes(date.getMinutes()-date.getTimezoneOffset())
  return date.toISOString().slice(0,16)
}
function create() {
  void run(async()=>{
    const source = props.source ? {id:props.source.id,revision:props.source.revision} : undefined
    const body = {action:'create',title:title.value.trim(),due_at:utc(due.value),source}
    const signature = JSON.stringify(body)
    if (createRequest?.signature!==signature) createRequest = {signature,key:crypto.randomUUID()}
    await request({...body,idempotency_key:createRequest.key})
    createRequest = undefined
    title.value = ''
    due.value = ''
    emit('clear-source')
    state.value = 'open'
    items.value = []
    cursor.value = ''
    loaded.value = false
    await load()
  },'待办已添加')
}
function change(item:Todo, kind:'complete'|'reopen'|'reschedule') {
  void run(async()=>{
    await request({action:kind,todo_id:item.id,revision:item.revision,
      ...(kind==='reschedule'?{due_at:utc(newDue.value)}:{})})
    editing.value = ''
    await load()
  },kind==='complete'?'待办已完成':kind==='reopen'?'待办已恢复':'截止时间已更新')
}
function startEdit(item:Todo) {
  editing.value = item.id
  newDue.value = localInput(item.due_at)
}
onMounted(()=>void run(()=>load()))
</script>

<template>
  <form class="form-panel today-form" @submit.prevent="create">
    <h2>新增待办</h2>
    <p v-if="source" class="toolbar">
      <span>关联个人记录 · 修订 {{source.revision}}</span>
      <button type="button" :disabled="busy" @click="emit('clear-source')">移除关联</button>
    </p>
    <label>待办标题<input v-model="title" maxlength="160" required :disabled="busy"></label>
    <label>截止时间<input v-model="due" type="datetime-local" :disabled="busy"></label>
    <div class="toolbar">
      <button class="primary" :disabled="busy||!title.trim()">添加待办</button>
      <button type="button" :disabled="busy" @click="emit('capture')">记一条个人记录</button>
    </div>
  </form>

  <section class="form-panel today-form">
    <div class="toolbar">
      <button :aria-pressed="state==='open'" :disabled="busy" @click="switchState('open')">待跟进</button>
      <button :aria-pressed="state==='done'" :disabled="busy" @click="switchState('done')">已完成</button>
      <button :disabled="busy" @click="run(()=>load())">刷新</button>
    </div>
    <p v-if="!loaded&&busy" role="status">正在读取待办…</p>
    <p v-if="loaded&&!items.length" class="muted">{{state==='open'?'暂无待跟进事项':'暂无已完成事项'}}</p>
    <ul v-if="items.length" class="todos">
      <li v-for="item in items" :key="item.id">
        <strong>{{item.title}}</strong>
        <p class="muted">
          <span v-if="item.state==='open'&&item.due_at&&Date.parse(item.due_at)<dayEnd">
            {{Date.parse(item.due_at)<Date.now()?'已逾期 · ':'今天到期 · '}}
          </span>
          {{item.due_at?new Date(item.due_at).toLocaleString():'未设截止时间'}}
        </p>
        <div class="toolbar">
          <button v-if="item.source" :disabled="busy" @click="emit('open-record',item.source.id)">打开来源记录</button>
          <template v-if="item.state==='open'">
            <button :disabled="busy" @click="change(item,'complete')">完成</button>
            <button :disabled="busy" @click="startEdit(item)">调整截止时间</button>
          </template>
          <button v-else :disabled="busy" @click="change(item,'reopen')">重新打开</button>
        </div>
        <form v-if="editing===item.id" class="toolbar" @submit.prevent="change(item,'reschedule')">
          <label>新截止时间<input v-model="newDue" type="datetime-local" :disabled="busy"></label>
          <button class="primary" :disabled="busy">保存截止时间</button>
          <button type="button" :disabled="busy" @click="editing=''">取消</button>
        </form>
      </li>
    </ul>
    <button v-if="cursor" :disabled="busy" @click="run(()=>load(cursor))">加载更多</button>
  </section>
</template>

<style scoped>
.today-form { margin:0 0 18px; }
.todos { display:grid; gap:16px; padding:0; list-style:none; }
.todos li { padding-top:12px; border-top:1px solid var(--line); overflow-wrap:anywhere; }
.todos p { margin:6px 0; }
</style>
