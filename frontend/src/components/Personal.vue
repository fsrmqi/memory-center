<script setup lang="ts">
import {vArrive} from '../motion'
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { api, action, type Workspace } from '../api'
import { confirmAction } from '../confirmation'
import { readDraft, removeDraft, storeDraft } from '../drafts'
import { leaveGuards, readRoute } from '../navigation'
import Pagination from './Pagination.vue'
import Today from './Today.vue'

type RecordItem = {id:string; content:string; revision:number; occurred_at:string; state:string; tags:string[]; projects?:{workspace_id:string; status:string}[]}
type RecordPage = {items:RecordItem[]; page:number; page_size:number; pages:number; total:number}
type Candidate = {id:string; title:string; state:string; revision:number; content:string; applicability:string;sources?:{id:string;kind:string;revision:number}[]}
type Review = {id:string; start:string; end:string; revision?:number; summary?:string; sources?:{id:string; revision:number; kind:string; changed?:boolean}[]}

type PersonalView = 'today'|'records'|'reviews'|'candidates'
const props = defineProps<{workspaces:Workspace[]; view:PersonalView}>()
const emit = defineEmits<{ 'select-view': [view:PersonalView] }>()
const headings = {today:'今天',records:'个人记录',reviews:'日周回顾',candidates:'待确认知识'}
const todoSource = ref<RecordItem>()
const recordPage = ref<RecordPage>({items:[], page:1, page_size:10, pages:1, total:0})
const recordLoading = ref(false)
const recordLoaded = ref(false)
const selected = ref<RecordItem>()
const draft = ref('')
const tags = ref('')
const query = ref('')
const appliedQuery = ref('')
const archived = ref(false)
const workspace = ref('')
const start = ref('')
const end = ref('')
const timezone = ref(Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC')
const materials = ref<RecordItem[]>([])
const coverage = ref('')
const summary = ref('')
const reviewItems = ref<Review[]>([])
const savedReview = ref<Review>()
const candidateItems = ref<Candidate[]>([])
const title = ref('')
const conclusion = ref('')
const applicability = ref('')
const candidateSource = ref<{id:string; revision:number; kind:'record'|'review'}>()
const pending = ref(false)
const archivedRecord = ref<RecordItem>()
const skippedDraft = ref(false)
const recordField = ref<HTMLTextAreaElement>()
const recordHeading = ref<HTMLElement>()
const reviewPreset = ref<'day'|'week'|'custom'>('day')
const activeReviewKey = ref('')
const reviewInputs = ref('')
const canSaveReview = computed(()=>reviewInputs.value===JSON.stringify(period()))
let captureKey = ''
let selectionSequence=0
let recordPageRequest=0
let loadedFilters={query:'',archived:false}

const draftKey = 'mc:personal:drafts'
const recovered = readDraft(draftKey)
if (recovered) {
  selected.value = recovered.selected
  draft.value = recovered.draft ?? ''
  tags.value = recovered.tags ?? ''
  captureKey = recovered.captureKey ?? ''
  summary.value = recovered.summary ?? ''
  start.value = recovered.start ?? ''
  end.value = recovered.end ?? ''
  timezone.value = recovered.timezone || timezone.value
  reviewPreset.value = recovered.reviewPreset || 'day'
  activeReviewKey.value = recovered.activeReviewKey || ''
  candidateSource.value = recovered.candidateSource
  title.value = recovered.title ?? ''
  conclusion.value = recovered.conclusion ?? ''
  applicability.value = recovered.applicability ?? ''
}
function rememberPersonal() {
  if (!draft.value && !tags.value && !summary.value && !candidateSource.value) {
    removeDraft(draftKey)
    return
  }
  skippedDraft.value = !storeDraft(draftKey, {selected:selected.value,draft:draft.value,tags:tags.value,captureKey,
    summary:summary.value,start:start.value,end:end.value,timezone:timezone.value,reviewPreset:reviewPreset.value,
    activeReviewKey:activeReviewKey.value,candidateSource:candidateSource.value,title:title.value,
    conclusion:conclusion.value,applicability:applicability.value})
}
watch([selected,draft,tags,summary,start,end,timezone,reviewPreset,activeReviewKey,candidateSource,title,conclusion,applicability],
  rememberPersonal,{deep:true})
function hasUnprotectedDraft() {
  return skippedDraft.value&&Boolean(draft.value||summary.value||candidateSource.value)
}
function leave() {
  return readRoute().section==='personal'||!hasUnprotectedDraft()||confirmAction('浏览器未能保存草稿，离开后可能无法恢复。','仍要离开',
    {title:'离开当前页面？',cancel:'继续编辑',destructive:true})
}
function unload(event:BeforeUnloadEvent) {
  if(hasUnprotectedDraft()){event.preventDefault();event.returnValue=''}
}
leaveGuards.add(leave)
window.addEventListener('beforeunload',unload)
onUnmounted(()=>{
  selectionSequence++
  recordPageRequest++
  leaveGuards.delete(leave)
  window.removeEventListener('beforeunload',unload)
})

async function write(task:()=>Promise<void>, message:string) {
  if (pending.value) return
  pending.value = true
  try { await action(task,message) } finally { pending.value = false }
}

function post(section:string, body:unknown) { return api('/personal/' + section, 'POST', body) }
async function load(page = recordPage.value.page, pageSize = recordPage.value.page_size) {
  const request=++recordPageRequest
  const filters={query:appliedQuery.value,archived:archived.value}
  recordLoading.value=true
  try {
    const result:RecordPage = await post('records/page', {
      page, page_size:pageSize, query:filters.query, state:filters.archived?'archived':'active',
    })
    if (request!==recordPageRequest) return
    loadedFilters=filters
    recordPage.value=result
    recordLoaded.value=true
  } catch (error) {
    if (request!==recordPageRequest) return
    appliedQuery.value=loadedFilters.query
    archived.value=loadedFilters.archived
    throw error
  } finally {
    if (request===recordPageRequest) recordLoading.value=false
  }
}
function searchRecords() {
  appliedQuery.value=query.value.trim()
  return action(()=>load(1),'')
}
function open(item:Pick<RecordItem,'id'>) {
  const sequence=++selectionSequence
  return action(async () => {
    const current:RecordItem = await post('records', {action:'read',record_id:item.id})
    if (sequence!==selectionSequence||selected.value?.id===current.id) return
    switchRecord(current)
    if (selected.value?.id===current.id && window.matchMedia('(max-width: 940px)').matches) {
      await nextTick()
      if (sequence!==selectionSequence) return
      recordHeading.value?.focus({preventScroll:true})
      recordHeading.value?.scrollIntoView({block:'nearest'})
    }
  }, '')
}
function recordDraftKey(item?:RecordItem) {return 'mc:personal:record:'+(item?.id||'new')}
function keepRecordDraft() {
  if (draft.value===(selected.value?.content||'')&&tags.value===(selected.value?.tags.join('，')||'')) return true
  skippedDraft.value=!storeDraft(recordDraftKey(selected.value),{selected:selected.value,draft:draft.value,tags:tags.value,captureKey})
  return !skippedDraft.value
}
function switchRecord(item?:RecordItem) {
  if(!keepRecordDraft())return
  const previous=readDraft(recordDraftKey(item))
  selected.value=previous?.selected||item
  draft.value=previous?.draft??item?.content??''
  tags.value=previous?.tags??item?.tags.join('，')??''
  captureKey=previous?.captureKey||''
}
function clear() {
  removeDraft(recordDraftKey(selected.value))
  selected.value = undefined; draft.value = ''; tags.value = ''; captureKey = ''
}
function save() {
  return write(async () => {
    const item = selected.value
    if (!item && !captureKey) {
      captureKey = crypto.randomUUID()
      rememberPersonal()
    }
    await post('records', {
      action: item ? 'update' : 'capture', record_id: item?.id, revision: item?.revision,
      content: draft.value, tags: tags.value.split(/[,，]/).map(tag => tag.trim()).filter(Boolean),
      idempotency_key: item ? undefined : captureKey,
    })
    clear()
    await load(item ? recordPage.value.page : 1)
    recordField.value?.focus()
  }, '记录已保存')
}
function mutate(kind:'archive'|'restore'|'link'|'unlink', workspaceId = '') {
  return write(async () => {
    let item = selected.value
    if (!item) return
    if (kind==='archive'&&(draft.value!==item.content||tags.value!==item.tags.join('，'))) {
      item=await post('records',{action:'update',record_id:item.id,revision:item.revision,
        content:draft.value,tags:tags.value.split(/[,，]/).map(tag=>tag.trim()).filter(Boolean)})
      selected.value=item
    }
    if(!item)return
    const result = await post('records', {action:kind,record_id:item.id,revision:item.revision,workspace_id:workspaceId})
    if (kind === 'link' || kind === 'unlink') {
      selected.value = await post('records', {action:'read',record_id:result.id})
    } else {
      archivedRecord.value = kind === 'archive' ? result : undefined
      clear()
    }
    await load()
  }, {archive:'记录已归档',restore:'记录已恢复',link:'已关联项目',unlink:'已解除关联'}[kind])
}
function undoArchive() {
  const item = archivedRecord.value
  if (!item) return
  return write(async () => {
    await post('records',{action:'restore',record_id:item.id,revision:item.revision})
    archivedRecord.value = undefined
    await load()
  },'已撤销归档')
}
function period() { return {start:start.value,end:end.value,timezone:timezone.value} }
function collect() {
  return write(async () => {
    const result = await post('reviews', {action:'collect', ...period()})
    applyReview(result)
  }, '')
}
function summarize() {
  if (!materials.value.length) return
  const items = materials.value.slice(0,8)
  const intro = coverage.value === 'partial' ? '根据已加载的记录整理' : `这个时段共有 ${materials.value.length} 条记录`
  summary.value = [intro, ...items.map(item=>'- '+item.content.trim().split('\n')[0]?.slice(0,160)),
    ...(materials.value.length > items.length ? [`另有 ${materials.value.length-items.length} 条已加载记录，详见来源。`] : [])].join('\n')
}
function applyReview(result:{start:string;end:string;items:RecordItem[];coverage:string}) {
  const key=JSON.stringify([result.start,result.end,timezone.value])
  if(activeReviewKey.value!==key){
    if(activeReviewKey.value&&summary.value)storeDraft('mc:personal:review:'+activeReviewKey.value,summary.value)
    summary.value=readDraft('mc:personal:review:'+key)??''
    activeReviewKey.value=key
  }
  materials.value=result.items
  coverage.value=result.coverage
  reviewInputs.value=JSON.stringify(period())
  if(!summary.value)summarize()
}
function choosePeriod(kind:'day'|'week') {
  return write(async () => {
    const result = await post('reviews', {action:'collect',preset:kind,timezone:timezone.value})
    const formatter = new Intl.DateTimeFormat('sv-SE', {timeZone:timezone.value,year:'numeric',month:'2-digit',day:'2-digit'})
    start.value = formatter.format(new Date(result.start))
    end.value = formatter.format(new Date(result.end))
    reviewPreset.value = kind
    applyReview(result)
  }, '')
}
function exportPersonal() {
  return write(async () => {
    const value = await api('/personal/export')
    const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], {type:'application/json'}))
    const link = document.createElement('a')
    link.href = url
    link.download = 'memory-center-personal.json'
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }, '个人记录与回顾已导出')
}
async function loadReviews() { reviewItems.value = (await post('reviews', {action:'list'})).items }
function saveReview() {
  return write(async () => {
    if(!canSaveReview.value)return
    savedReview.value = await post('reviews', {action:'save', ...period(), summary:summary.value,
      sources:materials.value.map(({id,revision})=>({id,revision}))})
    removeDraft('mc:personal:review:'+activeReviewKey.value)
    summary.value = ''
    await loadReviews()
  }, '回顾已保存')
}
function openReview(item:Review) {
  return action(async () => { savedReview.value = await post('reviews', {action:'read',review_id:item.id}) }, '')
}
async function loadCandidates() { candidateItems.value = (await post('candidates', {action:'list'})).items }
function useRecord(item:RecordItem) {
  candidateSource.value = {id:item.id,revision:item.revision,kind:'record'}
  conclusion.value = item.content
  emit('select-view','candidates')
}
function createTodoFromRecord(item:RecordItem) {
  todoSource.value = item
  emit('select-view','today')
}
function openTodoRecord(id:string) {
  emit('select-view','records')
  void open({id})
}
function useReview(item:Review) {
  if (!item.revision || !item.summary) return
  candidateSource.value = {id:item.id,revision:item.revision,kind:'review'}
  conclusion.value = item.summary
  emit('select-view','candidates')
}
async function draftFromReviewRecord(item:RecordItem) {
  if (!canSaveReview.value) return
  if (candidateSource.value && !await confirmAction('当前候选有未提交的草稿。替换后将使用这条记录作为来源。','替换草稿',
    {title:'替换候选草稿？',cancel:'保留草稿'})) return
  if (!canSaveReview.value) return
  candidateSource.value = {id:item.id,revision:item.revision,kind:'record'}
  conclusion.value = item.content.trim().slice(0,16000)
  title.value = conclusion.value.split(/\r?\n/,1)[0].slice(0,160)
  applicability.value = ''
  emit('select-view','candidates')
}
function createCandidate() {
  return write(async () => {
    if (!candidateSource.value) return
    await post('candidates', {action:'create',title:title.value,content:conclusion.value,
      applicability:applicability.value,sources:[candidateSource.value]})
    candidateSource.value = undefined
    title.value = ''
    conclusion.value = ''
    applicability.value = ''
    await loadCandidates()
  }, '候选已提交')
}
function decide(item:Candidate, kind:'publish'|'reject') {
  return action(async () => {
    const fields = {candidate_id:item.id,revision:item.revision}
    if (kind === 'publish') {
      const preview = await post('candidates', {action:'preview',...fields})
      if (!await confirmAction(`将新增一篇知识，保留 ${item.sources?.length||0} 条来源。位置为 ${preview.publication_preview.path}，可见范围随该 Wiki 的设置。`,'发布到 Wiki',
        {title:'发布这条知识？',cancel:'返回审核'})) return
      await post('candidates', {action:'publish',...fields,confirmation_token:preview.confirmation_token})
    } else {
      if (!await confirmAction('候选将标记为已拒绝，原记录和回顾仍可查看。','拒绝候选',
        {title:'拒绝这条候选？',cancel:'返回审核'})) return
      await post('candidates', {action:'reject',...fields})
    }
    await loadCandidates()
  }, '')
}
watch(() => props.view, view => {
  if (view === 'records') void action(() => load(), '')
  if (view === 'reviews') {
    void action(loadReviews, '')
    if (!coverage.value) {
      if (start.value && end.value) void collect()
      else void choosePeriod('day')
    }
  }
  if (view === 'candidates') void action(loadCandidates, '')
}, {immediate:true})
</script>

