<script setup lang="ts">
import {closeDialog,dialogIsClosing,vArrive} from '../motion'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { action, api, states, type Workspace } from '../api'
import { confirmAction } from '../confirmation'
import { showActivity } from '../activity'
import { navigateTo, routeHash } from '../navigation'
import Pagination from './Pagination.vue'
import SceneVisits from './SceneVisits.vue'
import StorageUsage from './StorageUsage.vue'
import ProjectSync from './ProjectSync.vue'
import { usePagination } from '../pagination'
const detailsOpen=ref(false), detailsLoaded=ref(false)
const props = defineProps<{ workspaces: Workspace[]; selected: string }>()
const emit = defineEmits<{ refresh: []; select: [id:string] }>()
const filter = ref(''), status = ref(''), editing = ref<Workspace|null>(null), form = ref(false)
const engine = ref('auto'), settingsRevision = ref(0)
const embeddingMode = ref('off'), embeddingRevision = ref(0)
const dialog = ref<HTMLDialogElement>()
const pathField = ref<HTMLInputElement>()
let scanTimer:ReturnType<typeof setTimeout> | undefined
let scanSequence = 0
const scanFeedback = ref<{ state: 'loading'|'ready'|'error'; message: string }>()
const inferredName = computed(() => root.value.trim().replace(/[\\/]+$/, '').split(/[\\/]/).pop()?.slice(0,120) || '')
const name = ref(''), root = ref(''), preview = ref<any>(null), busy = ref(false)
const indexing = ref(new Set<string>())
const pausedProject = ref<Workspace>()
const preparationError = ref<Record<string,string>>({})
const filtered=computed(()=>props.workspaces.filter(w=>(!status.value||w.status===status.value)&&(w.name+w.root).toLowerCase().includes(filter.value.toLowerCase())))
const projectPager=usePagination(()=>filtered.value)
const freshness=ref<Record<string,any>>({})
const freshLabels:Record<string,string>={config_changed:'项目配置需更新',unchecked:'源码待核对',current:'源码未变，可直接查询',changed:'源码已变化',not_indexed:'尚未准备',baseline_required:'待更新基线',error:'需要处理'}
const preparationLabels:Record<string,string>={queued:'正在准备查询',running:'正在准备查询',not_indexed:'尚未准备',failed:'需要处理',stale:'旧内容仍可查询'}
let freshnessSequence=0, freshnessTimer:ReturnType<typeof setInterval>
async function loadFreshness() {
  const seq=++freshnessSequence
  const workspace_ids=projectPager.rows.value.map(row=>row.workspace_id)
  if(!workspace_ids.length)return
  let rows: [string,any][]
  try { rows=Object.entries(await api('/sync-status','POST',{workspace_ids})) }
  catch {
    if (seq===freshnessSequence) for (const id of workspace_ids) delete freshness.value[id]
    return
  }
  if (seq!==freshnessSequence) return
  let changed=false
  for (const [id,value] of rows) {
    if (!value) { delete freshness.value[id]; continue }
    const previous=freshness.value[id]
    if (value.last_success_at && previous?.last_success_at!==value.last_success_at) changed=true
    freshness.value[id]=value
  }
  if (changed) emit('refresh')
}
function needsUpdate(item:Workspace) {
  return item.index_status==='ready' && ['changed','baseline_required','config_changed'].includes(freshness.value[item.workspace_id]?.state)
}
function projectStatus(item:Workspace) {
  const current=freshness.value[item.workspace_id]
  if (item.status==='paused') return '已暂停'
  if (current?.schedule_state==='pending'||indexing.value.has(item.workspace_id)) return '正在准备查询'
  if (preparationError.value[item.workspace_id]||current?.schedule_state==='blocked') return '需要处理'
  if (item.index_status==='ready'&&!current?.state) return '源码待核对'
  return preparationLabels[item.index_status||'']||freshLabels[current?.state]||states[item.index_status||'not_indexed']
}
watch(()=>projectPager.rows.value.map(row=>row.workspace_id).join(','),()=>{void loadFreshness()},{immediate:true})
onMounted(()=>{freshnessTimer=setInterval(()=>{if(!document.hidden)void loadFreshness()},15000)})
onUnmounted(()=>{freshnessSequence++;clearInterval(freshnessTimer)})
const serviceFilter=ref('')
const servicePager=usePagination(()=>props.workspaces.find(w=>w.workspace_id===props.selected)?.services.filter(s=>(s.name+s.service_id+s.path+s.type).toLowerCase().includes(serviceFilter.value.toLowerCase()))||[])
watch([filter,status],projectPager.reset)
watch(()=>props.selected,()=>{serviceFilter.value='';servicePager.reset()})
watch(serviceFilter,servicePager.reset)
async function closeForm() {
  if (busy.value || dialogIsClosing(dialog.value)) return
  clearTimeout(scanTimer)
  scanSequence++
  await closeDialog(dialog.value)
  form.value = false
  preview.value = null
}
async function open(item?:Workspace) {
  editing.value = item || null
  name.value = item?.name || ''
  root.value = item?.root || ''
  preview.value = null
  engine.value = 'auto'
  settingsRevision.value = 0
  embeddingMode.value = item ? 'inherit' : 'off'
  embeddingRevision.value = 0
  scanFeedback.value = undefined
  form.value = true
  await nextTick()
  dialog.value?.showModal()
  pathField.value?.focus()
  if (!item) return
  busy.value = true
  try {
    await action(async()=>{
      const [analysis,vectors] = await Promise.all([
        api(`/workspaces/${item.workspace_id}/analysis-settings`),
        api(`/workspaces/${item.workspace_id}/embedding-settings`),
      ])
      engine.value = analysis.engine
      settingsRevision.value = analysis.revision
      embeddingMode.value = vectors.mode
      embeddingRevision.value = vectors.revision
    },'')
  } finally { busy.value = false }
}
watch(root, path => {
  const sequence = ++scanSequence
  clearTimeout(scanTimer)
  preview.value = null
  scanFeedback.value = undefined
  if (!form.value || editing.value || !path.trim()) return
  scanTimer = setTimeout(async()=>{
    scanFeedback.value = {state:'loading',message:'正在识别项目…'}
    try {
      const result = await api('/workspaces/preview','POST',{root:path.trim()})
      if (sequence!==scanSequence) return
      preview.value = result
      scanFeedback.value = {state:'ready',message:'目录已识别。添加后会在后台准备查询。'}
    } catch(error) {
      if (sequence===scanSequence) {
        scanFeedback.value = {state:'error',message:error instanceof Error ? error.message : '无法读取此目录'}
      }
    }
  },350)
})
onUnmounted(()=>{clearTimeout(scanTimer);scanSequence++})
async function save() {
  if (busy.value || dialogIsClosing(dialog.value)) return
  busy.value = true
  const item = editing.value
  const startIndex = !item
  let registered: Workspace | undefined
  try {
    await action(async()=>{
      registered = await api(item?'/workspaces/'+item.workspace_id:'/workspaces',item?'PATCH':'POST',
        item?{name:name.value.trim(),revision:item.revision,...(root.value!==item.root?{root:root.value.trim()}:{})}
          :{name:name.value.trim()||inferredName.value,root:root.value.trim()})
      const id = registered!.workspace_id
      // 收起表单，后续失败由项目行恢复，避免重复登记。
      await closeDialog(dialog.value)
      form.value = false
      emit('select',id)
      emit('refresh')
      try {
        if (item || engine.value!=='auto')
          await api(`/workspaces/${id}/analysis-settings`,'PUT',{engine:engine.value,revision:settingsRevision.value})
        if (item || embeddingMode.value!=='inherit')
          await api(`/workspaces/${id}/embedding-settings`,'PUT',{mode:embeddingMode.value,revision:embeddingRevision.value})
        if (startIndex) {
          const task = await api(`/workspaces/${id}/index`,'POST')
          showActivity(task,'index')
          freshness.value[id]={...freshness.value[id],schedule_state:'pending',last_job_id:task.id}
          delete preparationError.value[id]
        }
      } catch(error) {
        preparationError.value[id] = error instanceof Error ? error.message : '请在项目中重试。'
      } finally {emit('refresh')}
    },item?'项目已更新':'项目已添加')
  } finally { busy.value = false }
}
async function toggle(item:Workspace) {
  const paused = item.status==='paused'
  await action(async()=>{
    const updated:Workspace = await api(`/workspaces/${item.workspace_id}/${paused?'resume':'pause'}`,'POST',{revision:item.revision})
    pausedProject.value = paused ? undefined : updated
    emit('refresh')
  }, paused?'项目已恢复':'项目已暂停，可随时恢复')
}
async function remove(item:Workspace) {
  if(!await confirmAction(`将停止查询「${item.name}」。源码和服务数据仍会保留。`,'移除项目',
    {title:'移除这个项目？',cancel:'保留项目',destructive:true})) return
  await action(async()=>{
    await api(`/workspaces/${item.workspace_id}?revision=${item.revision}`,'DELETE')
    emit('refresh')
  },'项目已移除')
}
async function index(item:Workspace) {
  if(indexing.value.has(item.workspace_id))return
  indexing.value.add(item.workspace_id)
  try {
    await action(async()=>{
      try {
        const task = await api(`/workspaces/${item.workspace_id}/index`,'POST')
        showActivity(task,'index')
        freshness.value[item.workspace_id]={...freshness.value[item.workspace_id],schedule_state:'pending',last_job_id:task.id}
        delete preparationError.value[item.workspace_id]
        emit('refresh')
      } catch(error) {
        preparationError.value[item.workspace_id] = error instanceof Error ? error.message : '请重试准备查询。'
        throw error
      }
    },'已开始准备查询，可在后台查看进度')
  } finally {indexing.value.delete(item.workspace_id)}
}
</script>
<template>

  <div class="page-title"><div><h1>项目管理</h1><p>管理接入的项目、服务划分与源码索引。</p></div><button class="primary" @click="open()">添加项目</button></div>
  <SceneVisits
    v-if="selected && workspaces.some(w => w.workspace_id === selected)"
    :target="{ section: 'projects', workspace: selected }"
    :label="workspaces.find(w => w.workspace_id === selected)?.name || '当前项目'"
    variant="strip"
    show-jobs-tab
    @open-traces="navigateTo('traces', { workspace: selected })"
    @open-jobs="navigateTo('jobs', { workspace: selected })"
  />
  <div v-if="workspaces.length" class="toolbar"><input v-model="filter" aria-label="搜索项目" placeholder="搜索项目名称或目录"><select v-model="status" aria-label="项目状态"><option value="">全部状态</option><option value="active">已接入</option><option value="paused">已暂停</option></select></div>
  <div v-if="pausedProject" class="toolbar" role="status">
    <span>已暂停「{{pausedProject.name}}」</span><button @click="toggle(pausedProject)">撤销</button>
  </div>
  <div v-if="projectPager.total.value" class="table-wrap"><table><thead><tr><th>项目</th><th>源码目录</th><th>服务数</th><th>状态</th><th>索引</th><th>操作</th></tr></thead><tbody><tr v-for="item in projectPager.rows.value" :key="item.workspace_id" :class="{selected:item.workspace_id===selected}"><td><button class="link" @click="emit('select',item.workspace_id)">{{item.name}}</button></td><td class="path">{{item.root}}</td><td>{{item.services.length}}</td><td><span :class="['state',item.status]">{{states[item.status]}}</span></td><td class="project-freshness"><strong>{{projectStatus(item)}}</strong><small v-if="freshness[item.workspace_id]?.changed_files">变化 {{freshness[item.workspace_id].changed_files}} 文件</small><small v-if="freshness[item.workspace_id]?.checked_at">检查于 {{new Date(freshness[item.workspace_id].checked_at).toLocaleString('zh-CN')}}</small><small v-if="freshness[item.workspace_id]?.last_success_at">索引于 {{new Date(freshness[item.workspace_id].last_success_at).toLocaleString('zh-CN',{hour12:false})}}</small><small v-if="freshness[item.workspace_id]?.last_job_id&&!['watching','disabled'].includes(freshness[item.workspace_id]?.schedule_state)">
        <a :href="routeHash('jobs',{type:'index',task:freshness[item.workspace_id].last_job_id,workspace:item.workspace_id})">{{freshness[item.workspace_id].schedule_state==='blocked'?'查看原因':'查看进度'}}</a>
      </small></td><td class="actions"><a v-if="item.status==='active'&&item.index_status==='ready'" :href="routeHash('document',{workspace:item.workspace_id})">查项目</a>
      <small v-if="preparationError[item.workspace_id]" role="status">后续准备未完成。{{preparationError[item.workspace_id]}}</small>
      <button v-if="item.status==='active'&&(!['ready','queued','running'].includes(item.index_status||'')||needsUpdate(item))&&freshness[item.workspace_id]?.schedule_state!=='pending'" :disabled="indexing.has(item.workspace_id)" @click="index(item)">{{preparationError[item.workspace_id]||freshness[item.workspace_id]?.schedule_state==='blocked'?'重试准备':item.index_status==='stale'||needsUpdate(item)?'更新查询内容':'准备查询'}}</button>
      <details class="project-actions"><summary>更多操作</summary>
        <button v-if="item.status==='active'&&item.index_status==='ready'&&!needsUpdate(item)" :disabled="indexing.has(item.workspace_id)" @click="index(item)">重新索引</button>
        <button @click="toggle(item)">{{item.status==='paused'?'恢复项目':'暂停项目'}}</button>
        <button @click="open(item)">编辑项目</button>
        <button class="danger" @click="remove(item)">移除项目</button>
      </details></td></tr></tbody></table></div>
  <Pagination v-if="projectPager.pages.value>1" :page="projectPager.page.value" :page-size="projectPager.pageSize.value" :total="projectPager.total.value" :pages="projectPager.pages.value" label="项目列表" @change="projectPager.page.value=$event" @size="projectPager.pageSize.value=$event;projectPager.reset()"/>
  <p v-if="!projectPager.total.value" class="empty">{{workspaces.length?'没有匹配的项目，请调整筛选条件。':'添加一个源码目录，即可准备项目查询。'}}</p>

  <details v-if="selected&&workspaces.some(w=>w.workspace_id===selected)" class="project-details" @toggle="detailsOpen=($event.target as HTMLDetailsElement).open;detailsLoaded = detailsLoaded || detailsOpen">
  <summary>项目详情和高级设置</summary>
  <ProjectSync :visible="detailsOpen" v-if="detailsLoaded&&workspaces.some(w=>w.workspace_id===selected&&w.status==='active')" :key="selected" :workspace="selected" @checked="loadFreshness"/>
  <StorageUsage v-if="detailsLoaded&&workspaces.find(w=>w.workspace_id===selected)" :workspace-id="selected" :name="workspaces.find(w=>w.workspace_id===selected)!.name"/>
  <section v-if="workspaces.find(w=>w.workspace_id===selected)" class="detail"><h2>服务划分</h2><input v-model="serviceFilter" aria-label="筛选服务" placeholder="搜索服务名称、类型或路径"><p class="muted">索引代际：{{workspaces.find(w=>w.workspace_id===selected)?.generation||'尚未建立'}}</p><table><thead><tr><th>服务名称</th><th>服务 ID</th><th>类型</th><th>相对路径</th></tr></thead><tbody><tr v-for="service in servicePager.rows.value" :key="service.service_id"><td>{{service.name}}</td><td class="mono">{{service.service_id}}</td><td>{{service.type}}</td><td>{{service.path}}</td></tr></tbody></table><Pagination :page="servicePager.page.value" :page-size="servicePager.pageSize.value" :total="servicePager.total.value" :pages="servicePager.pages.value" label="服务划分" @change="servicePager.page.value=$event" @size="servicePager.pageSize.value=$event;servicePager.reset()"/><p class="muted">源码目录只读，索引和记忆保存在服务数据目录。</p></section>
  </details>
  <dialog ref="dialog" v-if="form" :aria-label="editing?'编辑项目':'添加项目'" @cancel.prevent="closeForm"><form @submit.prevent="save"><h2>{{editing?'编辑项目':'添加项目'}}</h2><label>项目目录<input ref="pathField" v-model="root" required placeholder="填写服务可访问的目录"
      :disabled="busy||!!editing&&editing.status!=='paused'"></label>
    <p v-if="scanFeedback" :role="scanFeedback.state==='error'?'alert':'status'"
      :class="{'motion-pending':scanFeedback.state==='loading','error':scanFeedback.state==='error'}"
      v-arrive="scanFeedback.state">
      {{scanFeedback.message}}<span v-if="preview?.services?.length"> 已发现 {{preview.services.length}} 个服务。</span>
    </p>
    <p v-if="editing&&editing.status!=='paused'" class="muted">暂停项目后可更换目录。</p>
    <details :open="Boolean(editing)">
      <summary>{{editing?'项目设置':'自定义名称和高级设置'}}</summary>
      <label>项目名称<input v-model="name" :placeholder="inferredName" maxlength="120" :disabled="busy"></label>
      <label>影响分析引擎<select v-model="engine" :disabled="busy"><option value="auto">自动选择</option><option value="generic">通用多语言分析</option><option value="java">Java / Spring 专用分析</option></select></label>
      <label>向量化范围<select v-model="embeddingMode" :disabled="busy"><option value="off">关键词与代码分析</option><option value="inherit">跟随全局模型配置</option><option value="knowledge">仅 Wiki 与记忆</option><option value="all">源码、Wiki 与记忆</option></select></label>
      <p class="muted">选择远程模型时，相关内容会发送至你配置的模型服务。</p>
    </details>
      <div class="dialog-actions">
      <button type="button" :disabled="busy" @click="closeForm">取消</button>
      <button class="primary" :disabled="busy||!root.trim()||!(name.trim()||inferredName)||(!editing&&scanFeedback?.state!=='ready')">{{busy?'正在保存…':editing?'保存项目':'添加项目'}}</button>
    </div></form></dialog>
</template>

<style scoped>.project-freshness{min-width:150px}.project-freshness small{display:block;margin-top:6px;color:var(--muted);font-size:12px}.project-freshness .error{color:var(--negative)}.project-details{margin-top:24px}.project-actions{display:inline-block}.project-actions[open]{display:grid;gap:4px}.project-actions summary,.project-details summary{cursor:pointer}</style>
