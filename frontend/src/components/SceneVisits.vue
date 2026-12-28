<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { api } from '../api'
import {
  buildSessionTimelineSteps,
  diagnoseTransportErrors,
  formatDurationShort,
  formatRelativeTime,
  friendlyClientName,
  friendlyToolName,
  matchTraceToScene,
  summarizeAgentVisits,
  type SceneFilterTarget,
  type SessionRecord,
  type TraceRecord,
} from '../world/data/sceneVisits'

interface JobBrief {
  id: string
  workspace_id?: string
  status: string
  phase?: string
  progress?: number
  started_at?: string
  finished_at?: string
  created_at?: string
  incremental?: { mode?: string; fast_path?: boolean }
}

const props = withDefaults(defineProps<{
  target: SceneFilterTarget
  label?: string
  /** 'strip' sits compactly inside WorldDrawer / 2D pages; 'popover' opens from an island HUD. */
  variant?: 'strip' | 'popover'
  /** Show delivery sessions (mc_start / mc_resume / mc_close) and index jobs tabs. */
  showJobsTab?: boolean
}>(), {
  label: '当前场景',
  variant: 'strip',
  showJobsTab: false,
})

const emit = defineEmits<{
  openTraces: []
  openJobs: []
}>()

const expanded = ref(props.variant === 'popover')
const tab = ref<'visits' | 'sessions' | 'jobs'>('visits')
const loading = ref(false)
const error = ref('')
const traces = ref<TraceRecord[]>([])
const sessions = ref<SessionRecord[]>([])
const sessionIdx = ref(0)
const jobs = ref<JobBrief[]>([])
const jobIdx = ref(0)
const now = ref(Date.now())
const copiedMcp = ref(false)

let loadSeq = 0
let copyTimer: ReturnType<typeof setTimeout> | undefined
const clockTimer = setInterval(() => { now.value = Date.now() }, 30000)
onUnmounted(() => {
  loadSeq++
  clearInterval(clockTimer)
  clearTimeout(copyTimer)
})

const PHASE_LABELS: Record<string, string> = {
  queued: '等待调度',
  scheduling: '任务调度',
  scanning: '扫描源码',
  chunking: '源码分块',
  parsing: '解析代码',
  relations: '解析调用关系',
  services: '服务分析',
  knowledge: '读取知识',
  embedding: '向量化',
  publishing: '发布索引',
}

const STATUS_LABELS: Record<string, string> = {
  queued: '排队中',
  running: '进行中',
  succeeded: '已完成',
  failed: '失败',
  cancelled: '已取消',
  interrupted: '已中断',
  rejected: '已拒绝',
}

const mcpEndpoint = computed(() => `${window.location.origin}/mcp`)
const agents = computed(() => summarizeAgentVisits(traces.value))
const transportHint = computed(() => diagnoseTransportErrors(traces.value))
const activeSession = computed(() => sessions.value[sessionIdx.value] || null)
const activeSessionTimeline = computed(() => activeSession.value ? buildSessionTimelineSteps(activeSession.value) : null)
const activeJob = computed(() => jobs.value[jobIdx.value] || null)
const showTabs = computed(() => props.showJobsTab || sessions.value.length > 0)

async function copyMcpEndpoint() {
  try {
    await navigator.clipboard.writeText(mcpEndpoint.value)
    copiedMcp.value = true
    clearTimeout(copyTimer)
    copyTimer = setTimeout(() => { copiedMcp.value = false }, 2200)
  } catch {
    copiedMcp.value = false
  }
}

function jobElapsed(job: JobBrief): string {
  if (!job.started_at) return '未开始'
  const start = Date.parse(job.started_at)
  const end = job.finished_at ? Date.parse(job.finished_at) : now.value
  if (!Number.isFinite(start) || !Number.isFinite(end)) return '—'
  const s = Math.max(0, Math.floor((end - start) / 1000))
  if (s < 60) return `${s} 秒`
  return `${Math.floor(s / 60)} 分 ${s % 60} 秒`
}

