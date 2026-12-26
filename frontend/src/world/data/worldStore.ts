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

export interface SearchHit {
  id: string
  group: '个人记录' | '知识库' | '项目记忆与代码'
  title: string
  excerpt: string
  location: string
  workspaceId?: string
  wikiPath?: string
}

export interface WorkspaceVitality {
  wikiCount: number
  memoryCount: number
  pendingCount: number
  recentTraceCount: number
}

export const runningWorkspaceIds = ref<Set<string>>(new Set())
export const pendingLetters = ref<PendingLetter[]>([])
export const vitalityByWorkspace = ref<Record<string, WorkspaceVitality>>({})
export const activeTraceTargets = ref<string[]>([])

export async function refreshWorldEcosystem(workspaces: Workspace[]) {
  // 1. Running background index jobs
  try {
    const jobsRes = await api('/jobs?page=1&page_size=25')
    const runSet = new Set<string>()
    for (const j of jobsRes?.items || []) {
      if ((j.status === 'running' || j.status === 'queued') && j.workspace_id) {
        runSet.add(j.workspace_id)
      }
    }
    runningWorkspaceIds.value = runSet
  } catch {
    // Non-fatal
  }

  // 2. Recent MCP call traces -> drive live astral messenger pulses
  const traceCountMap: Record<string, number> = {}
  try {
    const tracesRes = await api('/call-traces?page_size=15')
    const targets: string[] = []
    for (const row of tracesRes?.items || []) {
      if (row.workspace_id) {
        traceCountMap[row.workspace_id] = (traceCountMap[row.workspace_id] || 0) + 1
        targets.push(`project:${row.workspace_id}`)
      } else if (typeof row.tool === 'string') {
        if (row.tool.includes('knowledge') || row.tool.includes('wiki')) targets.push('wiki')
        else if (row.tool.includes('skill')) targets.push('skills')
        else targets.push('personal')
      }
    }
    activeTraceTargets.value = targets
  } catch {
    // Non-fatal
  }

  // 3. Per-workspace knowledge prosperity & pending memory letters (for active workspaces)
  const activeWs = workspaces.filter(w => w.status === 'active').slice(0, 8)
  const letters: PendingLetter[] = []
  const nextVitality: Record<string, WorkspaceVitality> = {}

  await Promise.allSettled(
    activeWs.map(async ws => {
      const id = ws.workspace_id
      let wikiCount = 0
      let memoryCount = 0
      let pendingCount = 0
      try {
        const [wikiRes, memRes, pendRes] = await Promise.all([
          api(`/workspaces/${encodeURIComponent(id)}/knowledge/wiki?page=1&page_size=1`),
          api(`/workspaces/${encodeURIComponent(id)}/knowledge/memory?page=1&page_size=1&status=confirmed`),
          api(`/workspaces/${encodeURIComponent(id)}/knowledge/memory?page=1&page_size=5&status=pending`),
        ])
        wikiCount = wikiRes?.total || 0
        memoryCount = memRes?.total || 0
        pendingCount = pendRes?.total || 0
        for (const item of pendRes?.items || []) {
          letters.push({
            id: item.id,
            workspaceId: id,
            workspaceName: ws.name || id,
            title: item.title || (item.content || '').split('\n')[0]?.slice(0, 48) || '待确认事实',
            content: item.content || '',
            revision: item.revision,
          })
        }
      } catch {
        // Ignore individual workspace read failure
      }
      nextVitality[id] = {
        wikiCount,
        memoryCount,
        pendingCount,
        recentTraceCount: traceCountMap[id] || 0,
      }
    })
  )

  vitalityByWorkspace.value = nextVitality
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

export async function quickCaptureNote(text: string): Promise<boolean> {
  const clean = text.trim()
  if (!clean) return false
  let ok = false
  await action(async () => {
    await api('/personal/records', 'POST', {
      action: 'capture',
      content: clean,
      tags: [],
      idempotency_key: crypto.randomUUID(),
    })
    ok = true
  }, '已记入今日书斋')
  return ok
}

export async function searchAcrossWorld(
  query: string,
  workspaces: Workspace[],
  preferredWorkspaceId: string
): Promise<SearchHit[]> {
  const q = query.trim()
  if (!q) return []
  const hits: SearchHit[] = []

  const targetWs =
    workspaces.find(w => w.workspace_id === preferredWorkspaceId && w.status === 'active') ||
    workspaces.find(w => w.status === 'active')

  await Promise.allSettled([
    api('/personal/records', 'POST', { action: 'search', query: q, limit: 4 }).then(res => {
      for (const item of res?.items || []) {
        hits.push({
          id: `rec:${item.id}`,
          group: '个人记录',
          title: (item.content || '').split('\n')[0]?.slice(0, 64) || '个人记录',
          excerpt: (item.content || '').slice(0, 180),
          location: new Date(item.occurred_at).toLocaleDateString('zh-CN'),
        })
      }
    }),
    api('/governance/assistant_knowledge', 'POST', { parameters: { action: 'search', query: q, limit: 4 } }).then(res => {
      for (const item of (res?.hits || res?.doc_hits || []).slice(0, 4)) {
        hits.push({
          id: `wiki:${item.path}`,
          group: '知识库',
          title: item.title || item.path,
          excerpt: (item.snippet || '').slice(0, 180),
          location: item.path,
          wikiPath: item.path,
        })
      }
    }),
    targetWs
      ? api(`/workspaces/${encodeURIComponent(targetWs.workspace_id)}/search`, 'POST', {
          query: q,
          mode: 'hybrid',
          limit: 6,
        }).then(res => {
          for (const item of (res?.items || []).slice(0, 6)) {
            hits.push({
              id: `ws:${item.chunk_id}`,
              group: '项目记忆与代码',
              title: item.source?.title || item.source?.path || targetWs.name,
              excerpt: (item.content || '').slice(0, 200),
              location: [targetWs.name, item.source?.path, item.source?.line ? `第 ${item.source.line} 行` : '']
                .filter(Boolean)
                .join(' · '),
              workspaceId: targetWs.workspace_id,
            })
          }
        })
      : Promise.resolve(),
  ])

  return hits
}
