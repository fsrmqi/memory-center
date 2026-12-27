<script setup lang="ts">
import {onMounted,onUnmounted,ref,watch} from 'vue'
import {api,action} from '../api'
const emit=defineEmits<{checked:[]}>()
const props=defineProps<{workspace:string;visible?:boolean}>()
const settings=ref<any>(null),state=ref<any>(null),busy=ref(false),loading=ref(false)
const labels:Record<string,string>={config_changed:'项目配置需更新',unchecked:'尚未检查',current:'上次检查一致',changed:'源码已变化',not_indexed:'待建立索引',baseline_required:'待更新增量基线',error:'检查失败',waiting_capacity:'等待队列空位',pending:'索引已排队或运行',blocked:'自动调度已停止',disabled:'自动同步已关闭',watching:'等待源码变化'}
let sequence=0,timer:ReturnType<typeof setInterval>
const inspecting=ref(false)
async function load() {
  const ticket=++sequence
  const base='/workspaces/'+props.workspace
  loading.value=true
  try {
    const [configuration,status]=await Promise.all([api(base+'/sync-settings'),api(base+'/sync-status')])
    if(ticket!==sequence)return
    settings.value=configuration
    state.value=status
    emit('checked')
  } finally {
    if(ticket===sequence)loading.value=false
  }
}
async function inspectVisibleProject() {
  if (!props.visible || document.hidden || inspecting.value || loading.value || busy.value) return
  const current=state.value
  if (!current?.last_success_at || current.enabled || current.schedule_state!=='disabled' || current.state==='error') return
  if (current.state!=='unchecked' && Date.now()-Date.parse(current.checked_at)<300000) return
  const ticket=sequence
  inspecting.value=true
  try {
    const result=await api('/workspaces/'+props.workspace+'/sync-check?inspect_only=true','POST')
    if (ticket===sequence) {
      state.value=result
      emit('checked')
    }
  } finally {
    if (ticket===sequence) inspecting.value=false
  }
}
async function save(){busy.value=true;await action(async()=>{settings.value=await api(`/workspaces/${props.workspace}/sync-settings`,'PUT',{enabled:settings.value.enabled,interval_seconds:settings.value.interval_seconds,debounce_seconds:settings.value.debounce_seconds,revision:settings.value.revision});await load()},'自动同步设置已保存');busy.value=false}
async function check(){if(busy.value)return;busy.value=true;const w=props.workspace;await action(async()=>{const result=await api(`/workspaces/${w}/sync-check`,'POST');if(w===props.workspace){state.value=result;emit('checked')}},'源码检查完成');busy.value=false}
function date(value:string){return value?new Date(value).toLocaleString('zh-CN',{hour12:false}):'尚无记录'}
watch(()=>props.workspace,()=>{
  sequence++
  inspecting.value=false
  settings.value=null
  state.value=null
  action(async()=>{await load(); await inspectVisibleProject()},'')
},{immediate:true})
watch(()=>props.visible,visible=>{if(visible) void action(inspectVisibleProject,'')})
onMounted(()=>{timer=setInterval(async()=>{if(document.hidden||props.visible===false||inspecting.value||busy.value||loading.value||!props.workspace)return;try{const w=props.workspace,data=await api(`/workspaces/${w}/sync-status`);if(w===props.workspace&&!inspecting.value&&!busy.value)state.value=data}catch{}},5000)})
onUnmounted(()=>{sequence++;clearInterval(timer)})
</script>
<template>
<section class="sync-panel" v-if="settings"><div class="panel-heading"><div><h2>源码同步与索引状态</h2><p>开启后检测源码变化，等待修改稳定后自动提交增量索引。</p></div><button @click="check" :disabled="busy||inspecting">{{inspecting?'正在核对源码…':busy?'处理中…':'检查源码变化'}}</button></div>
<div class="sync-status" v-if="state"><strong>{{labels[state.state]||state.state}}</strong><span>{{labels[state.schedule_state]||state.schedule_state}}</span><span v-if="state.changed_files!==null&&state.changed_files!==undefined">变化 {{state.changed_files}} 文件</span><span>上次成功：{{date(state.last_success_at)}}</span><span>上次检查：{{date(state.checked_at)}}</span></div>
<p v-if="state?.error||state?.schedule_state==='blocked'" class="error">{{state.error||'上次索引失败、取消或中断；处理原因后手动索引成功，才会恢复自动调度。'}}</p>
<form class="sync-controls" @submit.prevent="save"><label class="check"><input v-model="settings.enabled" type="checkbox" aria-label="启用项目自动同步" :disabled="busy">启用自动同步</label><label>检查间隔（秒）<input v-model.number="settings.interval_seconds" type="number" min="10" max="86400" required :disabled="busy"></label><label>修改稳定等待（秒）<input v-model.number="settings.debounce_seconds" type="number" min="1" max="3600" required :disabled="busy"></label><button class="primary" :disabled="busy||inspecting">保存同步设置</button></form>
<p class="muted">展开详情时核对已索引项目的源码，五分钟内复用检查结果。自动同步默认关闭。失败不会自动重试；暂停项目会停止自动调度。关闭同步只停止后续调度，已提交的任务可在后台任务中取消。旧索引首次重建后建立增量基线。</p></section>
</template>
<style scoped>.sync-panel{background:var(--surface);border:1px solid var(--line-accent);border-radius:16px;padding:24px;margin:20px 0}.sync-status{display:flex;flex-wrap:wrap;gap:12px 24px;padding:16px;background:var(--surface-alt);border-radius:10px}.sync-status span{color:var(--muted);font-size:13px}.sync-controls{display:flex;gap:20px;align-items:end;margin:20px 0}.sync-controls label:not(.check){width:200px}.sync-controls .check{align-self:center;margin:0}.sync-controls button{white-space:nowrap}</style>