function sessionElapsed(session: SessionRecord): string {
  if (!session.created_at) return '—'
  const start = Date.parse(session.created_at)
  const end = session.closed_at ? Date.parse(session.closed_at) : now.value
  if (!Number.isFinite(start) || !Number.isFinite(end)) return '—'
  const s = Math.max(0, Math.floor((end - start) / 1000))
  if (s < 60) return '<1 分钟'
  if (s < 3600) return `${Math.floor(s / 60)} 分钟`
  return `${Math.floor(s / 3600)} 小时 ${Math.floor((s % 3600) / 60)} 分`
}

function jobPercent(job: JobBrief): number {
  if (job.status === 'succeeded') return 100
  const val = Number(job.progress || 0)
  return Number.isFinite(val) ? Math.min(100, Math.max(0, Math.round(val))) : 0
}

async function fetchData() {
  const seq = ++loadSeq
  loading.value = true
  error.value = ''
  try {
    const query = new URLSearchParams({ page: '1', page_size: '50' })
    if (props.target.islandKind === 'project' && props.target.workspace) {
      query.set('workspace_id', props.target.workspace)
    } else if (props.target.section === 'projects' && props.target.workspace) {
      query.set('workspace_id', props.target.workspace)
    }
    const wantSessions = props.showJobsTab || props.target.islandKind === 'project' || props.target.section === 'projects' || props.target.islandKind === 'system'
    const sessionQuery = new URLSearchParams({ page: '1', page_size: '15' })
    if (props.target.workspace) sessionQuery.set('workspace_id', props.target.workspace)
    const sessionsPromise = wantSessions
      ? api(`/sessions?${sessionQuery}`).catch(() => ({ items: [] }))
      : Promise.resolve({ items: [] })
    const jobsPromise = props.showJobsTab
      ? api('/jobs?' + new URLSearchParams({
          page: '1',
          page_size: '10',
          ...(props.target.workspace ? { workspace_id: props.target.workspace } : {}),
        })).catch(() => ({ items: [] }))
      : Promise.resolve({ items: [] })
    const [traceResp, sessionResp, jobResp] = await Promise.all([
      api(`/call-traces?${query}`),
      sessionsPromise,
      jobsPromise,
    ])
    if (seq !== loadSeq) return
    const rows: TraceRecord[] = Array.isArray(traceResp?.items) ? traceResp.items : []
    traces.value = rows.filter(row => matchTraceToScene(row, props.target))
    sessions.value = Array.isArray(sessionResp?.items) ? sessionResp.items : []
    sessionIdx.value = 0
    const jobItems: JobBrief[] = Array.isArray(jobResp?.items) ? jobResp.items : []
    jobs.value = props.target.workspace
      ? jobItems.filter(j => j.workspace_id === props.target.workspace)
      : jobItems
    jobIdx.value = 0
  } catch (err) {
    if (seq !== loadSeq) return
    error.value = err instanceof Error ? err.message : '暂时无法读取来访记录'
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

watch(
  () => [props.target.section, props.target.personalView, props.target.workspace, props.target.islandKind, props.showJobsTab],
  () => {
    void fetchData()
  },
  { immediate: true }
)

function agentDotClass(status: string) {
  if (status === 'failed' || status === 'rejected' || status === 'interrupted') return 'fail'
  if (status === 'running' || status === 'queued') return 'run'
  return 'ok'
}
</script>

<template>
  <section :class="['scene-visits', variant]" :aria-label="`${label}近期来访 Agent`">
    <div v-if="variant === 'strip'" class="sv-strip-head" @click="expanded = !expanded">
      <div class="sv-strip-summary">
        <span class="sv-title">近期来访</span>
        <span v-if="loading && !agents.length && !sessions.length" class="sv-muted">读取中…</span>
        <span v-else-if="error" class="sv-err">{{ error }}</span>
        <span v-else-if="!agents.length && !sessions.length" class="sv-muted">暂无 Agent 访问过这里</span>
        <div v-else class="sv-chips">
          <span v-for="ag in agents.slice(0, 3)" :key="ag.key" class="sv-chip" :title="`${ag.client} · ${ag.count} 次 · ${formatRelativeTime(ag.lastAt, now)}`">
            <i :class="['sv-dot', agentDotClass(ag.lastStatus)]"></i>
            <strong>{{ ag.client }}</strong>
            <small>{{ ag.count }}次 · {{ formatRelativeTime(ag.lastAt, now) }}</small>
          </span>
          <span v-if="agents.length > 3" class="sv-more-count">+{{ agents.length - 3 }}</span>
          <span v-if="sessions.length" class="sv-session-pill">{{ sessions.length }} 个交付会话</span>
        </div>
      </div>
      <button type="button" class="sv-toggle" :aria-expanded="expanded" @click.stop="expanded = !expanded">
        {{ expanded ? '收起' : '明细' }}
      </button>
    </div>

    <div v-if="expanded" class="sv-panel">
      <div v-if="transportHint" class="sv-self-heal" role="status">
        <p>{{ transportHint.message }}</p>
        <div class="sv-heal-actions">
          <code>{{ mcpEndpoint }}</code>
          <button type="button" @click="copyMcpEndpoint">{{ copiedMcp ? '已复制' : '复制 /mcp 地址' }}</button>
        </div>
      </div>

      <div v-if="showTabs" class="sv-tabs" role="tablist">
        <button type="button" role="tab" :aria-selected="tab === 'visits'" :class="{ active: tab === 'visits' }" @click="tab = 'visits'">
          来访 Agent <span class="sv-count">{{ traces.length }}</span>
        </button>
        <button type="button" role="tab" :aria-selected="tab === 'sessions'" :class="{ active: tab === 'sessions' }" @click="tab = 'sessions'">
          交付会话 <span class="sv-count">{{ sessions.length }}</span>
        </button>
        <button v-if="showJobsTab" type="button" role="tab" :aria-selected="tab === 'jobs'" :class="{ active: tab === 'jobs' }" @click="tab = 'jobs'">
          索引进度 <span class="sv-count">{{ jobs.length }}</span>
        </button>
        <button type="button" class="sv-refresh" :disabled="loading" @click="fetchData" aria-label="刷新来访与进度">刷新</button>
      </div>
      <div v-else class="sv-subhead">
        <span>{{ label }} · 最近 {{ traces.length }} 次调用</span>
        <div class="sv-subhead-actions">
          <button type="button" class="sv-link" :disabled="loading" @click="fetchData">刷新</button>
          <button type="button" class="sv-link" @click="emit('openTraces')">全部监控</button>
        </div>
      </div>

      <template v-if="tab === 'visits' || !showTabs">
        <p v-if="error" class="sv-err">{{ error }}</p>
        <p v-else-if="loading && !traces.length" class="sv-empty">正在读取近期来访记录…</p>
        <p v-else-if="!traces.length" class="sv-empty">最近暂无 Agent 访问过「{{ label }}」。连接 Agent 后调用记录会自动出现在这里。</p>
        <template v-else>
          <ul class="sv-agent-list">
            <li v-for="ag in agents" :key="ag.key" class="sv-agent-row">
              <i :class="['sv-dot', agentDotClass(ag.lastStatus)]"></i>
              <div class="sv-agent-main">
                <div class="sv-agent-top">
                  <strong>{{ ag.client }}</strong>
                  <span v-if="ag.clientVersion" class="sv-ver">{{ ag.clientVersion }}</span>
                  <span :class="['sv-badge', ag.verified ? 'verified' : '']">{{ ag.verified ? '凭据' : '自报' }}</span>
                </div>
                <p class="sv-agent-tools">{{ ag.tools.slice(0, 3).map(friendlyToolName).join('、') }}<span v-if="ag.tools.length > 3"> 等</span></p>
              </div>
              <div class="sv-agent-meta">
                <strong>{{ ag.count }} 次</strong>
                <small>{{ formatRelativeTime(ag.lastAt, now) }}</small>
              </div>
            </li>
          </ul>
          <details class="sv-timeline-fold">
            <summary>查看最近明细（{{ Math.min(traces.length, 8) }} 条）</summary>
            <ul class="sv-call-list">
              <li v-for="row in traces.slice(0, 8)" :key="row.id">
                <i :class="['sv-dot', agentDotClass(row.status)]"></i>
                <span class="sv-call-tool" :title="row.tool">{{ friendlyToolName(row.tool) }}</span>
                <span class="sv-call-client">{{ friendlyClientName(row.client) }}</span>
                <span class="sv-call-time">{{ formatRelativeTime(row.started_at, now) }} · {{ formatDurationShort(row.duration_ms) }}</span>
              </li>
            </ul>
          </details>
          <div v-if="showTabs" class="sv-footer">
            <button type="button" class="sv-link" @click="emit('openTraces')">在调用监控中查看完整链路 →</button>
          </div>
        </template>
      </template>

      <template v-else-if="tab === 'sessions'">
        <p v-if="!sessions.length" class="sv-empty">暂无 Agent 交付会话。Agent 调用 <code>mc_start</code> / <code>mc_resume</code> / <code>mc_close</code> 后会在此生成任务树。</p>
        <div v-else-if="activeSession && activeSessionTimeline" class="sv-job-card">
          <div class="sv-job-switcher">
            <button type="button" :disabled="sessionIdx <= 0" aria-label="上一条会话" @click="sessionIdx--">‹</button>
            <span class="sv-session-head-title" :title="activeSession.intent">{{ activeSession.topic || activeSession.intent.slice(0, 22) || '交付会话' }} · {{ sessionIdx + 1 }} / {{ sessions.length }}</span>
            <button type="button" :disabled="sessionIdx >= sessions.length - 1" aria-label="下一条会话" @click="sessionIdx++">›</button>
          </div>
          <div class="sv-job-head">
            <span class="sv-muted">进度<template v-if="activeSession.branch"> · <code>{{ activeSession.branch }}</code></template></span>
            <span :class="['sv-state-pill', activeSession.status === 'closed' ? 'succeeded' : 'running']">
              {{ activeSession.status === 'closed' ? '已结项' : '进行中' }}
            </span>
          </div>
          <div class="sv-progress-row">
            <div class="sv-track">
              <div :class="['sv-fill', activeSession.status === 'closed' ? 'succeeded' : 'running']" :style="{ width: activeSessionTimeline.percent + '%' }"></div>
            </div>
            <strong>{{ activeSessionTimeline.completedCount }}/{{ activeSessionTimeline.steps.length }}</strong>
          </div>
          <div class="sv-job-foot">
            <span>{{ formatRelativeTime(activeSession.updated_at || activeSession.created_at || '', now) }}更新</span>
            <span>历时 {{ sessionElapsed(activeSession) }}</span>
          </div>
          <ul class="sv-session-steps">
            <li v-for="step in activeSessionTimeline.steps" :key="step.key" class="sv-session-step">
              <span :class="['sv-step-mark', step.state]" aria-hidden="true">{{ step.state === 'done' ? '✓' : '•' }}</span>
              <div class="sv-step-content">
                <div class="sv-step-row">
                  <strong>{{ step.title }}</strong>
                  <span :class="['sv-mini-pill', step.state]">{{ step.state === 'done' ? '已完成' : '进行中' }}</span>
                </div>
                <p>{{ step.summary }}</p>
              </div>
            </li>
          </ul>
        </div>
      </template>

      <template v-else>
        <p v-if="!jobs.length" class="sv-empty">暂无该场景的索引任务记录。</p>
        <div v-else-if="activeJob" class="sv-job-card">
          <div class="sv-job-switcher">
            <button type="button" :disabled="jobIdx <= 0" aria-label="上一条任务" @click="jobIdx--">‹</button>
            <span>{{ jobIdx + 1 }} / {{ jobs.length }}</span>
            <button type="button" :disabled="jobIdx >= jobs.length - 1" aria-label="下一条任务" @click="jobIdx++">›</button>
          </div>
          <div class="sv-job-head">
            <span class="sv-muted">进度</span>
            <span :class="['sv-state-pill', activeJob.status]">{{ STATUS_LABELS[activeJob.status] || activeJob.status }}</span>
          </div>
          <div class="sv-progress-row">
            <div class="sv-track"><div :class="['sv-fill', activeJob.status]" :style="{ width: jobPercent(activeJob) + '%' }"></div></div>
            <strong>{{ jobPercent(activeJob) }}%</strong>
          </div>
          <div class="sv-job-foot">
            <span>{{ activeJob.status === 'succeeded' ? '全部阶段已完成' : (PHASE_LABELS[activeJob.phase || ''] || activeJob.phase || '等待中') }}<template v-if="activeJob.incremental?.fast_path"> · 零拷贝复用</template></span>
            <span>耗时 {{ jobElapsed(activeJob) }}</span>
          </div>
          <div class="sv-footer">
            <button type="button" class="sv-link" @click="emit('openJobs')">查看完整任务详情 →</button>
          </div>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.scene-visits.strip {
  margin: 0 0 14px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: color-mix(in srgb, var(--surface-alt) 68%, var(--surface));
  overflow: hidden;
}

.scene-visits.popover {
  width: min(390px, calc(100vw - 32px));
  border: 1px solid var(--line-accent);
  border-radius: 14px;
  background: var(--surface);
  box-shadow: 0 18px 46px var(--overlay-shadow);
  overflow: hidden;
}

.sv-strip-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 12px;
  cursor: pointer;
}

.sv-strip-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-wrap: wrap;
}

