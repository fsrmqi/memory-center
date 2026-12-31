export interface TraceRecord {
  id: string
  tool: string
  client: string
  actor: string
  workspace_id?: string
  status: string
  started_at: string
  finished_at?: string
  duration_ms?: number
  error_code?: string
  http_status?: number
  caller?: {
    client_version?: string
    identity_assurance?: string
  }
}

export interface SceneFilterTarget {
  section?: string
  personalView?: string
  workspace?: string
  islandKind?: 'personal' | 'wiki' | 'project' | 'skills' | 'system'
}

export interface AgentVisitSummary {
  key: string
  client: string
  clientVersion: string
  actor: string
  verified: boolean
  count: number
  failedCount: number
  lastAt: string
  lastStatus: string
  tools: string[]
}

const TOOL_LABELS: Record<string, string> = {
  mc_workspaces: '查看项目列表',
  mc_lookup: '查询代码与知识',
  mc_analyze: '分析改动影响',
  mc_start: '开启任务会话',
  mc_resume: '恢复任务进度',
  mc_close: '结束任务会话',
  mc_ref: '读取引用详情',
  mc_memory_write: '写入项目记忆',
  mc_wiki_write: '写入项目 Wiki',
  mc_index: '触发项目索引',
  mc_job_status: '查看索引进度',
  mc_job_cancel: '取消索引任务',
  mc_service_status: '检查服务状态',
  'mcp.transport': 'MCP 连接握手 / 传输',
  assistant_knowledge: '查询长期知识',
  assistant_memory: '管理长期记忆',
  assistant_search: '统一搜索资料',
  assistant_record: '读写个人记录',
  assistant_review: '日周回顾',
  assistant_candidate: '审核知识候选',
  assistant_todo: '管理待办事项',
  assistant_skill: '调用或管理 Skill',
  assistant_admin: '系统维护与校验',
}

export function friendlyToolName(tool: string): string {
  return TOOL_LABELS[tool] || tool || '未知操作'
}

export function friendlyClientName(client: string): string {
  const raw = (client || '').trim()
  if (!raw || raw.toLowerCase() === 'unknown') return '未声明客户端'
  return raw
}

