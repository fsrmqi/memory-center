<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { noteSession, type Workspace } from '../api'
import { readDraft, removeDraft, storeDraft } from '../drafts'
import { leaveGuards } from '../navigation'
import { confirmAction } from '../confirmation'
import { readSearchHit, unifiedSearch, type SearchHit } from '../unifiedSearch'
import { quickCaptureNote } from '../world/data/worldStore'

const props = withDefaults(defineProps<{
  workspaces: Workspace[]
  selected: string
  localAuth: boolean
  /** 'dock' renders bottom floating bar (3D); 'modal' renders centered palette (2D ⌘K). */
  mode?: 'dock' | 'modal'
  open?: boolean
  initialMode?: 'search' | 'note'
}>(), {
  mode: 'dock',
  open: true,
})

const emit = defineEmits<{
  'update:open': [value: boolean]
  selectHit: [hit: SearchHit]
  highlightTarget: [info: { workspaceId?: string; source?: string }]
}>()

const inputEl = ref<HTMLInputElement | null>(null)
const draftKey = 'mc:world:note:' + (props.localAuth ? 'local' : noteSession.value)
const saved = readDraft(draftKey)
const note = ref<string>(saved?.text || '')
let captureKey = saved?.key || crypto.randomUUID()
const query = ref('')
const omniMode = ref<'search' | 'note'>(props.mode === 'dock' && note.value ? 'note' : 'search')
const saving = ref(false)
const searching = ref(false)
const busy = computed(() => omniMode.value === 'note' ? saving.value : searching.value)
const detail = ref<SearchHit>()
const body = ref('')
const readError = ref('')
let previousFocus: HTMLElement | null = null
const hits = ref<SearchHit[] | null>(null)
const sourceFilter = ref('')
const sources = computed(() => [...new Map(hits.value?.map(h => [h.source, h.group]))])
const visibleHits = computed(() => sourceFilter.value
  ? hits.value?.filter(hit => hit.source === sourceFilter.value) : hits.value)
function filterSource(source: string) {
  sourceFilter.value = source
  activeIdx.value = visibleHits.value?.length ? 0 : -1
  inputEl.value?.focus()
  scrollActiveOption(activeIdx.value)
}
const statusText = ref('')
const nextPage = ref('')
const activeIdx = ref(-1)
const draftWarning = ref(false)
let searchVersion = 0

const text = computed({
  get: () => (omniMode.value === 'note' ? note.value : query.value),
  set: v => {
    if (omniMode.value === 'note') note.value = v
    else query.value = v
  },
})

watch(note, val => {
  captureKey = crypto.randomUUID()
  if (!val) removeDraft(draftKey)
  draftWarning.value = !!val && !storeDraft(draftKey, { text: val, key: captureKey })
}, { flush: 'sync' })

watch([query, omniMode, () => props.selected], clearResults)

watch(() => props.open, isOpen => {
  if (props.mode !== 'modal') return
  if (isOpen) {
    previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    focus(props.initialMode)
  } else {
    clearResults()
    previousFocus?.focus({ preventScroll: true })
    previousFocus = null
  }
})

function canLeaveNote() {
  return !draftWarning.value || confirmAction(
    '浏览器无法保存速记草稿，离开会丢失内容。',
    '放弃草稿',
    { title: '放弃速记草稿？', cancel: '继续编辑', destructive: true }
  )
}
function warnUnload(e: BeforeUnloadEvent) {
  if (draftWarning.value) { e.preventDefault(); e.returnValue = '' }
}
leaveGuards.add(canLeaveNote)
window.addEventListener('beforeunload', warnUnload)
onUnmounted(() => {
  searchVersion++
  leaveGuards.delete(canLeaveNote)
  window.removeEventListener('beforeunload', warnUnload)
})

function focus(mode: 'search' | 'note' = 'search') {
  omniMode.value = mode
  void nextTick(() => inputEl.value?.focus())
}

function clearResults() {
  const hadResults = !!hits.value
  searchVersion++
  searching.value = false
  detail.value = undefined
  sourceFilter.value = ''
  hits.value = null
  activeIdx.value = -1
  nextPage.value = ''
  statusText.value = ''
  if (hadResults) emit('highlightTarget', {})
}

function closeModal() {
  clearResults()
  emit('update:open', false)
}

