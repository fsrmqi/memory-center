import { ref } from 'vue'
import { action, api, type Workspace } from '../../api'

export interface PendingLetter {
  id: string
  workspaceId: string
  workspaceName: string
  title: string
  content: string
  revision: number
}

export type { SearchHit } from '../../unifiedSearch'

export interface WorkspaceVitality {
  wikiCount: number
  memoryCount: number
  pendingCount: number
  recentTraceCount: number
}

export interface RecentTargetVisitor {
  client: string
  status: string
  startedAt: string
}

export const runningWorkspaceIds = ref<Set<string>>(new Set())
export const pendingLetters = ref<PendingLetter[]>([])
export const vitalityByWorkspace = ref<Record<string, WorkspaceVitality>>({})
export const activeTraceTargets = ref<string[]>([])
export const recentVisitorByTarget = ref<Record<string, RecentTargetVisitor>>({})

let refreshSequence = 0
export function resetWorldEcosystem() {
  refreshSequence++
  runningWorkspaceIds.value = new Set()
  activeTraceTargets.value = []
  recentVisitorByTarget.value = {}
  vitalityByWorkspace.value = {}
  pendingLetters.value = []
}

export async function refreshWorldEcosystem(workspaces: Workspace[]) {
  const seq = ++refreshSequence
  const active = workspaces.filter(w => w.status === 'active')
  const letters: PendingLetter[] = []
  const vitality: Record<string, WorkspaceVitality> = {}
  const running = new Set<string>()
  const targets: string[] = []
  const visitors: Record<string, RecentTargetVisitor> = {}
  try {
    for (let start = 0; start < Math.max(1, active.length); start += 500) {
      const batch = active.slice(start, start + 500)
      const page = await api('/overview', 'POST', { workspace_ids: batch.map(w => w.workspace_id) })
      if (seq !== refreshSequence) return
      for (const key of page.jobs) running.add(key)
      if (!start) for (const row of page.traces) {
        const { workspace_id, tool, client, status, started_at } = row
        const targetId = workspace_id ? 'project:' + workspace_id :
          /knowledge|wiki/.test(tool) ? 'wiki' :
          tool.includes('skill') ? 'skills' :
          /transport|admin|service_status|job/.test(tool) ? 'system' : 'personal'
        targets.push(targetId)
        if (!visitors[targetId] && (client || started_at)) {
          visitors[targetId] = { client: client || 'unknown', status: status || 'succeeded', startedAt: started_at || '' }
        }
      }
      for (const {workspace_id:id,name} of batch) {
        const item = page.projects[id]
        if (!item) continue
        const {wikiCount,memoryCount,pendingCount} = item
        vitality[id] = {wikiCount,memoryCount,pendingCount,recentTraceCount:targets.filter(t=>t==='project:'+id).length}
        for (const letter of item.letters) letters.push({
          ...letter,workspaceId:id,workspaceName:name||id,content:letter.content||'',
          title:letter.title || letter.content?.split('\n')[0]?.slice(0,48) || '待确认事实',
        })
      }
    }
  } catch { return } // Keep the previous successful snapshot when temporarily offline.
  runningWorkspaceIds.value = running
  activeTraceTargets.value = targets
  recentVisitorByTarget.value = visitors
  vitalityByWorkspace.value = vitality
  pendingLetters.value = letters
}

export async function decideLetter(
  letter: PendingLetter,
  decision: 'confirmed' | 'rejected',
  workspaces: Workspace[]
) {
  let newRevision = letter.revision
  await action(
    async () => {
      const res = await api(
        `/workspaces/${encodeURIComponent(letter.workspaceId)}/knowledge/memory/${encodeURIComponent(letter.id)}`,
        'PATCH',
        { revision: letter.revision, status: decision }
      )
      if (typeof res?.revision === 'number') newRevision = res.revision
      pendingLetters.value = pendingLetters.value.filter(item => item.id !== letter.id)
      if (decision === 'confirmed') {
        void api(`/workspaces/${encodeURIComponent(letter.workspaceId)}/knowledge-tasks`, 'POST', { kind: 'refresh' }).catch(() => {})
      }
      void refreshWorldEcosystem(workspaces)
    },
    decision === 'confirmed' ? '已收入长期记忆' : '已拂去该条候选',
    {
      label: '撤销',
      run: async () => {
        await action(async () => {
          await api(
            `/workspaces/${encodeURIComponent(letter.workspaceId)}/knowledge/memory/${encodeURIComponent(letter.id)}`,
            'PATCH',
            { revision: newRevision, status: 'pending' }
          )
          await refreshWorldEcosystem(workspaces)
        }, '已退回信笺匣')
      },
    }
  )
}

export async function quickCaptureNote(text: string, key: string): Promise<boolean> {
  const clean = text.trim()
  if (!clean) return false
  let saved: {id:string; revision:number} | undefined
  await action(async () => {
    saved = await api('/personal/records', 'POST', {
      action: 'capture', content: clean, tags: [], idempotency_key: key,
    })
  }, '已记入今日书斋', {
    label: '撤销速记',
    run: async () => {
      if (!saved) return
      const {id,revision} = saved
      await action(async () => {
        await api('/personal/records', 'POST', {action:'archive',record_id:id,revision})
      }, '已归档，可在个人记录中恢复')
    },
  })
  return !!saved
}
