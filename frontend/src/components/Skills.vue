<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { api, action } from '../api'
import Pagination from './Pagination.vue'
import SkillDiscovery from './SkillDiscovery.vue'
import DetailDialog from './DetailDialog.vue'
import { usePagination } from '../pagination'
import {readDraft,storeDraft,removeDraft} from '../drafts'
const tab=ref('discovery')
const candidates = ref<any[]>([])
const published = ref<any[]>([])
const filter=ref(''),candidatePager=usePagination(()=>candidates.value.filter(i=>i.name.toLowerCase().includes(filter.value.toLowerCase()))),publishedPager=usePagination(()=>published.value.filter(i=>i.name.toLowerCase().includes(filter.value.toLowerCase())))
watch(filter,()=>{candidatePager.reset();publishedPager.reset()})
const name = ref('')
const description = ref('')
const body = ref('')
const paths = ref('')
const evidence = ref('')
const result = ref<any>(null)
const pending = ref<any>(null)
const viewed = ref<any>(null)
const busy = ref(false)
const draftId='mc:skill:creation'
const saved=readDraft(draftId)
const creating=ref(Boolean(saved))
const draftUnavailable=ref(false)
if(saved) {
  tab.value='candidates'
  name.value=saved.name||''
  description.value=saved.description||''
  body.value=saved.body||''
  paths.value=saved.paths||''
}
watch([name,description,body,paths],()=>{
  if(name.value||description.value||body.value||paths.value)
    draftUnavailable.value=!storeDraft(draftId,{name:name.value,description:description.value,body:body.value,paths:paths.value})
  else removeDraft(draftId)
})
async function operation(p: any) { return api('/governance/assistant_skill', 'POST', { parameters: p }) }
async function load() {
  candidates.value = (await operation({ action: 'list' })).candidates
  published.value = (await operation({ action: 'published' })).items
}
async function run(p: any) {
  if(busy.value)return
  busy.value = true
  await action(async () => {
    result.value = await operation(p)
    pending.value = ['create', 'publish', 'remove'].includes(p.action) && !p.confirm ? p : null
    if(p.action==='create'&&p.confirm) {
      name.value='';description.value='';body.value='';paths.value='';creating.value=false
      removeDraft(draftId)
    }
    if(p.confirm) await load()
  },p.confirm?({create:'候选已保存',publish:'Skill 已发布',remove:'Skill 状态已更新'} as Record<string,string>)[p.action]||'已完成':'')
  busy.value = false
}
function sourcePaths() { return paths.value.split('\n').map(s => s.trim()).filter(Boolean) }
function evidenceRefs() { return evidence.value.split('\n').map(s => s.trim()).filter(Boolean) }
function normalizeSlug(raw: string) {
  return raw.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '')
}
async function create() {
  const cleanName = normalizeSlug(name.value)
  if (cleanName && cleanName !== name.value) name.value = cleanName
  await run({ action: 'create', name: name.value, description: description.value, body: body.value, source_paths: sourcePaths() })
}
async function publish(item: any) {
  await run({ action: 'publish', name: item.name, evidence_refs: evidenceRefs() })
}
async function download(item: any) {
  await action(async () => {
    const value = await operation({ action: 'export', name: item.name })
    const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' }))
    const a = document.createElement('a'); a.href = url; a.download = item.name + '.json'; a.click(); URL.revokeObjectURL(url)
  }, 'Skill 已导出')
}
async function view(item: any, isPublished: boolean) {
  busy.value = true
  await action(async () => { viewed.value = await operation({ action: 'read', name: item.name, published: isPublished }) }, '')
  busy.value = false
}
watch(tab,()=>{viewed.value=null;result.value=null;pending.value=null})
onMounted(() => action(load, ''))
</script>
<template>
  <div class="page-title">
    <div><h1>Skill 管理</h1><p>资料提取、候选审阅、完整性校验与发布；发布需要任务验证引用。</p></div>
    <button class="primary" @click="tab='candidates';creating=!creating">{{creating?'收起':'创建候选'}}</button>
  </div>
  <div class="tabs" role="tablist" aria-label="Skill 分组"><button v-for="t in [{id:'discovery',label:'可用 Skill'},{id:'candidates',label:'候选 Skill'},{id:'published',label:'已发布 Skill'}]" :key="t.id" role="tab" :aria-selected="tab===t.id" :class="{current:tab===t.id}" @click="tab=t.id">{{t.label}}</button></div>
  <SkillDiscovery v-if="tab==='discovery'"/>
  <div v-if="tab!=='discovery'" class="toolbar"><input v-model="filter" placeholder="筛选候选及已发布 Skill" aria-label="筛选受管 Skill"></div>
  <form v-if="creating&&tab==='candidates'" class="form-panel skill-panel" @submit.prevent="create">
    <label>名称<input v-model="name" @blur="name=normalizeSlug(name)||name" required placeholder="例如 project-review（自动格式化为小写短横线）"></label>
    <label>适用场景<input v-model="description" required placeholder="什么时候用这个 Skill"></label>
    <label>参考来源（每行一个路径）<textarea v-model="paths" required placeholder="项目文件、Wiki 或知识目录路径"></textarea></label>
    <details><summary>辅助提取工具</summary>
    <div class="actions">
      <button type="button" :disabled="busy" @click="run({action:'analyze',source_paths:sourcePaths()})">分析来源</button>
      <button type="button" :disabled="busy" @click="run({action:'extract',source_paths:sourcePaths()})">提取资料</button>
    </div>
    </details>
    <label>Skill 正文<textarea v-model="body" rows="10" required placeholder="操作方法、决策规则、验证步骤与适用边界"></textarea></label>
    <div class="actions"><button type="button" :disabled="busy" @click="creating=false">取消</button><button class="primary" :disabled="busy">生成候选预览</button></div>
  </form>
  <p v-if="draftUnavailable" role="status">浏览器无法保留 Skill 草稿，请先保存再离开。</p>
  <section v-show="tab==='candidates'" class="form-panel skill-panel">
    <h2>候选 Skill</h2>
    <p v-if="!candidates.length" class="muted">暂无候选。先分析来源资料，再编写 Skill 内容。</p>
    <label v-if="candidates.length">发布验证引用<textarea v-model="evidence" placeholder="Memory Center 任务、引用或验证记录"></textarea></label>
    <table v-if="candidates.length">
      <thead><tr><th>名称</th><th>来源数</th><th>操作</th></tr></thead>
      <tbody>
        <tr v-for="item in candidatePager.rows.value" :key="item.name">
          <td>{{item.name}}</td>
          <td>{{item.source_count}}</td>
          <td class="actions">
            <button @click="run({action:'inspect',name:item.name})">审阅</button>
            <button @click="run({action:'validate',name:item.name})">校验</button>
            <button :disabled="busy" @click="view(item,false)">查看</button>
            <button @click="publish(item)">发布预览</button>
            <button @click="download(item)">导出</button>
            <button @click="run({action:'remove',name:item.name})">移除</button>
          </td>
        </tr>
      </tbody>
    </table>
    <Pagination v-if="candidatePager.pages.value>1" :page="candidatePager.page.value" :page-size="candidatePager.pageSize.value" :total="candidatePager.total.value" :pages="candidatePager.pages.value" label="候选 Skill" @change="candidatePager.page.value=$event" @size="candidatePager.pageSize.value=$event;candidatePager.reset()"/>
  </section>
  <section v-show="tab==='published'" class="form-panel skill-panel">
    <h2>已发布 Skill</h2>
    <p class="muted">这里显示发布状态和验证来源。通过 Magpie 分发时，在其资源库核对哪些 Agent 已启用。</p>
    <p v-if="!published.length">暂无受管发布的 Skill。</p>
    <table v-else>
      <thead><tr><th>名称</th><th>来源</th><th>操作</th></tr></thead>
      <tbody>
        <tr v-for="item in publishedPager.rows.value" :key="item.name">
          <td>{{item.name}}</td>
          <td>
            <template v-if="item.publication?.release">
              已发布<span v-if="item.publication.asset?.content_sha256"> · {{item.publication.asset.content_sha256.slice(0,8)}}</span>
              <details v-if="item.publication.release.validation_refs?.length"><summary>查看验证来源</summary>
                <ul><li v-for="ref in item.publication.release.validation_refs" :key="ref">{{ref}}</li></ul>
              </details>
            </template>
            <span v-else>受管发布</span>
          </td>
          <td class="actions">
            <button :disabled="busy" @click="view(item,true)">查看</button>
            <button @click="run({action:'remove',name:item.name,published:true})">停用</button>
          </td>
        </tr>
      </tbody>
    </table>
    <Pagination v-if="publishedPager.pages.value>1" :page="publishedPager.page.value" :page-size="publishedPager.pageSize.value" :total="publishedPager.total.value" :pages="publishedPager.pages.value" label="已发布 Skill" @change="publishedPager.page.value=$event" @size="publishedPager.pageSize.value=$event;publishedPager.reset()"/>
  </section>
  <DetailDialog :open="Boolean(viewed)" :title="viewed?.name||'Skill 详情'" :subtitle="viewed?(viewed.published?'已启用':'候选')+' · 文件：'+Object.keys(viewed.files||{}).join('、'):''" size="lg" @close="viewed=null">
    <pre v-if="viewed" class="result-text dialog-pre">{{viewed.body}}</pre>
  </DetailDialog>
  <DetailDialog :open="Boolean(result)" :title="pending?'确认操作预览':'审阅结果'" :subtitle="pending?'确认后才会写入变更':''" size="lg" @close="result=null;pending=null">
    <template v-if="result">
      <p v-if="pending">已生成预览。确认后才会写入变更。</p>
      <details :open="Boolean(pending)"><summary>查看提取结果与技术细节</summary><pre class="result-text dialog-pre">{{JSON.stringify(result,null,2)}}</pre></details>
    </template>
    <template v-if="pending" #footer>
      <button type="button" :disabled="busy" @click="result=null;pending=null">取消</button>
      <button class="primary" :disabled="busy" @click="run({...pending,confirm:true})">确认{{pending.action==='publish'?'发布':pending.action==='remove'?'移除':'创建'}}</button>
    </template>
  </DetailDialog>
</template>
<style scoped>.dialog-pre{margin:0;max-height:60vh}</style>