async function submit(append = false) {
  const clean = text.value.trim()
  if (!clean || busy.value) return
  const version = ++searchVersion
  if (omniMode.value === 'note') {
    saving.value = true
    const key = captureKey
    try {
      if (await quickCaptureNote(clean, key) && key === captureKey) {
        note.value = ''
        if (props.mode === 'modal' && version === searchVersion) closeModal()
      }
    } finally {
      saving.value = false
    }
    return
  }
  searching.value = true
  detail.value = undefined
  try {
    const workspace = props.workspaces.find(w => w.workspace_id === props.selected && w.status === 'active')
    const page = await unifiedSearch(clean, workspace?.workspace_id || '', append ? nextPage.value : '', true)
    if (version !== searchVersion) return
    const nextHits = [...(append ? hits.value || [] : []), ...page.groups.flatMap(g => g.hits)]
    nextPage.value = page.cursor
    const unavailable = page.groups.filter(g => g.error).map(g => g.label)
    statusText.value = append ? statusText.value : 'Wiki 与项目仅展示最相关结果。'
    if (unavailable.length && !append) statusText.value += unavailable.join('、') + '暂时无法查询。'
    hits.value = nextHits
    if (!append) sourceFilter.value = ''
    activeIdx.value = visibleHits.value?.length ? 0 : -1
    const wsHit = nextHits.find(h => h.workspaceId)
    if (wsHit?.workspaceId) emit('highlightTarget', { workspaceId: wsHit.workspaceId, source: 'project' })
    else if (nextHits.some(h => h.source === 'wiki')) emit('highlightTarget', { source: 'wiki' })
  } catch (err) {
    if (version === searchVersion) {
      statusText.value = err instanceof Error ? err.message : '查询失败，请重试'
      hits.value ||= []
    }
  } finally {
    if (version === searchVersion) searching.value = false
  }
}

async function pickHit(hit: SearchHit) {
  const version = ++searchVersion
  searching.value = false
  detail.value = hit
  body.value = '正在读取…'
  readError.value = ''
  inputEl.value?.focus()
  try {
    const content = await readSearchHit(hit)
    if (version === searchVersion) body.value = content
  } catch (error) {
    if (version === searchVersion) readError.value = error instanceof Error ? error.message : '暂时无法读取正文'
  }
}

function backToResults() {
  searchVersion++
  detail.value = undefined
  inputEl.value?.focus()
  scrollActiveOption(activeIdx.value)
}

function visitSection(hit: SearchHit) {
  clearResults()
  if (props.mode === 'modal') emit('update:open', false)
  emit('selectHit', hit)
}

function scrollActiveOption(idx: number) {
  if (idx < 0) return
  void nextTick(() => {
    const el = document.getElementById(`omni-opt-${props.mode}-${idx}`)
    el?.scrollIntoView({ block: 'nearest' })
  })
}

function cycleFocus(e: KeyboardEvent) {
  if (props.mode !== 'modal' || !(e.currentTarget instanceof HTMLElement)) return
  const controls = e.currentTarget.querySelectorAll<HTMLElement>('button:enabled, input:enabled')
  const first = controls[0]
  const last = controls[controls.length - 1]
  if (e.target === (e.shiftKey ? first : last)) {
    e.preventDefault()
    ;(e.shiftKey ? last : first).focus()
  }
}

function onInputKeydown(e: KeyboardEvent) {
  if (e.isComposing) return
  if (e.key === 'Escape') {
    e.stopPropagation()
    if (detail.value) {
      backToResults()
    } else if (visibleHits.value || searching.value) {
      clearResults()
    } else if (props.mode === 'modal') {
      closeModal()
    } else {
      inputEl.value?.blur()
    }
    return
  }
  if (detail.value && e.key === 'Enter') {
    e.preventDefault()
    return
  }
  if (detail.value || omniMode.value !== 'search' || !visibleHits.value?.length) return
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    activeIdx.value = (activeIdx.value + 1) % visibleHits.value.length
    scrollActiveOption(activeIdx.value)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    activeIdx.value = (activeIdx.value - 1 + visibleHits.value.length) % visibleHits.value.length
    scrollActiveOption(activeIdx.value)
  } else if (e.key === 'Enter' && activeIdx.value >= 0 && visibleHits.value[activeIdx.value] && !e.isComposing) {
    e.preventDefault()
    pickHit(visibleHits.value[activeIdx.value])
  }
}

defineExpose({ focus, clearResults })
</script>