.sv-title {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.04em;
  color: var(--accent);
  white-space: nowrap;
}

.sv-chips {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}

.sv-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--surface-raised);
  font-size: 11px;
  color: var(--ink);
}

.sv-chip small {
  color: var(--muted);
  font-size: 10px;
}

.sv-session-pill {
  font-size: 10px;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--positive-surface);
  color: var(--positive);
  font-weight: 600;
}

.sv-more-count {
  font-size: 11px;
  color: var(--muted);
}

.sv-toggle {
  padding: 3px 9px;
  font-size: 11px;
  border-radius: 999px;
  background: var(--surface-raised);
  color: var(--ink-secondary);
  border: 1px solid var(--line-control);
  flex-shrink: 0;
}

.sv-panel {
  padding: 10px 12px 12px;
  border-top: 1px solid var(--line);
  background: var(--surface);
}

.scene-visits.popover .sv-panel {
  border-top: 0;
  padding: 12px 14px 14px;
}

.sv-self-heal {
  margin-bottom: 10px;
  padding: 9px 11px;
  border-radius: 10px;
  border: 1px solid var(--line-accent);
  background: var(--caution-surface);
  color: var(--caution);
  font-size: 11.5px;
  line-height: 1.5;
}

.sv-self-heal p {
  margin: 0 0 6px;
}