<template>
  <section class="personal">
    <header class="page-title">
      <h1>{{headings[view]}}</h1>
      <button v-if="view==='records'" @click="exportPersonal">导出个人数据</button>
    </header>
    <p v-if="skippedDraft" class="muted" role="status">浏览器无法保留草稿，请先保存再离开。</p>
    <Today v-if="view==='today'" :source="todoSource" @clear-source="todoSource=undefined"
      @open-record="openTodoRecord" @capture="switchRecord();emit('select-view','records')"/>
    <template v-else-if="view==='records'">
      <div v-if="archivedRecord" class="toolbar" role="status">
        <span>已归档，可在归档中恢复。</span><button :disabled="pending" @click="undoArchive">撤销</button>
      </div>
      <form class="toolbar" @submit.prevent="searchRecords">
        <input v-model="query" aria-label="搜索个人记录" placeholder="搜索个人记录" maxlength="200">
        <label class="check"><input v-model="archived" type="checkbox" @change="action(() => load(1),'')"> 已归档</label>
        <button>搜索</button>
      </form>
      <div class="personal-grid">
        <form class="form-panel" @submit.prevent="save">
          <h2 ref="recordHeading" tabindex="-1" v-arrive="selected?.id">{{selected ? '查看与修订' : '新建记录'}}</h2>
          <label>正文<textarea ref="recordField" v-model="draft" maxlength="10000" rows="7" placeholder="写点想记住的事" required></textarea></label>
          <details :open="Boolean(tags)"><summary>标签（可选）</summary><label>标签<input v-model="tags" placeholder="用逗号分隔"></label></details>
          <div class="toolbar">
            <button class="primary" :disabled="pending">{{pending?'处理中…':'保存记录'}}</button>
            <button v-if="selected" type="button" :disabled="pending" @click="switchRecord()">新建记录</button>
            <button v-if="selected" type="button" @click="mutate(selected.state==='active'?'archive':'restore')">{{selected.state==='active'?'归档':'恢复'}}</button>
            <button v-if="selected?.state==='active'" type="button" @click="useRecord(selected)">提炼知识</button>
            <button v-if="selected?.state==='active'" type="button" @click="createTodoFromRecord(selected)">转为待办</button>
          </div>
          <div v-if="selected">
            <div v-for="project in selected.projects" :key="project.workspace_id" class="toolbar">
              {{workspaces.find(item=>item.workspace_id===project.workspace_id)?.name || project.workspace_id}}
              <button type="button" @click="mutate('unlink',project.workspace_id)">解除关联</button>
            </div>
            <div v-if="workspaces.length" class="toolbar">
              <select v-model="workspace" aria-label="关联项目">
                <option value="">选择项目</option>
                <option v-for="entry in workspaces.filter(item=>item.status==='active')" :key="entry.workspace_id" :value="entry.workspace_id">{{entry.name}}</option>
              </select>
              <button type="button" :disabled="!workspace" @click="mutate('link',workspace)">关联项目</button>
            </div>
          </div>
        </form>
        <section class="record-results" aria-label="记录列表" :aria-busy="recordLoading">
          <Pagination v-if="recordPage.total" :page="recordPage.page" :page-size="recordPage.page_size"
            :total="recordPage.total" :pages="recordPage.pages" :busy="recordLoading" label="个人记录"
            @change="action(() => load($event),'')" @size="action(() => load(1,$event),'')"/>
          <p v-if="recordLoading&&!recordPage.items.length" class="motion-pending" role="status">正在读取记录…</p>
          <p v-else-if="recordLoaded&&!recordPage.items.length" class="muted" role="status">没有匹配的记录</p>
          <ul v-else class="personal-list">
            <li v-for="item in recordPage.items" :key="item.id">
              <button @click="open(item)" :aria-pressed="selected?.id===item.id">
                <strong>{{item.content.slice(0,80)}}</strong>
                <small>{{new Date(item.occurred_at).toLocaleString()}} {{item.tags.join(' · ')}}</small>
              </button>
            </li>
          </ul>
        </section>
      </div>
    </template>
    <template v-else-if="view==='reviews'">
      <form class="form-panel" @submit.prevent="collect">
        <div class="toolbar" aria-label="回顾范围">
          <button type="button" :aria-pressed="reviewPreset==='day'" :disabled="pending" @click="choosePeriod('day')">今天</button>
          <button type="button" :aria-pressed="reviewPreset==='week'" :disabled="pending" @click="choosePeriod('week')">本周</button>
          <button type="button" :aria-pressed="reviewPreset==='custom'" :disabled="pending" @click="reviewPreset='custom'">自定义</button>
        </div>
        <div v-if="reviewPreset==='custom'" class="toolbar">
          <label>开始日期<input v-model="start" type="date" :disabled="pending" required></label>
          <label>结束日期（不含）<input v-model="end" type="date" :disabled="pending" required></label>
          <label>时区<input v-model="timezone" :disabled="pending" required></label>
        </div>
        <button v-if="reviewPreset==='custom'" class="primary" :disabled="pending">{{pending?'正在收集…':'查看回顾'}}</button>
        <p v-else-if="pending" class="motion-pending" role="status">正在准备回顾…</p>
      </form>
      <div v-if="coverage" class="form-panel">
        <h2>回顾草稿</h2>
        <p v-if="coverage==='partial'">当前仅显示部分素材，可缩小日期范围。</p>
        <p v-if="!materials.length" class="muted">此日期范围没有记录</p>
        <form v-if="materials.length" @submit.prevent="saveReview">
          <label>摘要<textarea v-model="summary" rows="4" maxlength="16000" required></textarea></label>
          <button class="primary" :disabled="pending||!canSaveReview">保存回顾</button>
          <p v-if="!canSaveReview" class="muted">日期已变化，请先更新回顾素材。</p>
        </form>
      </div>
      <section v-if="canSaveReview && materials.length" class="form-panel">
        <h2>待提炼的记录</h2>
        <p class="muted">展开来源，选择一条值得复用的记录，再编辑并提交为知识候选。</p>
        <ul class="review-sources">
          <li v-for="item in materials" :key="item.id">
            <details>
              <summary>{{item.content.trim().split(/\r?\n/,1)[0].slice(0,160)}}</summary>
              <p class="muted">{{new Date(item.occurred_at).toLocaleDateString(undefined,{timeZone:timezone})}} · 修订 {{item.revision}}</p>
              <p class="personal-text">{{item.content}}</p>
              <button :disabled="pending" @click="draftFromReviewRecord(item)">起草候选</button>
            </details>
          </li>
        </ul>
      </section>
      <div class="form-panel">
        <h2>已保存的回顾</h2>
        <ul class="personal-list"><li v-for="item in reviewItems" :key="item.id"><button @click="openReview(item)">{{item.start.slice(0,10)}} 至 {{item.end.slice(0,10)}}</button></li></ul>
        <p v-if="!reviewItems.length" class="muted">暂无回顾</p>
        <template v-if="savedReview">
          <p class="personal-text">{{savedReview.summary}}</p>
          <ul>
            <li v-for="item in savedReview.sources" :key="item.id">
              <button v-if="item.kind==='record'" class="link"
                @click="action(async()=>{const source=await post('records',{action:'read',record_id:item.id});emit('select-view','records');await open(source)},'')">{{item.id}}</button>
              <span v-else>项目任务 {{item.id}}</span>
              · 修订 {{item.revision}}{{item.changed?' · 来源有更新':''}}
            </li>
          </ul>
          <button :disabled="savedReview.sources?.some(item=>item.changed)" @click="useReview(savedReview)">提炼知识</button>
        </template>
      </div>
    </template>
    <template v-else>
      <form v-if="candidateSource" class="form-panel" @submit.prevent="createCandidate">
        <h2>新建候选</h2>
        <p class="muted">来源 · {{candidateSource.kind==='record'?'个人记录':'回顾'}} · 修订 {{candidateSource.revision}}</p>
        <label>标题<input v-model="title" maxlength="160" required></label>
        <label>结论<textarea v-model="conclusion" maxlength="16000" required rows="4"></textarea></label>
        <label>适用范围<textarea v-model="applicability" maxlength="2000" required rows="2"></textarea></label>
        <button class="primary" :disabled="pending">提交候选</button>
      </form>
      <div v-for="item in candidateItems" :key="item.id" class="form-panel">
        <h2>{{item.title}}</h2>
        <p class="personal-text">{{item.content}}</p>
        <p class="muted">适用范围 · {{item.applicability}}</p>
        <details v-if="item.sources?.length">
          <summary>查看 {{item.sources.length}} 条来源</summary>
          <ul><li v-for="source in item.sources" :key="source.id">{{source.id}} · 修订 {{source.revision}}</li></ul>
        </details>
        <div v-if="item.state==='pending'" class="toolbar">
          <button class="primary" :disabled="pending" @click="decide(item,'publish')">预览发布</button>
          <button :disabled="pending" @click="decide(item,'reject')">拒绝</button>
        </div>
        <p v-else>{{item.state==='published'?'已晋升':'已拒绝'}}</p>
      </div>
      <p v-if="!candidateSource&&!candidateItems.length" class="muted">暂无候选。可从一条个人记录提炼知识。</p>
    </template>
  </section>
</template>

<style scoped>
.personal-grid { display:grid; grid-template-columns:minmax(200px, 1fr) minmax(360px, 2fr); gap:24px; align-items:start; }
.personal-grid > form { grid-column:2; grid-row:1; }
.record-results { grid-column:1; grid-row:1; min-width:0; }
.record-results :deep(.pagination) { flex-wrap:wrap; padding:10px 0; margin-bottom:10px; }
.personal-list { margin:0; padding:0; list-style:none; display:grid; gap:8px; }
.personal-list button { display:grid; gap:5px; width:100%; text-align:left; overflow-wrap:anywhere; }
.personal-list small { color:var(--muted); }
.personal .form-panel { margin:0 0 18px; }
.personal .toolbar input[type="checkbox"] { width:auto; }
.personal-text { white-space:pre-wrap; overflow-wrap:anywhere; }
.review-sources { display:grid; gap:8px; padding-left:20px; }
.review-sources summary { cursor:pointer; overflow-wrap:anywhere; }

@media (max-width: 940px) {
  .personal-grid { grid-template-columns:minmax(0,1fr); gap:14px; }
  .personal-grid > form, .record-results { grid-column:auto; grid-row:auto; }
}
</style>