export function formatRelativeTime(iso: string, nowMs = Date.now()): string {
  if (!iso) return '时间未知'
  const ts = Date.parse(iso)
  if (!Number.isFinite(ts)) return '时间未知'
  const diffSec = Math.max(0, Math.floor((nowMs - ts) / 1000))
  if (diffSec < 60) return '刚刚'
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`
  const d = new Date(ts)
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  const hh = String(d.getHours()).padStart(2, '0')
  const mi = String(d.getMinutes()).padStart(2, '0')
  return `${mm}-${dd} ${hh}:${mi}`
}

export function formatDurationShort(ms?: number): string {
  const val = Number(ms || 0)
  if (!Number.isFinite(val) || val <= 0) return '<1ms'
  if (val >= 1000) return `${(val / 1000).toFixed(val >= 10000 ? 0 : 1)}s`
  return `${Math.round(val)}ms`
}

export function matchTraceToScene(trace: TraceRecord, target: SceneFilterTarget): boolean {
  const tool = trace.tool || ''
  const ws = trace.workspace_id || ''

  // Specific project workspace filter takes precedence inside project continents / project-scoped views
  if (target.islandKind === 'project') {
    return Boolean(target.workspace) && ws === target.workspace
  }

  if (target.section === 'projects') {
    if (target.workspace) return ws === target.workspace
    return tool === 'mc_workspaces' || tool === 'mc_index'
  }

  if (target.section === 'document' || target.section === 'wiki' || target.section === 'memory') {
    const matchWs = !target.workspace || ws === target.workspace || !ws
    if (!matchWs) return false
    if (target.section === 'wiki') return tool === 'assistant_knowledge' || tool === 'mc_wiki_write' || tool === 'mc_lookup'
    if (target.section === 'memory') return tool === 'mc_memory_write' || tool === 'assistant_memory' || tool === 'assistant_candidate'
    return tool === 'mc_lookup' || tool === 'assistant_search' || tool === 'mc_analyze' || tool === 'mc_ref'
  }

  if (target.section === 'personal') {
    if (target.personalView === 'records') return tool === 'assistant_record'
    if (target.personalView === 'reviews') return tool === 'assistant_review'
    if (target.personalView === 'candidates') return tool === 'assistant_candidate'
    return tool === 'assistant_todo' || tool === 'assistant_search' || tool === 'assistant_record'
  }

  if (target.islandKind === 'personal') {
    return /^assistant_(todo|record|review|candidate|search)$/.test(tool)
  }

  if (target.islandKind === 'wiki' || target.section === 'wiki-sources') {
    return tool === 'assistant_knowledge' || tool === 'mc_wiki_write' || tool === 'mc_memory_write' || tool === 'mc_lookup' || tool === 'assistant_memory'
  }

  if (target.islandKind === 'skills' || target.section === 'skills') {
    return tool === 'assistant_skill' || (target.islandKind === 'skills' && tool === 'assistant_candidate')
  }

  if (target.section === 'governance') {
    return tool === 'assistant_knowledge' || tool === 'assistant_memory' || tool === 'assistant_admin'
  }

  if (target.section === 'jobs') {
    return tool === 'mc_index' || tool === 'mc_job_status' || tool === 'mc_job_cancel'
  }

  if (target.islandKind === 'system' || target.section === 'credentials' || target.section === 'models') {
    return true
  }

  // System island / traces fall back to all recent calls
  return true
}

export function summarizeAgentVisits(traces: TraceRecord[]): AgentVisitSummary[] {
  const map = new Map<string, AgentVisitSummary>()
  for (const row of traces) {
    const client = friendlyClientName(row.client)
    const actor = row.actor || 'anonymous'
    const verified = row.caller?.identity_assurance === 'credential'
    const key = `${client}::${actor}`
    const existing = map.get(key)
    const isFailed = row.status === 'failed' || row.status === 'rejected' || row.status === 'interrupted'
    if (!existing) {
      map.set(key, {
        key,
        client,
        clientVersion: row.caller?.client_version || '',
        actor,
        verified,
        count: 1,
        failedCount: isFailed ? 1 : 0,
        lastAt: row.started_at || '',
        lastStatus: row.status || 'succeeded',
        tools: row.tool ? [row.tool] : [],
      })
    } else {
      existing.count++
      if (isFailed) existing.failedCount++
      if (row.started_at && row.started_at > existing.lastAt) {
        existing.lastAt = row.started_at
        existing.lastStatus = row.status || existing.lastStatus
      }
      if (row.tool && !existing.tools.includes(row.tool)) existing.tools.push(row.tool)
    }
  }
  return [...map.values()].sort((a, b) => (b.lastAt || '').localeCompare(a.lastAt || ''))
}

export interface TransportDiagnosis {
  count: number
  code: string
  message: string
}

export function diagnoseTransportErrors(traces: TraceRecord[]): TransportDiagnosis | null {
  const bad = traces.filter(
    t => t.tool === 'mcp.transport' && (t.status === 'rejected' || t.status === 'failed')
  )
  if (bad.length < 2) return null
  const first = bad[0]
  const code = first.error_code || 'MCP_HTTP_ERROR'
  const status = first.http_status
  const statusTag = status ? `HTTP ${status} / ${code}` : code
  if (status === 401 || code === 'UNAUTHORIZED' || code === 'FORBIDDEN') {
    return {
      count: bad.length,
      code,
      message: `检测到 ${bad.length} 次 MCP 鉴权被拒（${statusTag}）：请检查客户端 Bearer 令牌或凭据范围。`,
    }
  }
  if (status === 403 || code === 'REQUEST_REJECTED') {
    return {
      count: bad.length,
      code,
      message: `检测到 ${bad.length} 次 MCP 请求被拒绝（${statusTag}）：通常是 Host / Origin 校验未通过或访问权限受限。`,
    }
  }
  if (status === 404 || code === 'SESSION_OR_PATH_NOT_FOUND') {
    return {
      count: bad.length,
      code,
      message: `检测到 ${bad.length} 次 MCP 路径或会话不存在（${statusTag}）：常见于服务重启后客户端复用旧 mcp-session-id，或入口地址未以 /mcp 结尾。`,
    }
  }
  if (status === 400 || code === 'BAD_REQUEST') {
    return {
      count: bad.length,
      code,
      message: `检测到 ${bad.length} 次 MCP 请求格式异常（${statusTag}）：请检查客户端协议头或请求体。`,
    }
  }
  if (status === 406 || code === 'UNSUPPORTED_ACCEPT') {
    return {
      count: bad.length,
      code,
      message: `检测到 ${bad.length} 次 MCP 协商头缺失（${statusTag}）：请确保请求包含 Accept: application/json, text/event-stream。`,
    }
  }
  if (typeof status === 'number' && status >= 500) {
    return {
      count: bad.length,
      code,
      message: `检测到 ${bad.length} 次 MCP 服务端异常（${statusTag}）：请查看服务日志排查具体报错。`,
    }
  }
  return {
    count: bad.length,
    code,
    message: `检测到 ${bad.length} 次 MCP 传输异常（${statusTag}）：请核对入口地址（/mcp），或让客户端重新建立会话。`,
  }
}

export interface SessionRecord {
  id: string
  workspace_id?: string
  owner?: string
  status: 'active' | 'closed' | string
  revision?: number
  topic?: string
  intent: string
  progress?: string
  next_step?: string
  outcome?: string
  follow_up?: string
  branch?: string
  created_at?: string
  updated_at?: string
  closed_at?: string
}

export interface SessionTimelineStep {
  key: string
  title: string
  state: 'done' | 'running'
  summary: string
}

export function buildSessionTimelineSteps(session: SessionRecord): {
  percent: number
  completedCount: number
  steps: SessionTimelineStep[]
} {
  const closed = session.status === 'closed'
  const hasProgress = Boolean(session.progress?.trim())
  const steps: SessionTimelineStep[] = [
    {
      key: 'intent',
      title: session.topic ? `领受任务 · ${session.topic}` : '领受任务意图',
      state: 'done',
      summary: session.intent || '未填写任务意图',
    },
    {
      key: 'progress',
      title: '阶段推进与验证',
      state: closed || hasProgress ? 'done' : 'running',
      summary: session.progress?.trim() || (closed ? '直接完成交付，未记录中间检查点' : '正在检索上下文或推进代码修改…'),
    },
    {
      key: 'outcome',
      title: closed ? '结项结论' : '待办下一步',
      state: closed ? 'done' : 'running',
      summary: closed
        ? [session.outcome?.trim() || '已完成结项', session.follow_up?.trim() ? `后续：${session.follow_up.trim()}` : ''].filter(Boolean).join(' · ')
        : (session.next_step?.trim() || '进行中，待调用 mc_close 记录交付结论'),
    },
  ]
  const completedCount = steps.filter(s => s.state === 'done').length
  const percent = Math.round((completedCount / steps.length) * 100)
  return { percent, completedCount, steps }
}