.sv-heal-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.sv-heal-actions code {
  font-size: 11px;
  padding: 2px 6px;
  border-radius: 5px;
  background: var(--surface);
  color: var(--ink);
}

.sv-heal-actions button {
  padding: 3px 9px;
  font-size: 11px;
  border-radius: 6px;
  background: var(--accent-fill);
  border-color: var(--accent-fill);
  color: #fff;
  font-weight: 600;
}

.sv-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  border-bottom: 1px solid var(--line);
  padding-bottom: 8px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.sv-tabs button[role="tab"] {
  border: 0;
  border-bottom: 2px solid transparent;
  border-radius: 0;
  background: transparent;
  padding: 4px 7px;
  font-size: 12px;
  color: var(--muted);
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.sv-tabs button[role="tab"].active {
  color: var(--accent);
  border-bottom-color: var(--accent);
  font-weight: 600;
}

.sv-count {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--surface-hover);
  color: var(--ink-secondary);
}

.sv-refresh {
  margin-left: auto;
  padding: 3px 8px;
  font-size: 11px;
  border-radius: 6px;
}

.sv-subhead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  color: var(--muted);
  margin-bottom: 8px;
}

.sv-subhead-actions {
  display: flex;
  gap: 10px;
}

.sv-link {
  border: 0;
  padding: 0;
  background: transparent;
  color: var(--accent);
  font-size: 11px;
  font-weight: 600;
}

