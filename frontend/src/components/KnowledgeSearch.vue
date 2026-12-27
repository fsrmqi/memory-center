<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {api} from '../api'

import {unifiedSearch,type SearchHit as Hit,type SearchGroup as Group} from '../unifiedSearch'
const cursor=ref('')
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

async function search(append=false) {
  const text=append?queryUsed.value:query.value.trim()
  if(!text||busy.value)return
  const ticket=++sequence
  busy.value=true
  if(!append){
    openSequence++
    queryUsed.value=text
    groups.value=[]
    opened.value=undefined
    cursor.value=''
  }
  try {
    const page=await unifiedSearch(text,props.workspace,cursor.value,true)
    if(ticket!==sequence)return
    cursor.value=page.cursor
    groups.value=groups.value.filter(group=>group.label!=='检索服务')
    for(const group of page.groups){
      const previous=groups.value.find(item=>item.label===group.label)
      if(previous){previous.hits.push(...group.hits);previous.error=group.error}
      else groups.value.push(group)
    }
  }catch(error){
    if(ticket===sequence)groups.value=[...groups.value.filter(group=>group.label!=='检索服务'),
      {label:'检索服务',hits:[],error:error instanceof Error?error.message:'请重试'}]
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
watch(()=>props.workspace,()=>{sequence++;openSequence++;busy.value=false;cursor.value='';groups.value=[];queryUsed.value='';opened.value=undefined})
</script>

<template>
  <section class="form-panel unified-search" aria-label="统一知识搜索">
    <form class="toolbar" @submit.prevent="search()">
      <input v-model="query" required maxlength="200" placeholder="问个问题，或输入关键词" aria-label="搜索知识">
      <button class="primary" :disabled="busy||!query.trim()">{{busy?'正在查找…':'查知识'}}</button>
    </form>
    <div v-if="busy" class="motion-pending" role="status">正在查找个人记录、待办、日周回顾、个人知识、受管 Wiki{{workspace?'和当前项目':''}}…</div>
    <template v-else>
      <p v-if="groups.some(group=>!group.error)" class="muted" role="status">已查询：{{groups.filter(group=>!group.error).map(group=>group.label).join('、')}}</p>
      <p v-if="allEmpty&&!cursor" role="status">本次结果中没有「{{queryUsed}}」相关内容。可以换个关键词。</p>
    </template>
    <p v-if="groups.some(group=>group.limited)" class="muted">Wiki 和项目仅显示相关度最高的结果。</p>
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
      <button v-if="cursor" :disabled="busy" @click="search(true)">加载更多</button>
    </template>
  </section>
</template>

<style scoped>
.unified-search .toolbar{margin-bottom:0}
.unified-search section{margin-top:24px}
.unified-search article{border-top:1px solid var(--line,var(--line-accent));padding:14px 0}
.excerpt{white-space:pre-wrap;overflow-wrap:anywhere}
</style>
