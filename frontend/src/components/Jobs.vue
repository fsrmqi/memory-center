<script setup lang="ts">
import {personalOnly} from '../api'
import {vArrive} from '../motion'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { api, action, failure, notice, states, type Item } from '../api'
import Pagination from './Pagination.vue'
import {readDraft,storeDraft,removeDraft} from '../drafts'
import {confirmAction} from '../confirmation'
import {readRoute,rememberRoute,routeNumber,leaveGuards} from '../navigation'
import KnowledgeGovernance from './KnowledgeGovernance.vue'
const emit = defineEmits<{ storage: [] }>()
const route=readRoute()
const detailPanel=ref<HTMLElement|null>(null)
const taskType=ref(route.params.get('type')==='knowledge'?'knowledge':'index'),detail=ref<any>(null),preview=ref<any>(null),previewTitle=ref(''),previewContent=ref('')
const fixes:Record<string,string>={manual_retry:'处理原因后手动重试',check_model:'检查模型连接与配置',inspect_storage:'检查图数据库及磁盘',inspect_resources:'检查目录权限和可用内存'}
const previewPage=ref(1),previewPages=computed(()=>Math.max(1,Math.ceil((detail.value?.preview_ids?.length||0)/10))),visiblePreviews=computed(()=>(detail.value?.preview_ids||[]).slice((previewPage.value-1)*10,previewPage.value*10))
const clock=ref(Date.now()),pending=ref(new Set<string>())
const maintenanceBusy=ref(''),maintenanceNote=ref('')
const active=(item:any)=>['queued','running'].includes(item.status)
function timestamp(value:string){const date=new Date(value);return value&&Number.isFinite(date.getTime())?date.toLocaleString('zh-CN',{hour12:false}):'—'}
function duration(item:any){if(!item.started_at)return '未开始';const start=Date.parse(item.started_at),end=item.finished_at?Date.parse(item.finished_at):active(item)?clock.value:NaN;if(!Number.isFinite(start)||!Number.isFinite(end))return '结束时间未记录';const seconds=Math.max(0,Math.floor((end-start)/1000));return `${Math.floor(seconds/3600)} 小时 ${Math.floor(seconds%3600/60)} 分 ${seconds%60} 秒`}
function terminalTime(item:any){return item.finished_at?timestamp(item.finished_at):active(item)?'未结束':'未记录'}
let detailSequence=0
async function inspect(item:Item){if(!await leaveReview())return;const request=++detailSequence,kind=taskType.value;previewPage.value=1;preview.value=null;rememberRoute({task:item.id,type:kind});const result=kind==='knowledge'?await api(`/knowledge-tasks/${item.id}`):item;if(request===detailSequence&&kind===taskType.value){detail.value=result;await nextTick();if(request===detailSequence)detailPanel.value?.scrollIntoView({block:'start'})}}
async function closeDetails(){if(!await leaveReview())return;detailSequence++;detail.value=null;preview.value=null;rememberRoute({task:''})}
async function viewPreview(id:string){if(!await leaveReview())return;const task=detail.value;if(!task)return;const draft=await api(`/workspaces/${task.workspace_id}/organize/${id}`);if(detail.value?.id!==task.id)return;preview.value=draft;const saved=readDraft(reviewKey());previewTitle.value=saved?.revision===draft.revision?saved.title:draft.title;previewContent.value=saved?.revision===draft.revision?saved.content:draft.content}
async function applyPreview(){await action(async()=>{await api(`/workspaces/${detail.value.workspace_id}/organize/${preview.value.id}/apply`,'POST',{revision:preview.value.revision,title:previewTitle.value,content:previewContent.value});removeDraft(reviewKey());preview.value=null},preview.value?.kind==='memory'?'整理结果已保存，记忆需另行确认':'整理结果已保存')}
watch(taskType,()=>{detailSequence++;detail.value=null;preview.value=null;rememberRoute({type:taskType.value});action(()=>load(1),'')})
const page=ref(routeNumber('page',1)),pageSize=ref(routeNumber('size',10,[10,20,50])),pages=ref(1),total=ref(0),filter=ref(route.params.get('q')||''),status=ref(route.params.get('status')||''),appliedFilter=ref(route.params.get('q')||''),appliedStatus=ref(route.params.get('status')||''),loading=ref(false)
let sequence=0
async function load(target=page.value){const request=++sequence;loading.value=true;try{const data=await api((taskType.value==='knowledge'?'/knowledge-tasks?':'/jobs?')+new URLSearchParams({page:String(target),page_size:String(pageSize.value),q:appliedFilter.value,status:appliedStatus.value}));if(request!==sequence)return;items.value=data.items;void resolveProjects(data.items);if(detail.value){const fresh=data.items.find((i:Item)=>i.id===detail.value.id);if(fresh)detail.value=fresh}page.value=data.page;pages.value=data.pages;total.value=data.total;rememberRoute({page:data.page,size:pageSize.value,q:appliedFilter.value,status:appliedStatus.value,type:taskType.value})}finally{if(request===sequence)loading.value=false}}
async function applyFilter(){appliedFilter.value=filter.value;appliedStatus.value=status.value;await action(()=>load(1),'')}
const items = ref<Item[]>([])
const projectNames=ref<Record<string,string>>({})
async function resolveProjects(rows:Item[]){await Promise.all([...new Set(rows.map(row=>row.workspace_id))].filter(id=>id&&!projectNames.value[id]).map(async id=>{try{const project=await api(`/workspaces/${id}`);projectNames.value[id]=project.name}catch{projectNames.value[id]=id}}))}
const phases:Record<string,string>={queued:'等待调度',scheduling:'任务调度',scanning:'扫描源码',chunking:'源码分块',parsing:'解析代码',relations:'解析调用关系',services:'服务专用分析',knowledge:'读取知识',embedding:'向量化',publishing:'发布索引'}
const detailIndex=computed(()=>detail.value?items.value.findIndex(i=>i.id===detail.value.id):-1)
function stepDetail(offset:number){const next=items.value[detailIndex.value+offset];if(next)void inspect(next)}
const phaseSteps=computed(()=>{
  const d=detail.value
  if(!d)return []
  const events:Array<{phase:string;started_at:string;elapsed_seconds?:number}>=Array.isArray(d.events)?d.events:[]
  return events.map((ev,idx)=>{
    const isLast=idx===events.length-1
    const state=d.status==='succeeded'?'done':d.status==='failed'&&isLast?'failed':(active(d)&&isLast)?'running':'done'
    const nextEv=events[idx+1]
    const segSec=(nextEv&&typeof nextEv.elapsed_seconds==='number'&&typeof ev.elapsed_seconds==='number')
      ?Math.max(0,nextEv.elapsed_seconds-ev.elapsed_seconds)
      :null
    const summary=segSec!==null
      ?`第 ${ev.elapsed_seconds??0} 秒开始 · 耗时 ${segSec.toFixed(segSec<10?1:0)} 秒`
      :`第 ${ev.elapsed_seconds??0} 秒开始`
    return {
      key:`${ev.phase}-${idx}`,
      phase:ev.phase,
      title:phases[ev.phase]||ev.phase,
      state,
      summary,
      at:timestamp(ev.started_at),
    }
  })
})
const detailProgress=computed(()=>{
  const d=detail.value
  if(!d)return 0
  if(d.status==='succeeded')return 100
  const val=Number(d.progress||0)
  return Number.isFinite(val)?Math.min(100,Math.max(0,Math.round(val))):0
})
const detailStatusClass=computed(()=>{
  const s=detail.value?.status
  if(s==='succeeded')return 'succeeded'
  if(s==='failed'||s==='interrupted')return 'failed'
  if(s==='running'||s==='queued')return 'running'
  return ''
})
const detailCompletedCount=computed(()=>phaseSteps.value.filter(s=>s.state==='done').length)
const units:Record<string,string>={files:'文件',services:'服务',chunks:'分块',items:'条目'}
async function refresh() {
  await action(async () => { await load() }, '任务状态已更新')
}
async function operation(item: Item, op: string) {
  if(pending.value.has(item.id))return
  pending.value.add(item.id)
  try{await action(async () => {
    await api(`/${taskType.value==='knowledge'?'knowledge-tasks':'jobs'}/${item.id}/${op}`, 'POST')
    await load()
  },op==='retry'?'已创建新任务；失败后仍需手动重试':'已请求取消；上一代索引保留')}finally{pending.value.delete(item.id)}
}
async function remove(item: Item) {
  if(pending.value.has(item.id)||!await confirmAction('删除后无法恢复这一条任务记录。已生成的索引仍可使用。','删除记录',{title:'删除任务记录？',cancel:'保留记录',destructive:true}))return
  pending.value.add(item.id)
  try{await action(async () => {
    await api(`/jobs/${item.id}`, 'DELETE')
    await load()
  }, '任务已删除；旧索引可在项目存储治理中预览后清理')}finally{pending.value.delete(item.id)}
}
function prune() {
  emit('storage')
}
async function maintain(kind:'initialize'|'validate') {
  if(maintenanceBusy.value)return
  maintenanceBusy.value=kind
  maintenanceNote.value=''
  failure.value=''
  notice.value=''
  const tool=kind==='validate'?'assistant_admin':'assistant_knowledge'
  try{
    const result=await api('/governance/'+tool,'POST',{parameters:{action:kind}})
    if(kind==='validate'){
      const issues=(result.broken_count||0)+(result.frontmatter_issue_count||0)+(result.boundary_issue_count||0)+(result.governance_issue_count||0)
      maintenanceNote.value=result.ok?'知识库校验通过。':`校验发现 ${issues} 个问题。页面内容没有改动。`
    }else maintenanceNote.value='知识索引已更新。'
    notice.value=maintenanceNote.value
  }catch(error){
    notice.value=''
    failure.value=error instanceof Error?error.message:'操作失败'
  }finally{maintenanceBusy.value=''}
}
let timer: ReturnType<typeof setInterval>
onMounted(() => {
  action(async()=>{await load();const id=route.params.get('task');if(id){const task=taskType.value==='knowledge'?await api('/knowledge-tasks/'+encodeURIComponent(id)):(await api('/jobs?q='+encodeURIComponent(id)+'&page_size=10')).items.find((i:Item)=>i.id===id);if(task)await inspect(task);else throw new Error('任务记录已不存在，请查看任务列表')}},'')
  timer = setInterval(async () => {
    clock.value=Date.now()
    const hasActive = items.value.some(active)
    try { if(!loading.value && hasActive) await load() } catch { /* 轮询失败不打断页面 */ }
  }, 3000)
})
onUnmounted(() => {sequence++;clearInterval(timer)})
function reviewKey(){return `memory-center:task-review:${detail.value?.workspace_id}:${preview.value?.id}`}
const reviewDirty=computed(()=>!!preview.value&&(previewTitle.value!==preview.value.title||previewContent.value!==preview.value.content))
watch([previewTitle,previewContent],()=>{if(reviewDirty.value)noticeReview.value=storeDraft(reviewKey(),{title:previewTitle.value,content:previewContent.value,revision:preview.value.revision})?'':'浏览器无法保留整理稿，请及时保存。'})
const noticeReview=ref('')
function leaveReview(){return !reviewDirty.value||!noticeReview.value||confirmAction('浏览器未能保存草稿，离开后可能无法恢复。','仍要离开',{title:'离开当前页面？',cancel:'继续编辑',destructive:true})}
function unloadReview(event:BeforeUnloadEvent){if(reviewDirty.value&&noticeReview.value){event.preventDefault();event.returnValue=''}}
leaveGuards.add(leaveReview);window.addEventListener('beforeunload',unloadReview)
onUnmounted(()=>{leaveGuards.delete(leaveReview);window.removeEventListener('beforeunload',unloadReview)})
async function switchTaskType(event:Event){const next=(event.target as HTMLSelectElement).value;if(await leaveReview())taskType.value=next;else (event.target as HTMLSelectElement).value=taskType.value}
</script>
<template>
  <div class="page-title">
    <div><h1>后台任务</h1><p>查看后台进度，或继续处理需要重试的任务。</p></div>
    <div class="actions">
      <button @click="refresh">刷新</button>
      <button @click="prune">项目存储治理</button>
    </div>
  </div>
  <details class="form-panel maintenance">
    <summary>知识库维护</summary>
    <p class="muted">更新受管 Wiki 的全文索引，或检查链接和文首信息。只在这里做，不改页面内容。</p>
    <div class="actions">
      <button :disabled="!!maintenanceBusy" @click="maintain('initialize')">{{maintenanceBusy==='initialize'?'正在更新知识索引…':'更新知识索引'}}</button>
      <button :disabled="!!maintenanceBusy" @click="maintain('validate')">{{maintenanceBusy==='validate'?'正在校验知识库…':'校验知识库'}}</button>
    </div>
    <p v-if="maintenanceNote" role="status">{{maintenanceNote}}</p>
  </details>
  <label>任务类型<select :value="taskType" @change="switchTaskType"><option value="index">项目索引</option><option value="knowledge">知识任务</option></select></label>
  <form v-if="items.length||appliedFilter||appliedStatus" class="toolbar" @submit.prevent="applyFilter"><input v-model="filter" aria-label="筛选任务" placeholder="搜索任务或项目 ID"><select v-model="status" aria-label="任务状态" @change="applyFilter"><option value="">全部状态</option><option v-for="s in ['queued','running','succeeded','failed','cancelled','interrupted']" :key="s" :value="s">{{states[s]}}</option></select><button>筛选</button></form>
  <div v-if="items.length" class="table-wrap">
    <table>
      <thead>
        <tr><th>任务</th><th>项目</th><th>状态</th><th>进度</th><th>时间与耗时</th><th>操作</th></tr>
      </thead>
      <tbody>
        <tr v-for="item in items" :key="item.id">
          <td class="mono">{{item.id}}<small class="error" v-if="item.error">{{item.error}} {{item.message}}</small></td>
          <td class="task-project"><strong>{{projectNames[item.workspace_id]||item.workspace_id}}</strong><small class="mono">{{projectNames[item.workspace_id]||'项目'}}</small></td>
          <td><span class="state">{{taskType==='knowledge'&&item.status==='running'?(item.operation==='governance'?'治理中':item.kind==='refresh'?'刷新中':'整理中'):states[item.status||'']}}</span></td>
          <td><template v-if="taskType==='knowledge'">{{item.operation==='governance'?'智能治理':item.kind==='refresh'?'知识刷新':'内容整理'}} · {{item.completed}} / {{item.total}} {{item.operation==='governance'&&item.phase!=='summarizing'?'对来源':item.kind==='refresh'?'分块':'条来源'}} · {{item.preview_ids?.length||0}} 个生成预览</template><template v-else-if="item.status==='succeeded'">已完成 · 100%<small v-if="item.incremental?.fast_path" class="job-tag"> · 零拷贝复用</small><small v-if="item.budget_warnings?.length" class="job-warn-tag"> · {{item.budget_warnings.length}} 项健康提示</small></template><template v-else-if="item.progress_scope==='phase'"><strong>{{phases[item.phase]||item.phase}}</strong><div><progress v-if="item.total" max="100" :value="item.progress"></progress><progress v-else-if="item.status==='running'" max="100"></progress> {{item.total ? `${item.completed} / ${item.total} ${units[item.unit]||''} · 阶段 ${item.progress}%` : `${item.completed||0} ${units[item.unit]||''} · 总量待确定`}}</div><small>{{item.detail}}</small><small v-if="item.started_at">已用时 {{Math.max(0,Math.round((Date.parse(item.finished_at||new Date().toISOString())-Date.parse(item.started_at))/1000))}} 秒</small></template><template v-else>旧任务阶段记录 · {{item.progress}}%</template></td>
          <td class="task-time"><small>开始：{{item.started_at?timestamp(item.started_at):'未开始'}}</small><small>结束：{{terminalTime(item)}}</small><strong>处理：{{duration(item)}}</strong></td>
          <td class="actions"><button :aria-expanded="detail?.id===item.id" @click="inspect(item)">详情</button>
            <button v-if="['queued','running'].includes(item.status||'')" :disabled="pending.has(item.id)" @click="operation(item,'cancel')">取消</button>
            <button v-if="['failed','cancelled','interrupted'].includes(item.status||'')" :disabled="pending.has(item.id)" @click="operation(item,'retry')">重试</button>
            <details v-if="taskType==='index'&&['failed','cancelled','interrupted'].includes(item.status||'')" class="row-more">
              <summary>更多操作</summary>
              <button class="danger" :disabled="pending.has(item.id)" @click="remove(item)">删除</button>
            </details>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
  <Pagination v-if="pages>1" :page="page" :page-size="pageSize" :total="total" :pages="pages" label="后台任务" :busy="loading" @change="action(()=>load($event),'')" @size="pageSize=$event;action(()=>load(1),'')"/>
  <section v-if="detail" ref="detailPanel" class="form-panel job-timeline-card">
    <div class="jt-topbar">
      <div class="jt-title-group">
        <h2 v-arrive="detail.id">{{projectNames[detail.workspace_id]||detail.workspace_id||'任务详情'}}</h2>
        <span class="jt-sub">{{taskType==='knowledge'?'知识任务':'索引任务'}}</span>
      </div>
      <div v-if="detailIndex>=0&&items.length>1" class="jt-switcher" aria-label="切换任务">
        <button type="button" :disabled="detailIndex<=0" aria-label="上一条任务" @click="stepDetail(-1)">‹</button>
        <span>{{detailIndex+1}} / {{items.length}}</span>
        <button type="button" :disabled="detailIndex>=items.length-1" aria-label="下一条任务" @click="stepDetail(1)">›</button>
      </div>
      <button @click="closeDetails">关闭</button>
    </div>

    <div class="jt-overview">
      <div class="jt-overview-head">
        <span class="jt-overview-label">进度</span>
        <span :class="['jt-pill',detailStatusClass]">{{states[detail.status||'']||detail.status}}</span>
      </div>
      <div class="jt-progress-row">
        <div class="jt-track"><div :class="['jt-fill',detailStatusClass]" :style="{width:detailProgress+'%'}"></div></div>
        <strong class="jt-percent">{{detailProgress}}%</strong>
      </div>
      <div class="jt-overview-foot">
        <span>
          <template v-if="phaseSteps.length">{{detailCompletedCount}} / {{phaseSteps.length}} 阶段已记录</template>
          <template v-else-if="detail.status==='succeeded'">已完成</template>
          <template v-else>{{phases[detail.phase]||detail.phase||'等待调度'}}</template>
          <template v-if="detail.incremental?.fast_path"> · 零拷贝复用</template>
          <template v-else-if="detail.incremental"> · {{{full:'完整构建',incremental:'增量构建',unchanged:'复用基线'}[detail.incremental.mode as string]}}</template>
        </span>
        <span>已用时间：{{duration(detail)}}</span>
      </div>
    </div>

    <p v-if="detail.measurements?.over_budget" role="status">本次索引阶段合计 {{ (detail.measurements.measured_ms / 1000).toFixed(2) }} 秒，超过 {{ detail.measurements.target_ms / 1000 }} 秒目标。</p>
    <p v-if="detail.retention?.removed">已自动清理 {{ detail.retention.removed }} 个历史索引。</p>
    <p v-if="detail.retention?.error" role="status">{{ detail.retention.error }}</p>
    <div v-if="detail.budget_warnings?.length" class="budget-warnings" role="status">
      <strong>性能与存储健康提示</strong>
      <ul><li v-for="(w,idx) in detail.budget_warnings" :key="w.code||idx">{{w.message}}</li></ul>
    </div>

    <div v-if="detail.diagnostics" class="jt-error-box">
      <p class="error">{{detail.diagnostics.code}} · {{phases[detail.diagnostics.phase]||detail.diagnostics.phase}} · 诊断标识 {{detail.diagnostics.trace_id}}</p>
      <p v-for="fix in detail.diagnostics?.supported_fixes||[]" :key="fix" class="muted">{{fixes[fix]||fix}}</p>
    </div>

    <ul v-if="phaseSteps.length" class="jt-steps" aria-label="阶段进度时间线">
      <li v-for="step in phaseSteps" :key="step.key" class="jt-step">
        <span :class="['jt-step-icon',step.state]" aria-hidden="true">{{step.state==='done'?'✓':step.state==='failed'?'✕':'•'}}</span>
        <div class="jt-step-body">
          <div class="jt-step-title">
            <strong>{{step.title}}</strong>
          </div>
          <div class="jt-step-meta">
            <span :class="['jt-step-pill',step.state]">{{step.state==='done'?'已完成':step.state==='failed'?'失败':'进行中'}}</span>
            <span class="jt-step-desc">{{step.summary}}</span>
          </div>
        </div>
        <span class="jt-step-time">{{step.at}}</span>
      </li>
    </ul>

    <div v-if="detail.incremental||detail.service_metrics" class="jt-tags">
      <span v-if="detail.incremental" class="jt-tag">复用 {{detail.incremental.reused_services?.length||0}} 服务 · 分析 {{detail.incremental.changed_services?.length||0}} 服务</span>
      <span v-if="detail.incremental" class="jt-tag">新增 {{detail.incremental.added_files}} / 修改 {{detail.incremental.modified_files}} / 删除 {{detail.incremental.deleted_files}} 文件</span>
      <span v-if="detail.service_metrics?.unique_java_files" class="jt-tag">Java 缓存命中 {{(Number(detail.service_metrics.java_cache_hit_rate||0)*100).toFixed(1)}}%</span>
      <span v-if="detail.service_metrics?.timing_ms?.pipeline_total" class="jt-tag">构图 {{(Number(detail.service_metrics.timing_ms.pipeline_total)/1000).toFixed(1)}} 秒</span>
      <span v-if="detail.service_metrics?.timing_ms?.generation_publish" class="jt-tag">发布 {{(Number(detail.service_metrics.timing_ms.generation_publish)/1000).toFixed(1)}} 秒</span>
    </div>

    <details class="jt-tech-details">
      <summary>技术详情（时间、标识与模型指标）</summary>
      <p class="mono">{{detail.id}}</p>
      <div class="task-summary">
        <p>创建时间：{{timestamp(detail.created_at)}}</p>
        <p>开始时间：{{detail.started_at?timestamp(detail.started_at):'未开始'}}</p>
        <p>结束时间：{{terminalTime(detail)}}</p>
        <p>总处理时间：{{duration(detail)}}</p>
      </div>
      <p v-if="detail.model_metrics" class="muted">嵌入请求 {{detail.model_metrics.requests}} 次 · 请求累计耗时 {{Number(detail.model_metrics.request_seconds).toFixed(2)}} 秒（并发时可大于阶段耗时） · 输入 Token {{detail.model_metrics.input_tokens??'未提供完整用量'}}</p>
      <p v-if="detail.duplicate_groups?.length">发现 {{detail.duplicate_groups.length}} 组重复来源，原文保留。</p>
    </details>

    <button v-for="id in detail.operation==='governance'?[]:visiblePreviews" :key="id" @click="viewPreview(id)">审阅 {{id}}</button>
  <KnowledgeGovernance v-if="!personalOnly&&detail.operation==='governance'" :workspace="detail.workspace_id" :kind="detail.kind"/><div v-if="detail.operation!=='governance'&&previewPages>1" class="actions"><button :disabled="previewPage===1" @click="previewPage--">上一页预览</button><span>{{previewPage}} / {{previewPages}}</span><button :disabled="previewPage===previewPages" @click="previewPage++">下一页预览</button></div><p v-if="noticeReview" class="error">{{noticeReview}}</p><form v-if="preview" @submit.prevent="applyPreview"><h3>整理预览 · {{preview.model}}</h3><p class="muted">{{preview.sources.length}} 条来源；来源修订变化后不能保存。模型耗时 {{preview.metrics?.duration_seconds??'未提供'}} 秒，输入／输出 Token {{preview.metrics?.input_tokens??'未提供'}} / {{preview.metrics?.output_tokens??'未提供'}}</p><label>标题<input v-model="previewTitle" required maxlength="200"></label><label>正文<textarea v-model="previewContent" required rows="12" maxlength="200000"></textarea></label><button v-if="preview.status==='preview'" class="primary">确认保存整理结果</button><p v-else>此预览已保存。</p></form></section>
  <p v-if="!items.length" class="empty">{{appliedFilter||appliedStatus?'没有匹配的任务，可清除筛选后查看。':taskType==='knowledge'?(personalOnly?'还没有知识刷新任务。':'还没有知识任务，可在 Wiki 或记忆页面启动整理或智能治理。'):'还没有索引任务，可在项目页面启动索引。'}}</p>