.sv-muted, .sv-empty {
  font-size: 12px;
  color: var(--muted);
  margin: 0;
}

.sv-empty {
  padding: 10px 2px;
  line-height: 1.6;
}

.sv-err {
  font-size: 12px;
  color: var(--negative);
  margin: 0;
}

.sv-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
  background: var(--muted);
}

.sv-dot.ok { background: var(--positive); }
.sv-dot.run { background: var(--caution); }
.sv-dot.fail { background: var(--negative); }

.sv-agent-list, .sv-call-list, .sv-session-steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 8px;
}

.sv-agent-row {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 7px 9px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: var(--surface-raised);
}

.sv-agent-main {
  flex: 1;
  min-width: 0;
}

.sv-agent-top {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.sv-ver {
  font-size: 10px;
  color: var(--muted);
}

.sv-badge {
  font-size: 10px;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--surface-hover);
  color: var(--muted);
}

.sv-badge.verified {
  background: var(--positive-surface);
  color: var(--positive);
}

.sv-agent-tools {
  margin: 2px 0 0;
  font-size: 11px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.sv-agent-meta {
  text-align: right;
  font-size: 11px;
  flex-shrink: 0;
}

.sv-agent-meta strong {
  display: block;
  color: var(--ink);
}

.sv-agent-meta small {
  color: var(--muted);
  font-size: 10px;
}

.sv-timeline-fold {
  margin-top: 8px;
}

.sv-timeline-fold summary {
  cursor: pointer;
  font-size: 11px;
  color: var(--muted);
}

.sv-call-list {
  margin-top: 6px;
  gap: 5px;
}

.sv-call-list li {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--ink-secondary);
}

