<script setup lang="ts">
import {readDraft,removeDraft} from './drafts'
import {confirmAction} from './confirmation'
import { computed, defineAsyncComponent, onMounted, onUnmounted, ref, watch } from 'vue'
import type { WorldDrawerTarget } from './world/biomes/types'
import { astralMode, setThemePreference, themePreference, type ThemePreference } from './world/themeMode'
const themeOptions: { id: ThemePreference; label: string; title: string }[] = [
  { id: 'system', label: '自动', title: '跟随系统浅色／深色外观' },
  { id: 'light', label: '浅色', title: '青绿宣纸（浅色）' },
  { id: 'dark', label: '深色', title: '星宿宣墨（深色）' },
]
import GlobalOmnibar from './components/GlobalOmnibar.vue'
import InboxPopover from './world/InboxPopover.vue'
import { refreshWorldEcosystem, resetWorldEcosystem } from './world/data/worldStore'
import { searchDestination, type SearchHit } from './unifiedSearch'
const WorldShell = defineAsyncComponent(() => import('./world/WorldShell.vue'))
import Confirmation from './components/Confirmation.vue'
import SubmittedTask from './components/SubmittedTask.vue'
import { activities } from './activity'
import Governance from './components/Governance.vue'
import Skills from './components/Skills.vue'
import Projects from './components/Projects.vue'
import Personal from './components/Personal.vue'
import Jobs from './components/Jobs.vue'
import CallTraces from './components/CallTraces.vue'
import Knowledge from './components/Knowledge.vue'
import WikiSources from './components/WikiSources.vue'
import Settings from './components/Settings.vue'
import { personalOnly, clearFeedback, noteSession, token, api, action, failure, notice, undoAction, type Workspace } from './api'
import { startEventStream, stopEventStream } from './events'
import './theme.css'
import './style.css'
import './motion.css'
import {vArrive} from './motion'
import {readRoute,navigateTo,rememberRoute,canLeave} from './navigation'
function availableRoute(){
  const route=readRoute()
  if(personalOnly.value && (route.section==='skills'||(route.section==='world'&&route.params.get('island')==='skills'))){
    history.replaceState(null,'',route.section==='world'?'#/world':'#/personal')
    return readRoute()
  }
  return route
}
const personalMenu=[
  {id:'today',label:'今天',icon:'M4 6h16v14H4z M8 3v6 M16 3v6 M4 10h16 M8 15l2 2 5-5'},
  {id:'records',label:'个人记录',icon:'M5 4h14v16H5z M8 8h8 M8 12h8 M8 16h5'},
  {id:'reviews',label:'日周回顾',icon:'M4 6h16v14H4z M8 3v6 M16 3v6 M4 10h16 M8 14h3 M8 17h6'},
  {id:'candidates',label:'知识审核与复用',icon:'M12 3l8 4v6q0 5-8 8q-8-3-8-8V7z M8 12l3 3l5-6'},
] as const
type PersonalView = typeof personalMenu[number]['id']
const navigation=[{id:'projects',label:'项目'},{id:'jobs',label:'后台任务'},{id:'traces',label:'调用监控'},{id:'document',label:'查知识'},{id:'wiki',label:'Wiki'},{id:'wiki-sources',label:'Wiki 目录'},{id:'memory',label:'长期记忆'},{id:'governance',label:'知识治理'},{id:'skills',label:'Skill 管理'},{id:'models',label:'模型设置'},{id:'credentials',label:'连接 Agent'}] as const
if(!window.location.hash)window.history.replaceState(null,'','#/world')
const initialRoute=readRoute(),routeRevision=ref(0)
const personalViewParam=ref(initialRoute.params.get('view') || '')
const section=ref<string>(initialRoute.section),workspaces=ref<Workspace[]>([]),selected=ref(initialRoute.params.get('workspace')||''),authenticated=ref(false),status=ref<any>(null),pending=ref(''),busy=ref(false)
const projectScoped=computed(()=>['wiki','memory'].includes(section.value)||(section.value==='document'&&workspaces.value.length>0))
const personalView = computed(() => {
  return personalMenu.find(item => item.id === personalViewParam.value)?.id || 'today'
})
const sectionLabel = computed(() => section.value === 'personal'
  ? personalMenu.find(item => item.id === personalView.value)?.label
  : navigation.find(item => item.id === section.value)?.label || '管理中心')