<template>
  <Teleport to="body" :disabled="mode !== 'modal'">
    <div
      v-show="open"
      @keydown.esc="onInputKeydown"
      @keydown.tab="cycleFocus"
      :class="mode === 'modal' ? 'omni-backdrop' : 'omnibar-dock'"
      :role="mode === 'modal' ? 'dialog' : undefined"
      :aria-modal="mode === 'modal' ? 'true' : undefined"
      :aria-label="mode === 'modal' ? '寻脉与随手记' : undefined"
      @pointerdown.self="mode === 'modal' && closeModal()"
    >
      <div :class="['omnibar-shell', mode]">
        <p v-if="draftWarning" class="omni-warn" role="alert">浏览器无法暂存速记，请在离开前保存。</p>

        <form class="omnibar" @submit.prevent="submit(false)">
          <div class="omni-modes" role="group" aria-label="输入方式">
            <button
              type="button"
              :aria-pressed="omniMode === 'search'"
              :class="{ active: omniMode === 'search' }"
              @click="omniMode = 'search'; inputEl?.focus()"
            >
              寻脉
            </button>
            <button
              type="button"
              :aria-pressed="omniMode === 'note'"
              :class="{ active: omniMode === 'note' }"
              @click="omniMode = 'note'; clearResults(); inputEl?.focus()"
            >
              随手记
            </button>
          </div>
          <input
            ref="inputEl"
            v-model="text"
            :role="omniMode === 'search' ? 'combobox' : undefined"
            :aria-expanded="omniMode === 'search' ? !!visibleHits?.length && !detail : undefined"
            :aria-controls="visibleHits?.length && !detail ? `omni-list-${mode}` : undefined"
            :aria-activedescendant="!detail && visibleHits && activeIdx >= 0 ? `omni-opt-${mode}-${activeIdx}` : undefined"
            :maxlength="omniMode === 'search' ? 200 : 500"
            :placeholder="omniMode === 'search' ? '搜问题、记忆或代码符号（↑↓ 选结果，回车直达）…' : '记下一个想法或发现，回车即存…'"
            aria-label="寻脉与随手记输入框"
            :aria-busy="busy"
            @keydown="onInputKeydown"
          />
          <button type="submit" class="omni-submit" :disabled="busy || !text.trim()">
            {{ busy ? '…' : omniMode === 'search' ? '寻脉' : '记下' }}
          </button>
        </form>

        <section v-if="detail" :key="detail.key" class="omni-results" :class="{ 'modal-results': mode === 'modal' }" aria-label="命中详情">
          <div class="omni-results-head">
            <button type="button" @click="backToResults">返回结果 Esc</button>
            <button type="button" @click="visitSection(detail)">进入{{ detail.group }}</button>
          </div>
          <h3>{{ detail.title }}</h3>
          <p v-if="detail.location" class="omni-status">{{ detail.location }}</p>
          <p v-if="readError" role="alert">{{ readError }} <button type="button" @click="pickHit(detail)">重试</button></p>
          <pre v-else class="omni-body" aria-live="polite">{{ body }}</pre>
        </section>
        <div v-else-if="visibleHits" class="omni-results" :class="{ 'modal-results': mode === 'modal' }">
          <div class="omni-results-head">
            <span>寻脉结果 · {{ visibleHits.length }} 条</span>
            <button type="button" @click="clearResults(); inputEl?.focus()">收起 Esc</button>
          </div>
          <div v-if="sources.length > 1" class="omni-filters" role="group" aria-label="筛选当前结果">
            <button type="button" :aria-pressed="!sourceFilter" @click="filterSource('')">全部</button>
            <button v-for="[source,label] in sources" :key="source" type="button"
                    :aria-pressed="sourceFilter === source" @click="filterSource(source)">{{ label }}</button>
          </div>
          <p v-if="statusText" class="omni-status" role="status">{{ statusText }}</p>
          <p v-if="!visibleHits.length" class="omni-empty">本次查询未返回结果。</p>
          <div v-else :id="`omni-list-${mode}`" class="omni-hit-list" role="listbox" aria-label="寻脉结果">
            <button
              v-for="(hit, idx) in visibleHits"
              :id="`omni-opt-${mode}-${idx}`"
              :key="hit.id"
              type="button"
              role="option"
              :aria-selected="activeIdx === idx"
              class="omni-hit"
              :class="{ active: activeIdx === idx }"
              @mouseenter="activeIdx = idx"
              @click="pickHit(hit)"
            >
              <div class="omni-hit-top">
                <span class="omni-hit-tag">{{ hit.group }}</span>
                <span class="omni-hit-loc">{{ hit.location }}</span>
              </div>
              <strong>{{ hit.title }}</strong>
              <p v-if="hit.excerpt">{{ hit.excerpt }}</p>
            </button>
          </div>
          <button v-if="nextPage" type="button" class="omni-more" :disabled="busy" @click="submit(true)">加载更多</button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.omnibar-dock {
  position: absolute;
  left: 50%;
  bottom: 20px;
  transform: translateX(-50%);
  width: min(580px, calc(100vw - 32px));
  z-index: 22;
}