.sv-call-tool {
  font-weight: 500;
  color: var(--ink);
}

.sv-call-client {
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sv-call-time {
  margin-left: auto;
  color: var(--muted);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.sv-footer {
  margin-top: 10px;
  display: flex;
  justify-content: flex-end;
}

.sv-job-card {
  display: grid;
  gap: 10px;
}

.sv-job-switcher {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
  color: var(--muted);
}

.sv-session-head-title {
  flex: 1;
  text-align: center;
  font-weight: 600;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.sv-job-switcher button {
  padding: 2px 9px;
  font-size: 15px;
  line-height: 1.2;
}

.sv-job-head, .sv-job-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  color: var(--muted);
}

.sv-state-pill, .sv-mini-pill {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background: var(--surface-hover);
  color: var(--ink-secondary);
}

.sv-mini-pill {
  font-size: 10px;
  padding: 1px 6px;
}

.sv-state-pill.succeeded, .sv-mini-pill.done { background: var(--positive-surface); color: var(--positive); }
.sv-state-pill.running, .sv-state-pill.queued, .sv-mini-pill.running { background: var(--caution-surface); color: var(--caution); }
.sv-state-pill.failed, .sv-state-pill.interrupted { background: var(--negative-surface); color: var(--negative); }

.sv-progress-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.sv-track {
  flex: 1;
  height: 8px;
  border-radius: 999px;
  background: var(--surface-alt);
  overflow: hidden;
}

.sv-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--accent-fill);
  transition: width 260ms ease;
}

.sv-fill.succeeded { background: var(--positive); }
.sv-fill.failed, .sv-fill.interrupted { background: var(--negative); }
.sv-fill.running { background: var(--caution); }

.sv-session-step {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 7px 9px;
  border-radius: 9px;
  border: 1px solid var(--line);
  background: var(--surface-raised);
}

.sv-step-mark {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 10px;
  font-weight: 700;
  flex-shrink: 0;
  margin-top: 1px;
}

.sv-step-mark.done { background: var(--positive-surface); color: var(--positive); }
.sv-step-mark.running { background: var(--caution-surface); color: var(--caution); }

.sv-step-content {
  flex: 1;
  min-width: 0;
}

.sv-step-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 12px;
}

.sv-step-content p {
  margin: 3px 0 0;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--muted);
  overflow-wrap: anywhere;
}
</style>
