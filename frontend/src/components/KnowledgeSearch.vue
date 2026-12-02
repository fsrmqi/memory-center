<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {api} from '../api'

type Hit = {key:string;title:string;location?:string;excerpt?:string;wikiPath?:string}
type Group = {label:string;hits:Hit[];error?:string;pending?:boolean}

const props=defineProps<{workspace:string}>()
const query=ref('')
const queryUsed=ref('')
const busy=ref(false)
const groups=ref<Group[]>([])
const opened=ref<{key:string;text:string}>()
let sequence=0
let openSequence=0
const allEmpty=computed(()=>groups.value.length>0&&groups.value.every(group=>!group.hits.length&&!group.error))
const governance=(parameters:Record<string,unknown>)=>api('/governance/assistant_knowledge','POST',{parameters})

async function search() {
  const text=query.value.trim()
  if(!text||busy.value)return
  const ticket=++sequence
  openSequence++
  const sources:{label:string;response:Promise<Hit[]>}[]=[
    {label:'个人记录',response:api('/personal/records','POST',{action:'search',query:text,limit:8}).then(value=>
      value.items.map((item:{id:string;content:string;occurred_at:string})=>({
        key:item.id,title:item.content.slice(0,80),excerpt:item.content,location:new Date(item.occurred_at).toLocaleDateString(),
      })))},
    {label:'受管 Wiki',response:governance({action:'search',query:text,limit:8}).then(value=>
      (value.hits||value.doc_hits||[]).slice(0,8).map((item:{path:string;title?:string;snippet?:string})=>({
        key:item.path,title:item.title||item.path,location:item.path,excerpt:item.snippet,wikiPath:item.path,
      })))},
  ]
  if(props.workspace) sources.push({
    label:'当前项目',response:api('/workspaces/'+encodeURIComponent(props.workspace)+'/search','POST',{query:text,mode:'hybrid',limit:8}).then(value=>
      (value.items||[]).slice(0,8).map((item:{chunk_id:string;content:string;source:{path?:string;title?:string;line?:number}})=>({
        key:item.chunk_id,title:item.source.title||item.source.path||'项目内容',excerpt:item.content,
        location:[item.source.path,item.source.line?'第 '+item.source.line+' 行':''].filter(Boolean).join(' · '),
      }))),
  })
  busy.value=true
  queryUsed.value=text
  groups.value=sources.map(source=>({label:source.label,hits:[],pending:true}))
  opened.value=undefined
  try {
    await Promise.allSettled(sources.map(async(source,index)=>{
      try {
        const hits=await source.response
        if(ticket===sequence)groups.value[index]={label:source.label,hits}
      }catch(error) {
        if(ticket===sequence)groups.value[index]={label:source.label,hits:[],error:error instanceof Error?error.message:'暂时无法查询'}
      }
    }))
  }finally{if(ticket===sequence)busy.value=false}
}

async function open(hit:Hit) {
  if(!hit.wikiPath)return
  if(opened.value?.key===hit.key){openSequence++;opened.value=undefined;return}
  const ticket=++openSequence
  opened.value={key:hit.key,text:'正在读取…'}
  try {
    const result=await governance({action:'read',path:hit.wikiPath})
    if(ticket===openSequence)opened.value={key:hit.key,text:result.content||result.text||'此页面没有可显示的正文。'}
  }catch(error){
    if(ticket===openSequence)opened.value={key:hit.key,text:error instanceof Error?error.message:'暂时无法读取此页面。'}
  }
}
watch(()=>props.workspace,()=>{sequence++;openSequence++;busy.value=false;groups.value=[];queryUsed.value='';opened.value=undefined})
</script>

<template>
  <section class="form-panel unified-search" aria-label="统一知识搜索">
    <form class="toolbar" @submit.prevent="search">
      <input v-model="query" required maxlength="200" placeholder="问个问题，或输入关键词" aria-label="搜索知识">
      <button class="primary" :disabled="busy||!query.trim()">{{busy?'正在查找…':'查知识'}}</button>
    </form>
    <div v-if="busy" class="motion-pending" role="status">正在查找个人记录、受管 Wiki{{workspace?'和当前项目':''}}…</div>
    <template v-else>
      <p v-if="groups.some(group=>!group.error)" class="muted" role="status">已查询：{{groups.filter(group=>!group.error).map(group=>group.label).join('、')}}</p>
      <p v-if="allEmpty" role="status">没有找到「{{queryUsed}}」相关内容。可以换个关键词。</p>
    </template>
    <template v-if="groups.length">
      <section v-for="group in groups.filter(item=>item.hits.length||item.error)" :key="group.label">
        <h2>{{group.label}}</h2>
        <div v-if="group.error" class="toolbar" role="status">
          <span>{{group.label}}暂时无法查询。{{group.error}}</span>
          <button class="link" :disabled="busy" @click="query=queryUsed;search()">重试查询</button>
        </div>
        <article v-for="hit in group.hits" :key="hit.key">
          <h3>{{hit.title}}</h3>
          <p v-if="hit.location" class="muted">{{hit.location}}</p>
          <p v-if="hit.excerpt" class="excerpt">{{hit.excerpt}}</p>
          <button v-if="hit.wikiPath" :aria-expanded="opened?.key===hit.key" @click="open(hit)">{{opened?.key===hit.key?'收起正文':'查看正文'}}</button>
          <pre v-if="opened?.key===hit.key" class="excerpt">{{opened.text}}</pre>
        </article>
      </section>
    </template>
  </section>
</template>

<style scoped>
.unified-search .toolbar{margin-bottom:0}
.unified-search section{margin-top:24px}
.unified-search article{border-top:1px solid var(--line,var(--line-accent));padding:14px 0}
.excerpt{white-space:pre-wrap;overflow-wrap:anywhere}
</style>
