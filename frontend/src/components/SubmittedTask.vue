<script setup lang="ts">
import {vArrive} from '../motion'
import {onUnmounted,ref,watch} from 'vue'
import {api,states} from '../api'
import {navigateTo} from '../navigation'
const props=defineProps<{task:any;type:'index'|'knowledge';dismissible?:boolean}>()
const emit=defineEmits<{dismiss:[]}>()
const current=ref<any>(props.task),error=ref(''),busy=ref(false)
let sequence=0
async function update(){
  const id=current.value.id,seq=++sequence
  try{
    const value=props.type==='knowledge'?await api('/knowledge-tasks/'+id):(await api('/jobs?q='+encodeURIComponent(id)+'&page_size=10')).items.find((item:any)=>item.id===id)
    if(seq===sequence){if(value)current.value=value;error.value=value?'':'任务记录已不存在'}
  }catch{if(seq===sequence)error.value='暂时无法更新进度，可打开后台任务查看。'}
}
async function control(operation:'cancel'|'retry') {
  if(busy.value)return
  busy.value=true
  const ticket=++sequence
  try{
    const value=await api('/'+(props.type==='knowledge'?'knowledge-tasks':'jobs')+'/'+current.value.id+'/'+operation,'POST')
    if(ticket===sequence){current.value=value;error.value=''}
  }catch(problem){
    if(ticket===sequence)error.value=problem instanceof Error?problem.message:'任务状态已变化，请打开后台任务查看。'
  }finally{busy.value=false}
}
watch(()=>props.task,()=>{sequence++;current.value=props.task;error.value='';void update()},{immediate:true})
const timer=setInterval(()=>{if(!busy.value&&['queued','running'].includes(current.value.status))void update()},3000)
onUnmounted(()=>{sequence++;clearInterval(timer)})
</script>
<template>
  <section class="submitted-task" aria-label="后台任务进度">
    <div role="status">
      <strong v-arrive="current.status" :class="{'motion-pending':['queued','running'].includes(current.status)}">{{type==='index'?'准备项目查询':current.kind==='refresh'?'更新知识':'整理知识'}} · {{states[current.status]||current.status}}</strong>
      <p>{{error||current.message||current.detail||(current.status==='succeeded'?'已完成，可查看结果。':current.status==='failed'?'任务未完成，可查看原因后重试。':current.status==='cancelled'?'已取消，可重新运行。':'任务在后台处理，你可以继续操作。')}}</p>
    </div>
    <div class="actions">
      <button @click="navigateTo('jobs',{type,task:current.id,workspace:current.workspace_id})">{{current.status==='succeeded'?'查看结果':current.status==='failed'?'查看原因':'查看进度'}}</button>
      <button v-if="['queued','running'].includes(current.status)" :disabled="busy" @click="control('cancel')">取消任务</button>
      <button v-if="['failed','cancelled','interrupted'].includes(current.status)" :disabled="busy" @click="control('retry')">重试</button>
      <button v-if="dismissible" @click="emit('dismiss')">收起</button>
    </div>
  </section>
</template>
<style scoped>.submitted-task{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:16px 20px;margin:12px 0;background:var(--surface-hover);border:1px solid var(--line-accent);border-radius:12px}.submitted-task p{margin:6px 0 0;color:var(--muted)}.submitted-task button{white-space:nowrap}</style>
