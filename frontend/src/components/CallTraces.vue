<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref} from 'vue'
import {api,action} from '../api'
import {onServerEvent,sseConnected} from '../events'
import {diagnoseTransportErrors} from '../world/data/sceneVisits'
import Pagination from './Pagination.vue'
import DetailDialog from './DetailDialog.vue'
const props=defineProps<{workspaces:any[]}>()
const form=ref({tool:'',status:'',workspace_id:'',client:'',actor:'',trace_id:'',start:'',end:''})
const applied=ref<Record<string,string>>({}),items=ref<any[]>([]),stats=ref<any>(null),detail=ref<any>(null),page=ref(1),size=ref(20),total=ref(0),pages=ref(1),busy=ref(false)
const labels:Record<string,string>={running:'执行中',succeeded:'成功',failed:'失败',rejected:'拒绝',cancelled:'取消',interrupted:'中断'}
const phases:Record<string,string>={authorize:'权限检查','tool.execute':'工具执行',audit:'操作审计'}
const identityLabels:Record<string,string>={self_reported:'客户端自报',header:'代理标识',header_inferred:'代理标识推断',session_history:'历史会话关联',user_agent:'UA 推断',user_agent_inferred:'UA 推断',unavailable:'无法识别'}
function clientSourceLabel(caller:any){return identityLabels[caller?.client_identity||'']||''}
const autoRefresh=ref(false),clock=ref(Date.now()),copiedMcp=ref(false)
const mcpEndpoint=`${window.location.origin}/mcp`
const transportHint=computed(()=>diagnoseTransportErrors(items.value))
async function copyMcp(){try{await navigator.clipboard.writeText(mcpEndpoint);copiedMcp.value=true;setTimeout(()=>{copiedMcp.value=false},2000)}catch{}}
const retentionNote=computed(()=>{
  const r=stats.value?.retention
  if(!r)return ''
  const parts:string[]=[]
  if(r.days>0)parts.push(`最近 ${r.days} 天`)
  if(r.max_records>0)parts.push(`最多 ${r.max_records.toLocaleString()} 条`)
  return parts.length?`调用记录自动保留${parts.join('、')}，超出自动清理。`:'当前未开启调用记录自动清理。'
})
let timer:ReturnType<typeof setInterval>,stopEvents:(()=>void)|undefined,sequence=0,detailSequence=0
onMounted(()=>{
  stopEvents=onServerEvent(topic=>{
    if(topic==='trace.finished'&&autoRefresh.value&&!busy.value)void load().catch(()=>{})
  })
  timer=setInterval(()=>{clock.value=Date.now();if(autoRefresh.value&&!sseConnected.value&&!busy.value)void load().catch(()=>{})},5000)
})
onUnmounted(()=>{sequence++;detailSequence++;stopEvents?.();clearInterval(timer)})
function elapsed(row:any){return row.status==='running'?Math.max(0,clock.value-Date.parse(row.started_at)):row.duration_ms}
async function load(target=page.value){const seq=++sequence;busy.value=true;try{const query=new URLSearchParams(applied.value);query.set('page',String(target));query.set('page_size',String(size.value));const [rows,summary]=await Promise.all([api(`/call-traces?${query}`),api(`/call-traces/statistics?${new URLSearchParams(applied.value)}`)]);if(seq!==sequence)return;items.value=rows.items;page.value=rows.page;pages.value=rows.pages;total.value=rows.total;stats.value=summary;const selected=detail.value?.id,selection=detailSequence;if(selected){try{const fresh=await api(`/call-traces/${selected}`);if(seq===sequence&&selection===detailSequence&&detail.value?.id===selected)detail.value=fresh}catch{}}}finally{if(seq===sequence)busy.value=false}}
async function filter(){const values:Record<string,string>={...form.value};for(const key of ['start','end'])if(values[key])values[key]=new Date(values[key]).toISOString();applied.value=values;detailSequence++;detail.value=null;await action(()=>load(1),'')}
async function inspect(id:string) {
  const seq=++detailSequence
  await action(async()=>{
    const value=await api(`/call-traces/${id}`)
    if(seq!==detailSequence)return
    detail.value=value
  },'')
}
function closeDetail(){detailSequence++;detail.value=null}
function date(value:string){return value?new Date(value).toLocaleString('zh-CN',{hour12:false}):'未结束'}
function project(id:string){return props.workspaces.find(w=>w.workspace_id===id)?.name||id||'全局／未指定'}
function ms(value:number){return value>=1000?(value/1000).toFixed(2)+' 秒':Number(value||0).toFixed(1)+' 毫秒'}
void action(()=>load(1),'')
</script>
<template>
<div class="page-title"><div><h1>MCP 调用监控</h1><p>按时间、调用方、工具与项目查看服务执行记录，定位失败和耗时。</p></div><div class="actions"><label class="check"><input type="checkbox" v-model="autoRefresh">每 5 秒刷新</label><button @click="action(()=>load(),'记录已刷新')" :disabled="busy">刷新记录</button></div></div>
<p class="muted">客户端名称来自 MCP 初始化声明；本地免认证调用不能确认真实用户身份。统计仅覆盖本服务，后台任务耗时与请求耗时分别展示。<template v-if="retentionNote"> {{retentionNote}}</template></p>
<div v-if="transportHint" class="transport-heal" role="status"><span>{{transportHint.message}} 正确入口：<code>{{mcpEndpoint}}</code></span><button type="button" class="primary" @click="copyMcp">{{copiedMcp?'已复制':'复制 /mcp 地址'}}</button></div>
<form v-if="total||Object.values(applied).some(Boolean)" class="trace-filters" @submit.prevent="filter"><label>工具<input v-model="form.tool" placeholder="工具名称（精确匹配）"></label><label>客户端<input v-model="form.client" placeholder="客户端名称（精确匹配）"></label><label>状态<select aria-label="调用状态" v-model="form.status"><option value="">全部状态</option><option v-for="(name,key) in labels" :key="key" :value="key">{{name}}</option></select></label><label>项目<select aria-label="调用项目" v-model="form.workspace_id"><option value="">全部项目</option><option v-for="w in workspaces" :key="w.workspace_id" :value="w.workspace_id">{{w.name}}</option></select></label><label>开始时间<input type="datetime-local" v-model="form.start"></label><label>结束时间<input type="datetime-local" v-model="form.end"></label><details><summary>高级筛选</summary><label>凭据主体<input v-model="form.actor" placeholder="主体 ID"></label><label>链路 ID<input v-model="form.trace_id" placeholder="精确查找"></label></details><button class="primary" :disabled="busy">筛选记录</button></form>
<div v-if="stats?.total" class="trace-metrics"><article><small>请求记录</small><strong>{{stats.total}}</strong></article><article><small>成功率（已结束请求）</small><strong>{{stats.ended_count?(stats.success_rate*100).toFixed(1)+'%':'—'}}</strong></article><article><small>失败／拒绝／中断</small><strong>{{stats.failed}}</strong></article><article><small>平均执行耗时</small><strong>{{ms(stats.avg_ms)}}</strong></article><article><small>最长执行耗时</small><strong>{{ms(stats.max_ms)}}</strong></article></div>
<p v-if="stats?.dropped_records" class="error">当前进程有 {{stats.dropped_records}} 次记录写入失败，统计存在缺口。</p>
<details v-if="stats" class="trace-summary"><summary>工具、错误与调用方统计（各前 20 项）</summary><div class="summary-grid"><section><h3>工具调用</h3><table><tbody><tr v-for="row in stats.tools" :key="row.tool"><td>{{row.tool}}</td><td>{{row.count}} 次／{{row.failed}} 次失败</td><td>{{ms(row.avg_ms)}}</td></tr></tbody></table></section><section><h3>错误分布</h3><p v-if="!stats.errors.length">当前筛选范围没有错误。</p><p v-for="row in stats.errors" :key="row.code">{{row.code}} · {{row.count}} 次</p><h3>调用方</h3><p v-for="row in stats.clients" :key="row.client+row.actor">{{row.client}} · {{row.actor}} · {{row.count}} 次</p></section></div></details>
<div v-if="items.length" class="table-wrap"><table><thead><tr><th>开始时间</th><th>工具／项目</th><th>调用方</th><th>状态</th><th>耗时</th><th>操作</th></tr></thead><tbody><tr v-for="row in items" :key="row.id"><td>{{date(row.started_at)}}<small class="mono">{{row.id}}</small></td><td><strong>{{row.tool}}</strong><small>{{project(row.workspace_id)}}</small></td><td>{{row.client}}<small>{{row.actor}} · {{row.caller?.identity_assurance==='credential'?'凭据认证':'身份未验证'}}<template v-if="row.caller?.client_identity&&row.caller.client_identity!=='self_reported'&&clientSourceLabel(row.caller)"> · {{clientSourceLabel(row.caller)}}</template></small></td><td><span :class="['trace-state',row.status]">{{labels[row.status]}}</span><small v-if="row.error_code" class="error">{{row.http_status?`HTTP ${row.http_status} · `:''}}{{row.error_code}}</small></td><td>{{ms(elapsed(row))}}{{row.status==='running'?'（进行中）':''}}</td><td><button :aria-expanded="detail?.id===row.id" @click="inspect(row.id)">查看链路</button></td></tr></tbody></table></div>
<p v-if="!items.length&&!busy" class="empty">没有匹配的调用记录。新调用会自动记录；历史日志不会补造链路。</p>
<Pagination v-if="total" :page="page" :page-size="size" :total="total" :pages="pages" label="MCP 调用记录" :busy="busy" @change="action(()=>load($event),'')" @size="size=$event;action(()=>load(1),'')"/>
<DetailDialog :open="Boolean(detail)" :title="detail?`调用链路 · ${detail.tool}`:'调用链路'" :subtitle="detail?.id||''" size="lg" close-label="关闭链路" @close="closeDetail">
  <template v-if="detail">
    <div class="trace-dialog-content">
      <div class="summary-grid"><p>开始：{{date(detail.started_at)}}<br>结束：{{date(detail.finished_at)}}<br>服务执行：{{ms(elapsed(detail))}}{{detail.status==='running'?'（进行中）':''}}</p><p>客户端：{{detail.client}} {{detail.caller?.client_version||''}}（{{clientSourceLabel(detail.caller)||'自报'}}）<template v-if="detail.caller?.reported_client&&detail.caller.reported_client!==detail.client"><br>原始声明：{{detail.caller.reported_client}}</template><br>主体：{{detail.actor}}（{{detail.caller?.identity_assurance==='credential'?'凭据认证':'未验证真实身份'}}）<br>来源地址：{{detail.caller?.peer||'未提供'}}<template v-if="detail.caller?.user_agent"><br>User-Agent：{{detail.caller.user_agent}}</template></p></div>
      <p v-if="detail.error_code" class="error">{{labels[detail.status]}} · {{detail.http_status?`HTTP ${detail.http_status} · `:''}}{{detail.error_code}} · 可用此链路 ID 定位调用。</p>
      <p v-if="detail.outcome" class="muted">业务结果：{{detail.outcome}}。未命中属于有效查询结果，不等同于执行失败。</p>
      <p class="muted">参数字段：{{detail.argument_keys?.join('、')||'无'}}；不保存参数值或响应正文。</p>
      <div v-for="(stage,i) in detail.spans" :key="i" class="trace-stage"><div><strong>{{phases[stage.name]||stage.name}}</strong><span>{{labels[stage.status]}} · {{ms(elapsed(stage))}}</span></div><div class="stage-track"><div :style="{'--progress':Math.min(1,Math.max(0,elapsed(stage))/Math.max(1,elapsed(detail)))}" :class="stage.status"></div></div><small>{{date(stage.started_at)}} → {{date(stage.finished_at)}} {{stage.error_code}}</small></div>
      <section v-if="detail.linked_job" class="linked-job"><h3>关联后台任务</h3><p>{{detail.linked_job.id}} · {{labels[detail.linked_job.status]||detail.linked_job.status}} · {{detail.linked_job.phase}}</p><p>开始：{{date(detail.linked_job.started_at)}} · 结束：{{date(detail.linked_job.finished_at)}}</p><p v-if="detail.linked_job.error" class="error">{{detail.linked_job.error}} · 诊断 ID {{detail.linked_job.diagnostics?.trace_id}}</p><ul><li v-for="(stage,i) in detail.linked_job.events||[]" :key="i">{{stage.phase}} · {{date(stage.started_at)}} · 距任务开始 {{stage.elapsed_seconds}} 秒</li></ul><button @click="inspect(detail.id)">刷新关联任务</button></section>
      <p v-if="detail.linked_job_missing" class="muted">关联任务记录已删除，调用记录仍保留。</p>
    </div>
  </template>
