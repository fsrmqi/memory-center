<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { confirmAction } from '../confirmation'
import { readDraft, removeDraft, storeDraft } from '../drafts'
import { leaveGuards } from '../navigation'
import { action, api } from '../api'

type Source = {id:string; revision:number}
type RecordSource = Source & {content:string}
type Todo = {id:string; title:string; due_at:string; state:'open'|'done'; revision:number; source:Source|null;
  source_excerpt?:string; source_changed?:boolean}
type TodoPage = {items:Todo[]; next_cursor:string}

const props = defineProps<{source?:RecordSource}>()
const emit = defineEmits<{ 'clear-source':[]; 'open-record':[id:string] }>()
type CreateRequest = {signature:string; key:string}
type TodoDraft = {title:string; due:string; recordContent:string; source?:RecordSource; request?:CreateRequest}
const defaultDraftKey = 'mc:personal:todo'
const activeDraftKey = defaultDraftKey + ':active'
const previousKey = readDraft(activeDraftKey)
const draftKey = props.source ? defaultDraftKey + ':' + props.source.id :
  typeof previousKey==='string' && readDraft(previousKey) ? previousKey : defaultDraftKey
const recovered:TodoDraft | null = readDraft(draftKey)
const useRecovered = recovered && (!props.source || recovered.source?.id === props.source.id)
const source = ref(useRecovered ? recovered.source : props.source)
const title = ref(useRecovered ? recovered.title : source.value?.content.trim().split(/\r?\n/,1)[0].slice(0,160) || '')
const titleField = ref<HTMLInputElement>()
const composer = ref(Boolean(source.value || useRecovered))
const recordContent = ref(useRecovered ? recovered.recordContent : '')
const due = ref(useRecovered ? recovered.due : '')
const draftUnprotected = ref(false)
const hasDraft = computed(() => Boolean(title.value || due.value || recordContent.value || source.value))
let createRequest = useRecovered ? recovered.request : undefined

function persistDraft() {
  if (!hasDraft.value) {
    removeDraft(draftKey)
    if (readDraft(activeDraftKey)===draftKey) removeDraft(activeDraftKey)
    draftUnprotected.value = false
    return
  }
  draftUnprotected.value = !storeDraft(draftKey, {
    title:title.value, due:due.value, recordContent:recordContent.value, source:source.value, request:createRequest,
  })
  if (!draftUnprotected.value) storeDraft(activeDraftKey,draftKey)
}
watch([title,due,recordContent,source], persistDraft, {flush:'sync'})
function leaveDraft() {
  return !draftUnprotected.value || confirmAction('浏览器未能保留这条待办，离开后可能丢失。','仍要离开',
    {title:'离开当前页面？',cancel:'继续编辑',destructive:true})
}
function unloadDraft(event:BeforeUnloadEvent) {
  if (draftUnprotected.value) event.preventDefault()
}
function unlinkSource() {
  source.value = undefined
  emit('clear-source')
}
async function confirmDiscard() {
  if (await confirmAction('这条未保存的待办将被清除。','丢弃草稿',
    {title:'丢弃待办草稿？',cancel:'继续编辑',destructive:true})) discardDraft()
}
function discardDraft() {
  createRequest = undefined
  title.value = due.value = recordContent.value = ''
  unlinkSource()
  composer.value = false
}
const items = ref<Todo[]>([])
const cursor = ref('')
const state = ref<Todo['state']>('open')
const busy = ref(false)
const loaded = ref(false)
const editing = ref('')
const newDue = ref('')
const refreshError = ref(false)
const undoItem = ref<Todo>()
const urgent = computed(() => groups.value.slice(0,2).some(group => group.items.length && state.value==='open'))
const clock = ref(Date.now())
const dayEnd = computed(() => new Date(clock.value).setHours(24,0,0,0))
const groups = computed(() => {
  if (state.value==='done') return [{label:'已完成事项',items:items.value}]
  const overdue:Todo[] = [], today:Todo[] = [], later:Todo[] = []
  for (const item of items.value) {
    const dueAt = Date.parse(item.due_at)
    if (dueAt < clock.value) overdue.push(item)
    else if (dueAt < dayEnd.value) today.push(item)
    else later.push(item)
  }
  return [{label:'已逾期',items:overdue},{label:'今天到期',items:today},{label:'后续待办',items:later}]
})
let ticker:ReturnType<typeof setInterval>

