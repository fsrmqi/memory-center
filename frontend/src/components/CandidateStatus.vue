<script setup lang="ts">
import {ref} from 'vue'
import {api, action} from '../api'
import {confirmAction} from '../confirmation'

const status = {current:'已发布 · 可复用',needs_review:'待复核 · 暂停复用',withdrawn:'已撤回',superseded:'已有替代版本'}
const labels = {success:'验证成功',failure:'验证失败',counterexample:'发现反例',not_applicable:'场景不适用',unverified:'未验证',withdraw:'撤回',reaffirm:'复核通过',supersede:'使用新版'}
type Feedback = {outcome:keyof typeof labels; note:string; at:string; revision:number}
type Entry = {id:string;revision:number;validity:string;reusable:boolean;last_feedback?:Feedback;evidence:{changed:boolean;root_count:number;warnings:string[]}}
const props = defineProps<{item:Entry; alternatives: {id:string;title:string}[]}>()
const emit = defineEmits<{updated:[entry:Entry]}>()
const choice = ref<keyof typeof labels>('success')
const note = ref(''), replacement = ref(''), busy = ref(false)
const history = ref<Feedback[]>()
function request(fields:object){
  return api('/personal/candidates','POST',{candidate_id:props.item.id,revision:props.item.revision,...fields})
}
function inspect(){
  return action(async()=>{
    const latest=await request({action:'read'})
    history.value=latest.feedback
    emit('updated', latest)
  },'')
}
async function submit(){
  if(busy.value)return
  const key=choice.value
  const op=['withdraw','reaffirm','supersede'].includes(key)?key:'feedback'
  if(op!=='feedback'&&!await confirmAction('将变更此条知识的复用状态，历史记录仍保留。',labels[key],
    {title:'确认'+labels[key]+'？',cancel:'返回',destructive:key==='withdraw'}))return
  busy.value=true
  try{
    await action(async()=>{
      const result=await request({action:op,note:note.value,outcome:op==='feedback'?key:'',
        replacement_id:op==='supersede'?replacement.value:''})
      emit('updated',result)
      note.value=''
      choice.value='success'
      history.value=undefined
    },'已保存复用记录')
  }finally{busy.value=false}
}
</script>
<template>
  <strong>{{status[item.validity as keyof typeof status]}}</strong>
  <p v-if="item.last_feedback" class="muted">最近一次 · {{labels[item.last_feedback.outcome]}} {{item.last_feedback.note}}</p>
  <details>
    <summary>复用反馈与复核</summary>
    <form v-if="['current','needs_review'].includes(item.validity)" @submit.prevent="submit">
      <label>复用结果<select v-model="choice">
        <option v-for="key in (['success','failure','counterexample','not_applicable','unverified'] as const)" :key="key" :value="key">{{labels[key]}}</option>
        <option v-if="item.validity==='needs_review'&&!item.evidence.changed" value="reaffirm">复核通过，恢复使用</option>
        <option v-if="alternatives.length" value="supersede">使用新版</option>
        <option value="withdraw">撤回</option>
      </select></label>
      <label v-if="choice==='supersede'">替代知识<select required v-model="replacement"><option value="">请选择</option>
        <option v-for="other in alternatives" :key="other.id" :value="other.id">{{other.title}}</option>
      </select></label>
      <label>说明<textarea v-model="note" maxlength="2000" rows="2" :required="!['success','not_applicable'].includes(choice)" placeholder="记录验证条件、结果或复核依据"/></label>
      <button :disabled="busy">保存反馈</button>
    </form>
    <button @click="inspect" :disabled="busy">查看最近 20 条记录</button>
    <p v-if="history&&!history.length" class="muted">还没有复用记录。</p>
    <p v-for="event in history" :key="event.revision">{{new Date(event.at).toLocaleString()}} · {{labels[event.outcome]}} {{event.note}}</p>
  </details>
</template>