.omni-backdrop {
  position: fixed;
  inset: 0;
  background: var(--scrim);
  backdrop-filter: blur(4px);
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding-top: 12vh;
  z-index: 55;
}

.omnibar-shell.dock { display: flex; flex-direction: column; }
.dock .omni-results { order: -1; }
.omni-body { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 14px; line-height: 1.65; }
.omni-results h3 { overflow-wrap: anywhere; }
.omni-hit { min-width: 0; overflow-wrap: anywhere; }

.omnibar-shell.modal {
  width: min(620px, calc(100vw - 32px));
  display: grid;
  gap: 10px;
}

.omnibar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--surface) 95%, transparent);
  border: 1px solid var(--line-accent);
  color: var(--ink);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  box-shadow: 0 12px 34px var(--overlay-shadow);
}

.omni-modes {
  display: inline-flex;
  background: var(--surface-alt);
  border-radius: 999px;
  padding: 2px;
  flex-shrink: 0;
}

.omni-modes button {
  border: none;
  background: transparent;
  color: var(--ink-secondary);
  font-size: 12px;
  font-weight: 600;
  padding: 5px 11px;
  border-radius: 999px;
  cursor: pointer;
}

.omni-modes button.active {
  background: var(--accent-fill);
  color: #f8f5ec;
}

.omnibar input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  color: var(--ink);
  font-size: 13.5px;
  padding: 4px 6px;
}

.omnibar input::placeholder {
  color: var(--muted);
}

.omni-submit {
  border: none;
  background: var(--accent-fill);
  color: #f8f5ec;
  font-size: 12px;
  font-weight: 600;
  padding: 6px 14px;
  border-radius: 999px;
  cursor: pointer;
  flex-shrink: 0;
}

.omni-submit:disabled {
  opacity: 0.45;
  cursor: default;
}

.omni-results {
  margin-bottom: 10px;
  max-height: 46vh;
  overflow-y: auto;
  padding: 12px 14px;
  border-radius: 16px;
  background: var(--surface);
  border: 1px solid var(--line-accent);
  color: var(--ink);
  box-shadow: 0 18px 44px var(--overlay-shadow);
}

.omni-results.modal-results {
  margin-bottom: 0;
  max-height: 58vh;
}

.omni-results-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  font-weight: 600;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--line);
  font-variant-numeric: tabular-nums;
}

.omni-results-head button {
  border: none;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
  font-size: 12px;
  padding: 2px 6px;
}

.omni-filters { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }
.omni-filters button { font-size: 12px; padding: 3px 9px; border-radius: 12px; }
.omni-filters [aria-pressed=true] { background: var(--accent-fill); color: white; }

.omni-status,
.omni-empty {
  font-size: 12px;
  color: var(--muted);
  margin: 8px 0 4px;
}

.omni-warn {
  margin: 0 0 8px;
  padding: 6px 12px;
  border-radius: 10px;
  background: var(--negative-surface);
  color: var(--negative);
  font-size: 12px;
}

.omni-hit-list {
  display: grid;
  gap: 6px;
  margin-top: 8px;
}

.omni-hit {
  text-align: left;
  padding: 9px 11px;
  border-radius: 10px;
  border: 1px solid var(--line);
  background: var(--surface-alt);
  color: var(--ink);
  cursor: pointer;
  transition: border-color 140ms ease, background 140ms ease;
}

.omni-hit.active,
.omni-hit:hover {
  border-color: var(--accent);
  background: var(--surface-selected);
}

.omni-hit-top {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  margin-bottom: 3px;
}

.omni-hit-tag {
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--surface-hover);
  color: var(--accent);
  font-weight: 600;
}

.omni-hit-loc {
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.omni-hit strong {
  display: block;
  font-size: 13px;
}

.omni-hit p {
  margin: 3px 0 0;
  font-size: 12px;
  color: var(--muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.omni-more {
  margin-top: 10px;
  width: 100%;
  border-radius: 8px;
  font-size: 12px;
  padding: 6px;
}
</style>