function request(body:unknown) {
  return api('/personal/todos','POST',body)
}
async function load(next = '') {
  try {
    const result:TodoPage = await request({action:'list',state:state.value,cursor:next,include_source:true})
    items.value = next ? [...items.value,...result.items] : result.items
    cursor.value = result.next_cursor
    loaded.value = true
    refreshError.value = false
  } catch {
    refreshError.value = true
  }
}
async function showComposer() {
  composer.value = true
  await nextTick()
  titleField.value?.focus()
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
    const linked = source.value ? {id:source.value.id,revision:source.value.revision} : undefined
    const body = {action:'create',title:title.value.trim(),due_at:utc(due.value),source:linked,
      record_content:!linked&&recordContent.value.trim()?recordContent.value:undefined}
    const signature = JSON.stringify(body)
    if (createRequest?.signature!==signature) createRequest = {signature,key:crypto.randomUUID()}
    persistDraft()
    const saved:Todo = await request({...body,idempotency_key:createRequest.key})
    const current = state.value==='open' ? items.value : []
    discardDraft()
    state.value = 'open'
    items.value = [saved,...current.filter(item => item.id!==saved.id)]
    cursor.value = ''
    loaded.value = true
    await load()
  },'待办已添加')
}
function change(item:Todo, kind:'complete'|'reopen'|'reschedule') {
  void run(async()=>{
    const saved:Todo = await request({action:kind,todo_id:item.id,revision:item.revision,
      ...(kind==='reschedule'?{due_at:utc(newDue.value)}:{})})
    editing.value = ''
    if (kind==='complete') undoItem.value = saved
    if (kind==='reopen' && undoItem.value?.id===saved.id) undoItem.value = undefined
    items.value = items.value.flatMap(current => current.id!==saved.id ? [current] : saved.state===state.value ? [saved] : [])
    await load()
  },kind==='complete'?'待办已完成':kind==='reopen'?'待办已恢复':'截止时间已更新')
}
function startEdit(item:Todo) {
  editing.value = item.id
  newDue.value = localInput(item.due_at)
}
onMounted(()=>{
  leaveGuards.add(leaveDraft)
  window.addEventListener('beforeunload',unloadDraft)
  persistDraft()
  ticker = setInterval(()=>{clock.value=Date.now()},30000)
  void run(()=>load())
})
onUnmounted(()=>{
  clearInterval(ticker)
  leaveGuards.delete(leaveDraft)
  window.removeEventListener('beforeunload',unloadDraft)
})
</script>