</DetailDialog>
</template>
<style scoped>.trace-filters{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;background:var(--surface);padding:24px;border:1px solid var(--line-accent);border-radius:14px;margin-bottom:20px}.trace-filters button{align-self:end;width:max-content}.trace-metrics{display:grid;grid-template-columns:repeat(5,1fr);gap:16px;margin-bottom:20px}.trace-metrics article{background:var(--surface);padding:20px;border-radius:12px;border:1px solid var(--line-accent)}.trace-metrics strong{display:block;font-size:26px;margin-top:10px}.trace-metrics small{color:var(--muted)}.trace-summary,.trace-detail{background:var(--surface);padding:24px;border:1px solid var(--line-accent);border-radius:14px;margin:20px 0}.trace-dialog-content{display:grid;gap:12px}.trace-dialog-content p{margin:0;line-height:1.8}.summary-grid{display:grid;grid-template-columns:1fr 1fr;gap:24px}.table-wrap small{display:block;margin-top:6px;font-size:12px;overflow-wrap:anywhere}.trace-state{padding:4px 8px;border-radius:5px;background:var(--surface-alt)}.failed,.rejected,.interrupted{color:var(--negative)}.succeeded{color:var(--positive)}.trace-stage{margin:10px 0}.trace-stage>div:first-child{display:flex;justify-content:space-between}.stage-track{height:8px;background:var(--surface-alt);border-radius:5px;margin:8px 0;overflow:hidden}.stage-track div{height:100%;background:var(--accent-fill)}.stage-track div.failed{background:var(--negative)}.linked-job{padding:20px;background:var(--surface-alt);border-radius:12px}
.transport-heal{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:11px 16px;margin:0 0 18px;border-radius:12px;border:1px solid var(--line-accent);background:var(--caution-surface);color:var(--caution);font-size:13px}
.transport-heal span{flex:1;min-width:0;line-height:1.55}
.transport-heal button{flex-shrink:0;white-space:nowrap}
.transport-heal code{padding:2px 7px;border-radius:5px;background:var(--surface);color:var(--ink)}
@media (max-width: 700px) { .transport-heal { flex-wrap: wrap; } }
.trace-filters label, .trace-metrics article, .summary-grid p { min-width:0; }
.trace-metrics { overflow-wrap:anywhere; }
.trace-detail .mono { overflow-wrap:anywhere; }
@media (max-width: 1050px) {
  .trace-filters, .trace-metrics { grid-template-columns:repeat(2,minmax(0,1fr)); }
}
@media (max-width: 520px) {
  .trace-filters, .summary-grid { grid-template-columns:minmax(0,1fr); }
  .trace-filters, .trace-detail, .trace-summary, .trace-metrics article { padding:14px; }
}
</style>