const activityOpen=ref(false)
const omniOpen=ref(false)
const initialMode = ref<'search' | 'note'>('search')
const inboxOpen=ref(false)
const connectionState=ref<'checking'|'ready'|'failed'>('checking')
const knowledgeTabs = [
  { id: 'wiki', label: 'Wiki' },
  { id: 'memory', label: '长期记忆' },
  { id: 'wiki-sources', label: '外部目录' },
  { id: 'skills', label: 'Skill' },
] as const
const isKnowledgeHub = computed(() => ['wiki', 'memory', 'wiki-sources', 'skills'].includes(section.value))
const groups=[
  {label:'系统与工具',ids:['credentials','models','jobs','traces','governance'],advanced:true},
]
const systemToolsOpen = ref(groups[0].ids.includes(initialRoute.section))
watch(section, next => {
  if (next !== 'world' && authenticated.value) void refreshWorldEcosystem(workspaces.value)
  if (groups[0].ids.includes(next)) systemToolsOpen.value = true
}, { flush: 'post' })
function selectAdvanced(id: string) {
  navigate(id)
  if (window.matchMedia('(max-width: 700px)').matches) systemToolsOpen.value = false
}
function handleGlobalShortcut(event: KeyboardEvent) {
  if (!authenticated.value || section.value === 'world') return
  if (event.isComposing || event.defaultPrevented || document.querySelector('dialog[open]')) return
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    inboxOpen.value = false
    initialMode.value = event.shiftKey ? 'note' : 'search'
    omniOpen.value = !omniOpen.value
  }
}
function openOmniHit(hit: SearchHit) {
  exitWorld(searchDestination(hit, selected.value))
}
async function runUndo() {
  const current = undoAction.value
  if (!current) return
  undoAction.value = null
  await current.run()
}
const icons:Record<string,string>={traces:'M3 12h4l3-8 4 16 3-8h4',projects:'M3 7h7l2-3h9v16H3z',jobs:'M5 4h14v16H5z M8 8h8M8 12h8M8 16h5',document:'M5 3h10l4 4v14H5z M14 3v5h5M8 12h8M8 16h6',wiki:'M3 5q5-2 9 1q4-3 9-1v15q-5-2-9 1q-4-3-9-1z M12 6v15',memory:'M12 3a9 9 0 1 0 9 9M12 7v5l4 2', 'wiki-sources':'M3 7h7l2-3h9v16H3z M7 12h10M7 16h6',governance:'M12 3l8 4v6q0 5-8 8q-8-3-8-8V7z M8 12l3 3l5-6',skills:'M13 2L4 14h7l-1 8l10-13h-7z',models:'M4 6h16M4 12h16M4 18h16M8 3v6M16 9v6M10 15v6',credentials:'M8 3v6M16 3v6M5 9h14v3a7 7 0 0 1-14 0z M12 19v3'}
async function refresh(){const collected:Workspace[]=[];let cursor='';do{const value=await api('/workspaces?limit=100'+(cursor?'&after='+cursor:''));collected.push(...value.items);cursor=value.next_cursor||''}while(cursor);workspaces.value=collected;const desired=readRoute().params.get('workspace');if(desired&&collected.some(w=>w.workspace_id===desired))selected.value=desired;else if(!collected.some(w=>w.workspace_id===selected.value))selected.value=collected[0]?.workspace_id||''}
let acceptedHash=window.location.hash
async function restoreRoute(){if(!await canLeave()){history.replaceState(null,'',acceptedHash||'#/projects');return}const route=availableRoute();if(route.section!==section.value&&!undoAction.value)clearFeedback();section.value=route.section;personalViewParam.value=route.params.get('view')||'';const id=route.params.get('workspace');if(id&&workspaces.value.some(w=>w.workspace_id===id))selected.value=id;routeRevision.value++;acceptedHash=window.location.hash}
function chooseProject(id:string){navigateTo(section.value,{...Object.fromEntries(readRoute().params),workspace:id,page:1,item:''})}
function navigate(id:string){navigateTo(id,{workspace:selected.value})}
function navigatePersonal(view:PersonalView) {
  navigateTo('personal', {workspace:selected.value, view})
}
function enterWorld() {
  navigateTo('world', {workspace:selected.value})
}
function exitWorld(target?: WorldDrawerTarget) {
  if (!target) {
    navigateTo('personal', {workspace:selected.value, view:personalView.value})
    return
  }
  const ws = target.workspace || selected.value
  if (target.section === 'personal') {
    navigateTo('personal', {workspace:ws, view:target.personalView || 'today'})
  } else {
    navigateTo(target.section, {workspace:ws})
  }
}
watch(selected,id=>{rememberRoute({workspace:id});acceptedHash=window.location.hash})
function rememberAccepted(){acceptedHash=window.location.hash}
onMounted(()=>{window.addEventListener('hashchange',restoreRoute);window.addEventListener('mc:route-state',rememberAccepted);window.addEventListener('keydown',handleGlobalShortcut)})
onUnmounted(()=>{window.removeEventListener('hashchange',restoreRoute);window.removeEventListener('mc:route-state',rememberAccepted);window.removeEventListener('keydown',handleGlobalShortcut);stopEventStream()})
async function login(){busy.value=true;token.value=pending.value;noteSession.value=crypto.randomUUID();await action(async()=>{await refresh();authenticated.value=true;pending.value='';startEventStream()},'已连接管理服务');if(!authenticated.value)token.value='';busy.value=false}
async function logout(){
  if(!await canLeave())return
  const key='mc:world:note:'+noteSession.value
  if(readDraft(key)&&!await confirmAction('退出后本次连接的速记草稿将被清除。','清除草稿并退出',{title:'还有未保存的速记',cancel:'保留草稿',destructive:true}))return
  removeDraft(key)
  noteSession.value=''
  omniOpen.value=false
  inboxOpen.value=false
  stopEventStream()
  resetWorldEcosystem()
  clearFeedback()
  activities.value=[]
  token.value=pending.value=''
  authenticated.value=false
  workspaces.value=[]
}
async function connect() {
  connectionState.value='checking'
  try {
    status.value=await api('/service/status')
    personalOnly.value=status.value.profile==='personal'
    section.value=availableRoute().section
    acceptedHash=window.location.hash
    if (status.value.auth_mode==='local') {
      await refresh()
      authenticated.value=true
      startEventStream()
      if (section.value !== 'world') void refreshWorldEcosystem(workspaces.value)
    }
    connectionState.value='ready'
  } catch {
    connectionState.value='failed'
  }
}
onMounted(connect)
</script>
<style scoped>
@media (min-width: 701px) {
  aside > nav {
    min-height: 0;
    overflow-y: auto;
    align-content: start;
  }
}
details.nav-group { display: block; margin: 0; }
details.nav-group > summary { cursor: pointer; }
details.nav-group button { width: 100%; }
.nav-items { display: grid; gap: 4px; }
.sub-strip { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 16px; }
.sub-strip button { padding: 6px 13px; border-radius: 999px; border: 1px solid var(--line); background: var(--surface); color: var(--ink-secondary); font-size: 13px; cursor: pointer; }
.sub-strip button.current { background: var(--accent-fill); border-color: var(--accent-fill); color: #fff; font-weight: 600; }
.header-controls { display: flex; align-items: center; gap: 8px; }
.theme-switch { display: inline-flex; align-items: center; padding: 2px; border-radius: 999px; border: 1px solid var(--line-control); background: var(--surface-alt); gap: 1px; }
.theme-switch button { border: 0; border-radius: 999px; padding: 3px 9px; font-size: 11.5px; font-weight: 500; background: transparent; color: var(--muted); line-height: 1.4; }
.theme-switch button:hover:not(.active) { color: var(--ink); background: transparent; }
.theme-switch button.active, .theme-switch button.active:hover { background: var(--surface-raised); color: var(--accent); font-weight: 600; box-shadow: 0 1px 3px color-mix(in srgb, var(--overlay-shadow) 45%, transparent); }
.theme-pill { border-radius: 999px; padding: 5px 11px; font-size: 12px; font-weight: 600; border: 1px solid var(--line-control); background: var(--surface); color: var(--ink-secondary); }
.theme-pill.world-jump { background: var(--accent-fill); border-color: var(--accent-fill); color: #fff; }
.shortcut-hint { margin-left: auto; font-size: 11px; opacity: 0.65; font-family: ui-monospace, SFMono-Regular, monospace; }
.group-current > summary { color: var(--accent); }
.recent-activities { position: relative; margin: 0; }
.recent-activities > summary { cursor: pointer; }
.activity-panel {
  position: absolute; z-index: 8; right: 0; top: 100%; width: min(620px, 90vw);
  max-height: 70vh; overflow: auto; padding: 0 12px; background: var(--surface);
  border: 1px solid var(--line); border-radius: 12px; box-shadow: 0 8px 24px var(--overlay-shadow);
}
.message { pointer-events: none; z-index: 60; }
.message button { pointer-events: auto; }
.world-connecting { position: fixed; inset: 0; display: grid; place-items: center; background: var(--surface-alt); color: var(--ink); font-size: 14px; letter-spacing: 0.04em; }
@media (max-width: 700px) {
  aside { position: relative; z-index: 9; }
  aside > nav { flex-wrap: wrap; overflow: visible; }
  div.nav-group > .nav-items { display: flex; }
  aside > nav details.nav-group,
  aside > nav details.nav-group[open] { flex: 0 0 96px; width: 96px; }
  details.nav-group > summary { display: list-item; padding: 9px 12px; margin: 0; white-space: nowrap; }
  details.nav-group[open] > .nav-items {
    position: absolute; left: 16px; right: 16px; top: calc(100% - 12px);
    padding: 10px; background: var(--surface); border: 1px solid var(--line); border-radius: 10px;
  }
}
</style>
<template><Confirmation/>
<div v-if="section==='world'&&connectionState==='checking'" class="world-connecting" role="status">正在展卷连接…</div>
<WorldShell v-else-if="section==='world'&&authenticated" :workspaces="workspaces" :selected="selected" :local-auth="status?.auth_mode==='local'" @exit2d="exitWorld" @select-workspace="chooseProject($event)" @refresh-workspaces="action(refresh,'')"/>
<div v-else class="shell"><aside><div class="brand"><span class="logo">M</span>Memory Center</div><nav aria-label="主导航">
  <div class="nav-group" role="group" aria-label="常用空间">
    <button :class="{current:section==='personal'}" :aria-current="section==='personal'?'page':undefined" :disabled="!authenticated" @click="navigatePersonal(personalView)">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16v14H4z M8 3v6 M16 3v6 M4 10h16 M8 15l2 2 5-5"/></svg>今天
    </button>
    <button :disabled="!authenticated" @click="initialMode='note'; inboxOpen=false; omniOpen=true">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20l1-5L17 3l4 4L9 19z M14 6l4 4"/></svg>随手记<span class="shortcut-hint">⇧⌘K</span>
    </button>
    <button :class="{current:section==='document'}" :aria-current="section==='document'?'page':undefined" :disabled="!authenticated" @click="navigate('document')">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="icons.document"/></svg>查知识<span class="shortcut-hint">⌘K</span>
    </button>
    <button :class="{current:section==='projects'}" :aria-current="section==='projects'?'page':undefined" :disabled="!authenticated" @click="navigate('projects')">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="icons.projects"/></svg>项目
    </button>
    <button :class="{current:isKnowledgeHub}" :aria-current="isKnowledgeHub?'page':undefined" :disabled="!authenticated" @click="navigate('wiki')">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="icons.wiki"/></svg>知识库
    </button>
    <button :disabled="!authenticated" @click="enterWorld">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l9 4.5-9 4.5-9-4.5z M3 12l9 4.5 9-4.5 M3 16.5l9 4.5 9-4.5"/></svg>3D 群岛
    </button>
  </div>
  <component v-for="group in groups" :key="group.label" :is="group.advanced?'details':'div'" class="nav-group"
    :open="group.advanced ? systemToolsOpen : undefined"
    :class="{ 'group-current': group.advanced&&group.ids.includes(section) }"
    @toggle="group.advanced && (systemToolsOpen = ($event.target as HTMLDetailsElement).open)">
    <component :is="group.advanced?'summary':'div'" class="nav-label">{{group.label}}</component>
    <div class="nav-items">
    <button v-for="id in group.ids" :key="id"
      :class="{current:section===id}" :aria-current="section===id?'page':undefined"
      @click="selectAdvanced(id)" :disabled="!authenticated">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="icons[id]"/></svg>{{navigation.find(item=>item.id===id)?.label}}
    </button>
    </div>
  </component></nav><div class="sidebar-bottom"><span :class="['state',status?.ready?'active':'paused']">{{status?.ready?'服务就绪':connectionState==='failed'?'连接失败':'连接中'}}</span><small>{{status?.version}}</small><button v-if="authenticated&&status?.auth_mode!=='local'" @click="logout">退出管理</button></div></aside><main>
<p v-if="connectionState==='checking'" role="status">正在连接 Memory Center…</p>
<section v-else-if="connectionState==='failed'" class="page-title">
  <div><h1>无法连接 Memory Center</h1><p>请检查服务是否已启动。</p></div>
  <button class="primary" @click="connect">重新连接</button>
</section>
<template v-else-if="!authenticated"><div class="page-title"><div><h1>连接管理服务</h1><p>输入本机服务的管理员令牌，管理项目与知识空间。</p></div></div><form class="form-panel login" @submit.prevent="login"><label>管理员令牌<input type="password" v-model="pending" autocomplete="off" required aria-label="管理员令牌"></label><p class="muted">令牌位于服务数据目录的 admin-token 文件。仅保存在当前页面内存中，刷新后需重新输入。</p><button class="primary" :disabled="busy">{{busy?'正在连接…':'连接'}}</button></form></template><template v-else><div class="app-header"><div><span class="header-brand">山水书院</span><span class="header-divider">/</span><span>{{sectionLabel}}</span></div><div class="header-controls"><span class="scope-pill">{{projectScoped?'项目空间':section==='personal'?'个人空间':section==='document'?'个人与全局检索':'全局管理'}}</span><InboxPopover v-model:open="inboxOpen" :workspaces="workspaces" variant="header"/><div class="theme-switch" role="radiogroup" aria-label="界面外观"><button v-for="opt in themeOptions" :key="opt.id" type="button" role="radio" :aria-checked="themePreference===opt.id" :class="{active:themePreference===opt.id}" :title="opt.id==='system'?`${opt.title}（当前：${astralMode?'深色':'浅色'}）`:opt.title" @click="setThemePreference(opt.id)">{{opt.label}}</button></div><button type="button" class="theme-pill world-jump" @click="enterWorld">返回 3D 山水</button>
  <details class="recent-activities" v-if="activities.length" @toggle="activityOpen=($event.target as HTMLDetailsElement).open">
    <summary>后台活动 · {{activities.length}}</summary>
    <div v-if="activityOpen" class="activity-panel">
      <SubmittedTask v-for="item in activities" :key="item.type+item.task.id" :task="item.task" :type="item.type"
        dismissible @dismiss="activities=activities.filter(entry=>entry!==item)"/>
    </div>
  </details></div></div>
<GlobalOmnibar :initial-mode="initialMode" v-model:open="omniOpen" :workspaces="workspaces" :selected="selected" :local-auth="status?.auth_mode==='local'" mode="modal" @select-hit="openOmniHit"/><div v-if="projectScoped" class="workspace-bar"><label>当前项目<select :value="selected" @change="chooseProject(($event.target as HTMLSelectElement).value)"><option v-for="workspace in workspaces" :key="workspace.workspace_id" :value="workspace.workspace_id">{{workspace.name}}{{workspace.status==='paused'?'（已暂停）':''}}</option><option v-if="!workspaces.length" value="">尚无项目</option></select></label><span>MCP <code>/mcp</code></span></div><div v-if="section==='personal'" class="sub-strip" role="tablist" aria-label="个人空间视图">
  <button v-for="item in personalMenu" :key="item.id" role="tab" :aria-selected="personalView===item.id" :class="{current:personalView===item.id}" @click="navigatePersonal(item.id)">{{item.label}}</button>
</div>
<div v-else-if="isKnowledgeHub" class="sub-strip" role="tablist" aria-label="知识库视图">
  <button v-for="tab in knowledgeTabs.filter(t=>!personalOnly||t.id!=='skills')" :key="tab.id" role="tab" :aria-selected="section===tab.id" :class="{current:section===tab.id}" @click="navigate(tab.id)">{{tab.label}}</button>
</div>
<div class="route-view" v-arrive:heading="[section, personalView, projectScoped ? selected : null].join(':')"><Projects v-if="section==='projects'" :workspaces="workspaces" :selected="selected" @select="chooseProject($event)" @refresh="action(refresh,'')"/><Personal v-else-if="section==='personal'" :workspaces="workspaces" :view="personalView" @select-view="navigatePersonal"/><Jobs :key="'jobs'+routeRevision" v-else-if="section==='jobs'" @storage="navigate('projects')"/><CallTraces v-else-if="section==='traces'" :workspaces="workspaces"/><Governance v-else-if="section==='governance'"/><Skills v-else-if="section==='skills'"/><WikiSources v-else-if="section==='wiki-sources'" :workspaces="workspaces"/><Knowledge v-else-if="section==='document'||section==='wiki'||section==='memory'" :key="section+selected+routeRevision" :workspace="workspaces.some(w=>w.workspace_id===selected&&w.status==='active')?selected:''" :kind="section as 'document'|'wiki'|'memory'"/><Settings v-else-if="section==='models'||section==='credentials'" :key="section" :section="section as 'models'|'credentials'" :workspaces="workspaces" :local="status?.auth_mode==='local'"/></div></template>
</main></div>
<Transition name="feedback">
  <div v-if="failure||notice" :class="['message',failure?'error':'success']">
    <span class="message-icon" aria-hidden="true">
      <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
        <path v-if="failure" d="M10 5.5v5m0 3h.01"/><path v-else d="m5.5 10 3 3 6-6"/>
        <circle cx="10" cy="10" r="8"/>
      </svg>
    </span>
    <span :role="failure?'alert':'status'" v-arrive:replace="failure||notice">{{failure||notice}}</span>
    <button v-if="!failure&&undoAction" @click="runUndo">{{undoAction.label}}</button>
    <button @click="failure='';notice='';undoAction=null" aria-label="关闭消息">关闭</button>
  </div>
</Transition></template>