<template>
  <div class="today-layout" :class="{urgent:urgent||composer}">
    <div class="follow-up">
      <form v-if="composer" id="todo-composer" class="form-panel today-form" @submit.prevent="create">
        <h2>新增待办</h2>
        <p v-if="draftUnprotected" role="status">浏览器未能保留草稿，请先保存待办。</p>
        <p v-if="source" class="toolbar">
          <span>关联个人记录 · 修订 {{source.revision}}</span>
          <button type="button" :disabled="busy" @click="unlinkSource">移除关联</button>
        </p>
        <label>待办标题<input ref="titleField" v-model="title" maxlength="160" required :disabled="busy"></label>
        <label>截止时间<input v-model="due" type="datetime-local" :disabled="busy"></label>
        <label v-if="!source">原话（可选）<textarea v-model="recordContent" maxlength="10000" rows="2" :disabled="busy"></textarea></label>
        <div class="toolbar">
          <button class="primary" :disabled="busy||!title.trim()">添加待办</button>
          <button type="button" :disabled="busy" @click="composer=false">收起</button>
          <button v-if="hasDraft" class="link" type="button" :disabled="busy" @click="confirmDiscard">丢弃草稿</button>
        </div>
      </form>

      <section class="form-panel today-form" aria-labelledby="follow-up-title">
        <header class="follow-up-heading">
          <h2 id="follow-up-title">待办事项</h2>
          <button v-if="!composer" :aria-expanded="composer" aria-controls="todo-composer" @click="showComposer">新增待办</button>
        </header>
        <div class="toolbar">
          <button :aria-pressed="state==='open'" :disabled="busy" @click="switchState('open')">待跟进</button>
          <button :aria-pressed="state==='done'" :disabled="busy" @click="switchState('done')">已完成</button>
          <button class="link" :disabled="busy" @click="run(()=>load())">刷新</button>
        </div>
        <div v-if="undoItem" class="toolbar" role="status">
          <span>已完成「{{undoItem.title}}」</span><button :disabled="busy" @click="change(undoItem,'reopen')">撤销</button>
        </div>
        <p v-if="refreshError" class="muted" role="status">列表暂未更新。<button class="link" :disabled="busy" @click="run(()=>load())">刷新列表</button></p>
        <p v-if="!loaded&&busy" role="status">正在读取待办…</p>
        <p v-else-if="loaded&&!items.length&&!refreshError" class="empty-follow-up">{{state==='open'?'没有待跟进的事项':'没有已完成的事项'}}</p>
        <section v-for="group in groups.filter(group=>group.items.length)" :key="group.label" class="todo-group">
          <h2>{{group.label}}</h2>
          <ul class="todos"><li v-for="item in group.items" :key="item.id">
            <strong>{{item.title}}</strong>
            <p class="muted">
              {{item.due_at?new Date(item.due_at).toLocaleString():'未设截止时间'}}
            </p>
            <p v-if="item.source_excerpt" class="source-excerpt">{{item.source_excerpt}}</p>
            <p v-if="item.source_changed" class="muted">来源记录已更新</p>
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
          </li></ul>
        </section>
        <button v-if="cursor" :disabled="busy" @click="run(()=>load(cursor))">加载更多</button>
      </section>
    </div>
    <section class="today-notes" aria-label="个人记录与回顾"><slot /></section>
  </div>
</template>

<style scoped>
.today-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  align-items: start;
  gap: 20px;
  max-width: 1120px;
}
.follow-up, .today-notes { display: grid; gap: 14px; min-width: 0; }
.today-layout:not(.urgent) { grid-template-columns: minmax(0, 1fr) minmax(0, 1.35fr); }
.today-layout:not(.urgent) .today-notes { grid-column: 1; grid-row: 1; }
.today-layout:not(.urgent) .follow-up { grid-column: 2; grid-row: 1; }
.today-form { max-width: none; margin: 0; min-width: 0; }
.follow-up-heading { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; }
.follow-up-heading h2 { margin: 0; }
.empty-follow-up { margin: 0; padding: 26px 14px; border-radius: 8px; background: var(--surface-alt); color: var(--muted); font-size: 13px; }
@media (max-width: 900px) {
  .today-layout, .today-layout:not(.urgent) { grid-template-columns: minmax(0, 1fr); }
  .today-layout:not(.urgent) .follow-up { grid-column: 1; grid-row: 2; }
}
.todo-group + .todo-group { margin-top:24px; }
.todos { display:grid; gap:16px; padding:0; list-style:none; }
.todos li { padding-top:12px; border-top:1px solid var(--line); overflow-wrap:anywhere; }
.todos p { margin:6px 0; }
.source-excerpt { white-space:pre-line; border-left:2px solid var(--line); padding-left:10px; }
</style>
