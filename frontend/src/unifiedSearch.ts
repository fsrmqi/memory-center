import {api} from './api'

const labels: Record<string,string> = {
  record:'个人记录', todo:'待办', review:'日周回顾', personal_knowledge:'个人知识', wiki:'受管 Wiki', project:'当前项目',
}
export interface SearchHit {
  id:string
  key:string
  source:string
  group:string
  title:string
  excerpt:string
  location:string
  workspaceId?:string
  wikiPath?:string
}
export interface SearchGroup { label:string; hits:SearchHit[]; error?:string; limited?:boolean }

interface Row {
  source_kind:string; id:string; title:string; excerpt:string
  workspace_id?:string; occurred_at?:string; line?:number; state?:string; changed?:boolean; freshness?:string
}

export async function unifiedSearch(query:string, workspace:string, cursor='', fullText=false) {
  const sources=Object.keys(labels).filter(key=>key!=='project'||workspace)
  const result=await api('/personal/search','POST',{
    query, sources, workspace_id:workspace, limit:48, per_source:8, cursor, full_text:fullText,
  })
  const groups:SearchGroup[]=Object.entries(result.sources).map(([source,state])=>{
    const label=labels[source]
    const hits:SearchHit[]=result.items.filter((row:Row)=>row.source_kind===source).map((row:Row)=>{
      const wikiPath=source==='wiki'?row.id:undefined
      const state=source==='todo'?(row.state==='done'?'已完成':'待办'):''
      const warning=row.changed?'来源已变化，请复核':row.freshness==='STALE'?'索引内容可能已过期':''
      const location=[wikiPath,state,warning,row.occurred_at&&new Date(row.occurred_at).toLocaleDateString(),
        row.line&&'第 '+row.line+' 行'].filter(Boolean).join(' · ')
      const key=source+':'+row.id
      return {key,id:key,source,group:label,title:row.title||row.id,excerpt:row.excerpt===row.title?'':row.excerpt,
        location,workspaceId:row.workspace_id,wikiPath}
    })
    return {label,hits,limited:state==='top_k',error:state==='unavailable'?'请检查来源或索引状态。':''}
  })
  return {groups,cursor:result.next_cursor as string}
}

// Open the exact returned item first. Only Wiki search returns snippets even
// with full_text enabled, so only that source needs a second request.
export async function readSearchHit(hit: SearchHit): Promise<string> {
  if (!hit.wikiPath) return hit.excerpt || hit.title
  const page = await api('/governance/assistant_knowledge', 'POST', {
    parameters: { action: 'read', path: hit.wikiPath },
  })
  return page.content || page.text || '此页面没有可显示的正文。'
}

export function searchDestination(hit: SearchHit, selected: string) {
  if (hit.source === 'project') {
    return { section: 'document', workspace: hit.workspaceId || selected, title: hit.title, subtitle: hit.location } as const
  }
  if (hit.source === 'wiki') {
    return { section: 'wiki', workspace: selected, title: hit.title, subtitle: hit.location } as const
  }
  const views = { review: 'reviews', todo: 'today', personal_knowledge: 'candidates', record: 'records' } as const
  return { section: 'personal', workspace: selected, title: hit.group,
    personalView: views[hit.source as keyof typeof views] || 'records' } as const
}