</template>

<style scoped>
.task-project small{display:block;margin-top:6px;color:var(--muted)}.actions button{white-space:nowrap;flex-shrink:0}td.actions{min-width:150px}.row-more{display:inline-block}.row-more[open]{display:grid;gap:4px}.row-more summary{cursor:pointer}.maintenance{margin:0 0 18px}.form-panel{max-width:none;width:100%;box-sizing:border-box}.task-time{min-width:225px;white-space:nowrap}.task-time small{display:block;line-height:1.8}.task-time strong{font-size:12px}.task-summary{display:grid;grid-template-columns:1fr 1fr;gap:0 24px;background:var(--surface-alt);padding:12px 20px;border-radius:12px;margin-top:10px}.task-summary p{margin:6px 0}.job-tag{color:var(--positive);font-weight:500}.job-warn-tag{color:var(--caution);font-weight:500}.budget-warnings{margin:12px 0;padding:12px 16px;border-radius:10px;background:var(--caution-surface);color:var(--caution);font-size:13px}.budget-warnings ul{margin:6px 0 0;padding-left:18px}
.job-timeline-card{display:grid;gap:16px}
.jt-topbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.jt-title-group{flex:1;min-width:180px}
.jt-title-group h2{margin:0;font-size:17px;font-family:"Songti SC","STSong","Noto Serif SC","PingFang SC",serif}
.jt-sub{font-size:12px;color:var(--muted)}
.jt-switcher{display:inline-flex;align-items:center;gap:10px;font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums}
.jt-switcher button{padding:3px 10px;font-size:16px;line-height:1.2}
.jt-overview{border:1px solid var(--line);border-radius:14px;background:var(--surface-alt);padding:16px 18px;display:grid;gap:12px}
.jt-overview-head,.jt-overview-foot{display:flex;align-items:center;justify-content:space-between;gap:12px;font-size:12px;color:var(--muted);flex-wrap:wrap}
.jt-overview-label{font-size:13px;font-weight:600;color:var(--ink)}
.jt-pill,.jt-step-pill{display:inline-flex;align-items:center;padding:2px 9px;border-radius:999px;font-size:11px;font-weight:600;background:var(--surface-hover);color:var(--ink-secondary)}
.jt-pill.succeeded,.jt-step-pill.done{background:var(--positive-surface);color:var(--positive)}
.jt-pill.running,.jt-step-pill.running{background:var(--caution-surface);color:var(--caution)}
.jt-pill.failed,.jt-step-pill.failed{background:var(--negative-surface);color:var(--negative)}
.jt-progress-row{display:flex;align-items:center;gap:14px}
.jt-track{flex:1;height:10px;border-radius:999px;background:var(--line);overflow:hidden}
.jt-fill{height:100%;border-radius:999px;background:var(--accent-fill);transition:width 260ms ease}
.jt-fill.succeeded{background:var(--positive)}
.jt-fill.running{background:var(--caution)}
.jt-fill.failed{background:var(--negative)}
.jt-percent{font-size:26px;line-height:1;font-variant-numeric:tabular-nums;color:var(--ink)}
.jt-error-box{padding:10px 14px;border-radius:10px;background:var(--negative-surface);border:1px solid var(--negative-line)}
.jt-error-box p{margin:4px 0}
.jt-steps{list-style:none;margin:0;padding:0;display:grid;gap:8px}
.jt-step{display:flex;align-items:center;gap:12px;padding:10px 12px;border:1px solid var(--line);border-radius:11px;background:var(--surface-raised)}
.jt-step-icon{width:22px;height:22px;border-radius:50%;display:grid;place-items:center;font-size:12px;font-weight:700;flex-shrink:0;background:var(--surface-hover);color:var(--muted)}
.jt-step-icon.done{background:var(--positive-surface);color:var(--positive)}
.jt-step-icon.running{background:var(--caution-surface);color:var(--caution)}
.jt-step-icon.failed{background:var(--negative-surface);color:var(--negative)}
.jt-step-body{flex:1;min-width:0;display:grid;gap:4px}
.jt-step-title strong{font-size:14px;color:var(--ink)}
.jt-step-meta{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.jt-step-desc{font-size:12px;color:var(--muted)}
.jt-step-time{font-size:11px;color:var(--muted);white-space:nowrap;font-variant-numeric:tabular-nums}
.jt-tags{display:flex;flex-wrap:wrap;gap:6px}
.jt-tag{font-size:11px;padding:3px 9px;border-radius:999px;background:var(--surface-alt);border:1px solid var(--line);color:var(--ink-secondary)}
.jt-tech-details{margin-top:0}
.jt-tech-details summary{cursor:pointer;font-size:12px;color:var(--muted)}
@media(max-width:700px){.jt-step{flex-wrap:wrap}.jt-step-time{width:100%;padding-left:34px}.jt-percent{font-size:21px}}
</style>
