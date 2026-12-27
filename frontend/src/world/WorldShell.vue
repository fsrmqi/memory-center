<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import {personalOnly,noteSession,type Workspace} from '../api'
import {readDraft,storeDraft,removeDraft} from '../drafts'
import {leaveGuards} from '../navigation'
import {confirmAction} from '../confirmation'
import {unifiedSearch} from '../unifiedSearch'
import { readRoute, rememberRoute } from '../navigation'
import type { IslandSpec, ProjectedLabel, WorldDrawerTarget } from './biomes/types'
import { buildContinentBuildings, buildOverworldIslands, projectIslandId } from './data/worldLayout'
import {
  decideLetter,
  pendingLetters,
  quickCaptureNote,
  refreshWorldEcosystem,
  resetWorldEcosystem,
  runningWorkspaceIds,
  vitalityByWorkspace,
  type SearchHit,
} from './data/worldStore'
import { ScrollWorldEngine } from './engine/ScrollWorldEngine'
import { astralMode, toggleAstralTheme } from './themeMode'
import WorldDrawer from './WorldDrawer.vue'

const props = defineProps<{
  workspaces: Workspace[]
  selected: string
  localAuth: boolean
}>()

const emit = defineEmits<{
  exit2d: [target?: WorldDrawerTarget]
  selectWorkspace: [id: string]
  refreshWorkspaces: []
}>()

const stageEl = ref<HTMLElement | null>(null)
const omniInput = ref<HTMLInputElement | null>(null)
const labels = ref<ProjectedLabel[]>([])
const activeIslandId = ref<string>(readRoute().params.get('island') || '')
const drawerTarget = ref<WorldDrawerTarget | null>(null)
const inboxOpen = ref(false)

// Omnibar state (寻脉搜索 / 随手记)
const draftKey = 'mc:world:note:' + (props.localAuth ? 'local' : noteSession.value)
const draft = readDraft(draftKey)
const note = ref<string>(draft?.text || '')
let captureKey = draft?.key || crypto.randomUUID()
const query = ref('')
const omniMode = ref<'search' | 'note'>(note.value ? 'note' : 'search')
const omniText = computed({
  get: () => omniMode.value === 'note' ? note.value : query.value,
  set: value => { if (omniMode.value === 'note') note.value = value; else query.value = value },
})
const draftWarning = ref(false)
watch(note, text => {
  captureKey = crypto.randomUUID()
  if (!text) removeDraft(draftKey)
  draftWarning.value = !!text && !storeDraft(draftKey, {text, key:captureKey})
}, {flush:'sync'})
function canLeaveNote() {
  return !draftWarning.value || confirmAction('浏览器无法保存速记草稿，离开会丢失内容。','放弃草稿',{title:'放弃速记草稿？',cancel:'继续编辑',destructive:true})
}
function warnUnload(event:BeforeUnloadEvent) {
  if (draftWarning.value) { event.preventDefault(); event.returnValue = '' }
}
const searchStatus = ref('')
const nextPage = ref('')
let searchVersion = 0
watch([query,omniMode,()=>props.selected], () => {
  searchVersion++
  searchHits.value = null
  nextPage.value = searchStatus.value = highlightedIslandId.value = ''
})
const omniBusy = ref(false)
const searchHits = ref<SearchHit[] | null>(null)
const highlightedIslandId = ref<string>('')

let engine: ScrollWorldEngine | null = null
let pollTimer: ReturnType<typeof setInterval> | undefined

const islands = computed<IslandSpec[]>(() =>
  buildOverworldIslands(props.workspaces, runningWorkspaceIds.value, vitalityByWorkspace.value).filter(i=>!personalOnly.value||i.kind!=='skills')
)

const activeIsland = computed<IslandSpec | null>(() => {
  if (!activeIslandId.value) return null
  return islands.value.find(i => i.id === activeIslandId.value) || null
})

function syncScene(keepCamera = false) {
  if (!engine) return
  if (activeIsland.value) {
    engine.mountContinent(
      {
        island: activeIsland.value,
        fallbackWorkspaceId: props.selected,
        astralMode: astralMode.value,
        onSelectBuilding: building => {
          inboxOpen.value = false
          searchHits.value = null
          drawerTarget.value = building.drawer
        },
      },
      keepCamera
    )
  } else {
    engine.mountOverworld(
      {
        islands: islands.value,
        astralMode: astralMode.value,
        highlightedIslandId: highlightedIslandId.value,
        onEnterIsland: island => enterIsland(island.id),
      },
      keepCamera
    )
  }
}

function toggleAstralMode() {
  toggleAstralTheme()
  engine?.setAstralMode(astralMode.value)
}
watch(astralMode, val => {
  engine?.setAstralMode(val)
})

function enterIsland(id: string) {
  drawerTarget.value = null
  inboxOpen.value = false
  searchHits.value = null
  activeIslandId.value = id
  const found = islands.value.find(i => i.id === id)
  if (found?.workspaceId) emit('selectWorkspace', found.workspaceId)
  else if (id === 'project:__empty__') {
    drawerTarget.value = { section: 'projects', title: '接入项目', subtitle: '选择一个源码目录即可生长新洲岛' }
  }
  rememberRoute({ island: id })
}

function returnToOverworld() {
  drawerTarget.value = null
  activeIslandId.value = ''
  rememberRoute({ island: '', page: '', size: '', q: '', status: '', item: '', task: '', type: '' })
}

function handleLabelClick(labelId: string) {
  if (!activeIsland.value) {
    enterIsland(labelId)
    return
  }
  const found = islands.value.find(i => i.id === activeIsland.value?.id)
  if (!found) return
  const b = buildContinentBuildings(found, props.selected).find(item => item.id === labelId)
  if (b) {
    inboxOpen.value = false
    searchHits.value = null
    drawerTarget.value = b.drawer
  }
}

async function submitOmnibar(append=false) {
  const text = omniText.value.trim()
  if (!text || omniBusy.value) return
  omniBusy.value = true
  const version = ++searchVersion
  try {
    if (omniMode.value === 'note') {
      const key = captureKey
      const ok = await quickCaptureNote(text,key)
      if (ok && key === captureKey) note.value = ''
      return
    }
    const workspace = props.workspaces.find(w=>w.workspace_id===props.selected && w.status==='active')
    const page = await unifiedSearch(text,workspace?.workspace_id||'',append?nextPage.value:'')
    if (version !== searchVersion) return
    const hits = [...(append ? searchHits.value||[] : []), ...page.groups.flatMap(g=>g.hits)]
    nextPage.value = page.cursor
    const unavailable = page.groups.filter(g=>g.error).map(g=>g.label)
    if (!append) searchStatus.value = 'Wiki 和项目仅展示最相关的结果。'
    if (unavailable.length) searchStatus.value += unavailable.join('、')+'暂时无法查询。'
    searchHits.value = hits
    const wsHit = hits.find(h => h.workspaceId)
    if (wsHit?.workspaceId) {
      highlightedIslandId.value = projectIslandId(wsHit.workspaceId)
      if (!activeIsland.value) syncScene(true)
    } else if (hits.some(h => h.source === 'wiki')) {
      highlightedIslandId.value = 'wiki'
      if (!activeIsland.value) syncScene(true)
    }
  } catch(error) {
    if (version === searchVersion) {
      searchStatus.value = error instanceof Error ? error.message : '查询失败，请重试'
      searchHits.value ||= []
    }
  } finally {
    omniBusy.value = false
  }
}

function openSearchHit(hit: SearchHit) {
  searchVersion++
  searchHits.value = null
  if (hit.source==='project' && hit.workspaceId) {
    const targetId = projectIslandId(hit.workspaceId)
    enterIsland(targetId)
    drawerTarget.value = {
      section: 'document',
      title: hit.title,
      subtitle: hit.location,
      workspace: hit.workspaceId,
    }
    return
  }
  if (hit.source === 'wiki') {
    enterIsland('wiki')
    drawerTarget.value = { section: 'wiki', title: 'Wiki 知识库', subtitle: hit.location, workspace: props.selected }
    return
  }
  enterIsland('personal')
  drawerTarget.value = { section: 'personal', personalView: hit.source==='review'?'reviews':hit.source==='todo'?'today':hit.source==='personal_knowledge'?'candidates':'records', title: hit.group, workspace: props.selected }
}

function handleKeydown(e: KeyboardEvent) {
  if (e.isComposing || e.defaultPrevented || document.querySelector('dialog[open]')) return
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    if (drawerTarget.value) return
    e.preventDefault()
    omniMode.value = 'search'
    void nextTick(() => omniInput.value?.focus())
    return
  }
  if (
    e.target instanceof HTMLInputElement ||
    e.target instanceof HTMLTextAreaElement ||
    e.target instanceof HTMLSelectElement
  ) {
    if (e.key === 'Escape') {
      searchVersion++
      ;(e.target as HTMLElement).blur()
      searchHits.value = null
    }
    return
  }
  if (e.code === 'Space' && !(e.target instanceof HTMLButtonElement)) {
    e.preventDefault()
    toggleAstralMode()
  } else if (e.key === 'Escape') {
    if (searchHits.value) { searchVersion++; searchHits.value = null }
    else if (inboxOpen.value) inboxOpen.value = false
    else if (drawerTarget.value) drawerTarget.value = null
    else if (activeIsland.value) returnToOverworld()
  } else if (e.key === 'r' || e.key === 'R') {
    engine?.resetCamera()
  }
}

function syncRouteFromHash() {
  const route = readRoute()
  if (route.section !== 'world') return
  const target = route.params.get('island')
  const islandParam = personalOnly.value && target==='skills' ? '' : target || ''
  if (islandParam !== activeIslandId.value) {
    drawerTarget.value = null
    activeIslandId.value = islandParam
  }
}

onMounted(() => {
  leaveGuards.add(canLeaveNote)
  window.addEventListener('beforeunload',warnUnload)
  if (stageEl.value) {
    engine = new ScrollWorldEngine(stageEl.value, {
      onLabels: next => {
        labels.value = next
      },
      onHover: () => {},
      onBackgroundClick: () => {
        drawerTarget.value = null
        inboxOpen.value = false
        searchHits.value = null
      },
    })
    syncScene()
  }
  void refreshWorldEcosystem(props.workspaces)
  pollTimer = setInterval(() => {
    if (!document.hidden) void refreshWorldEcosystem(props.workspaces)
  }, 20000)
  window.addEventListener('keydown', handleKeydown)
  window.addEventListener('hashchange', syncRouteFromHash)
})

onUnmounted(() => {
  searchVersion++
  leaveGuards.delete(canLeaveNote)
  window.removeEventListener('beforeunload',warnUnload)
  clearInterval(pollTimer)
  resetWorldEcosystem()
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('hashchange', syncRouteFromHash)
  engine?.dispose()
  engine = null
})

watch(activeIslandId, () => syncScene(false))
watch(islands, () => syncScene(true))
watch(
  () => props.workspaces.length,
  () => {
    void refreshWorldEcosystem(props.workspaces)
  }
)
</script>

<template>
  <div class="world-shell" :class="{ astral: astralMode }">
    <!-- 3D Stage -->
    <div ref="stageEl" class="world-stage" />

    <!-- Projected Labels -->
    <div class="world-labels" role="region" aria-label="洲岛与建筑导览">
      <button
        v-for="lbl in labels"
        v-show="lbl.visible"
        :key="lbl.id"
        type="button"
        class="world-label"
        :class="[astralMode ? 'dark' : 'light', { hovered: lbl.hovered, highlighted: highlightedIslandId === lbl.id }]"
        :style="{ left: `${lbl.x}px`, top: `${lbl.y}px`, '--lbl-accent': lbl.accent }"
        @click="handleLabelClick(lbl.id)"
      >
        <span class="world-label-dot" />
        <span class="world-label-text">{{ lbl.name }}</span>
        <span v-if="lbl.badgeCount" class="world-label-badge">{{ lbl.badgeCount }}</span>
      </button>
    </div>

    <!-- Top Minimal Song-Celadon HUD -->
    <header class="world-hud">
      <div class="world-hud-left">
        <button type="button" class="world-crumb" :class="{ active: !activeIsland }" @click="returnToOverworld">
          山水云海
        </button>
        <template v-if="activeIsland">
          <span class="world-sep">/</span>
          <span class="world-crumb active">{{ activeIsland.name }}</span>
        </template>
      </div>

      <div class="world-hud-right">
        <button v-if="activeIsland" type="button" class="world-hud-btn" title="返回云海 (Esc)" @click="returnToOverworld">
          返回云海
        </button>

        <button
          type="button"
          class="world-hud-btn meridian-toggle"
          :class="{ active: astralMode }"
          title="按空格键切换：青绿山水 / 星宿经脉透视"
          @click="toggleAstralMode"
        >
          <span>{{ astralMode ? '✦ 星宿经脉' : '⛰ 青绿山水' }}</span>
          <kbd>空格</kbd>
        </button>

        <div class="inbox-wrap">
          <button
            type="button"
            class="world-hud-btn"
            :class="{ 'has-letters': pendingLetters.length > 0, 'popover-open': inboxOpen }"
            @click="inboxOpen = !inboxOpen; searchHits = null"
          >
            信笺匣
            <span v-if="pendingLetters.length" class="cinnabar-badge">{{ pendingLetters.length }}</span>
          </button>

          <!-- Floating Rice-Paper Inbox Cards (待我拍板) -->
          <div v-if="inboxOpen" class="inbox-popover">
            <div class="inbox-head">
              <strong>待我拍板</strong>
              <small>{{ pendingLetters.length ? `${pendingLetters.length} 封新信笺` : '万事俱妥' }}</small>
            </div>
            <p v-if="!pendingLetters.length" class="inbox-empty">
              暂无待确认的经验或记忆。Agent 在项目中沉淀的新发现会自动飞入此处。
            </p>
            <div v-else class="inbox-list">
              <article v-for="letter in pendingLetters" :key="letter.id" class="letter-card">
                <div class="letter-meta">{{ letter.workspaceName }}</div>
                <p class="letter-body">{{ letter.content.slice(0, 160) }}</p>
                <div class="letter-actions">
                  <button type="button" class="btn-accept" @click="decideLetter(letter, 'confirmed', workspaces)">
                    收入记忆
                  </button>
                  <button type="button" class="btn-dismiss" @click="decideLetter(letter, 'rejected', workspaces)">
                    拂去
                  </button>
                </div>
              </article>
            </div>
          </div>
        </div>

        <button type="button" class="world-hud-btn switch-2d" @click="emit('exit2d')">2D 视图</button>
      </div>
    </header>

    <!-- Bottom-Center Unified Omnibar (寻脉搜索 / 随手记) -->
    <div v-show="!drawerTarget" class="omnibar-zone">
      <!-- Floating Search Results Scroll Card -->
      <div v-if="searchHits" class="omni-results">
        <div class="omni-results-head">
          <span>寻脉结果 · {{ searchHits.length }} 条</span>
          <button type="button" @click="searchVersion++; searchHits = null; highlightedIslandId = ''">收起</button>
        </div>
        <p role="status">{{searchStatus}}</p>
        <button v-if="nextPage" :disabled="omniBusy" @click="submitOmnibar(true)">加载更多</button>
        <p v-if="!searchHits.length" class="omni-empty">本次查询未返回结果。</p>
        <div v-else class="omni-hit-list">
          <button v-for="hit in searchHits" :key="hit.id" type="button" class="omni-hit" @click="openSearchHit(hit)">
            <div class="omni-hit-top">
              <span class="omni-hit-tag">{{ hit.group }}</span>
              <span class="omni-hit-loc">{{ hit.location }}</span>
            </div>
            <strong>{{ hit.title }}</strong>
            <p v-if="hit.excerpt">{{ hit.excerpt }}</p>
          </button>
        </div>
      </div>

      <p v-if="draftWarning" role="alert">浏览器无法暂存速记，请在离开前保存。</p>
      <form class="omnibar" @submit.prevent="submitOmnibar()">
        <div class="omni-modes" role="tablist">
          <button
            type="button"
            :class="{ active: omniMode === 'search' }"
            @click="omniMode = 'search'; omniInput?.focus()"
          >
            寻脉
          </button>
          <button
            type="button"
            :class="{ active: omniMode === 'note' }"
            @click="omniMode = 'note'; searchHits = null; omniInput?.focus()"
          >
            随手记
          </button>
        </div>
        <input
          ref="omniInput"
          v-model="omniText" :maxlength="omniMode==='search'?200:500"
          :placeholder="omniMode === 'search' ? '搜问题、记忆或代码符号（⌘K）…' : '记下一个想法或发现，回车即存…'"
          :disabled="omniBusy"
        />
        <button type="submit" class="omni-submit" :disabled="omniBusy || !omniText.trim()">
          {{ omniBusy ? '…' : omniMode === 'search' ? '寻脉' : '记下' }}
        </button>
      </form>
    </div>

    <!-- Focused Scroll Drawer -->
    <WorldDrawer
      :target="drawerTarget"
      :workspaces="workspaces"
      :selected-workspace="selected"
      :local-auth="localAuth"
      @close="drawerTarget = null"
      @open2d="emit('exit2d', $event)"
      @select-workspace="emit('selectWorkspace', $event)"
      @refresh-workspaces="emit('refreshWorkspaces')"
    />
  </div>
</template>

<style scoped>
.world-shell {
  position: fixed;
  inset: 0;
  overflow: hidden;
  user-select: none;
  background: #dfd6c1;
  color: #1f2d2a;
  color-scheme: light;
  transition: background 420ms ease, color 280ms ease;
}

.world-shell.astral {
  background: #060b14;
  color: #f1f5f9;
  color-scheme: dark;
}

.world-stage {
  position: absolute;
  inset: 0;
}

.world-labels {
  position: absolute;
  inset: 0;
  pointer-events: none;
  overflow: hidden;
}

.world-label {
  position: absolute;
  transform: translate(-50%, -100%);
  pointer-events: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  border: 1px solid color-mix(in srgb, var(--lbl-accent, #2f6b58) 65%, transparent);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
  transition: transform 150ms ease, box-shadow 150ms ease, background 220ms ease;
}

.world-label.light {
  background: rgba(251, 246, 234, 0.88);
  color: #1f2d2a;
  box-shadow: 0 4px 14px rgba(42, 54, 48, 0.14);
}

.world-label.dark {
  background: rgba(8, 17, 29, 0.82);
  color: #f1f5f9;
  border-color: var(--lbl-accent, #fbbf24);
  box-shadow: 0 0 16px rgba(251, 191, 36, 0.18);
}

.world-label.highlighted {
  border-color: #f59e0b;
  box-shadow: 0 0 0 3px rgba(245, 158, 11, 0.32);
}

.world-label.hovered,
.world-label:hover {
  transform: translate(-50%, -108%) scale(1.05);
}

.world-label-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--lbl-accent, #2f6b58);
}

.world-label-badge,
.cinnabar-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 17px;
  height: 17px;
  padding: 0 5px;
  border-radius: 999px;
  background: #b91c1c;
  color: #fff8f0;
  font-size: 11px;
  font-weight: 700;
}

.world-hud {
  position: absolute;
  top: 14px;
  left: 18px;
  right: 18px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 12px;
  border-radius: 14px;
  background: rgba(248, 242, 228, 0.78);
  border: 1px solid rgba(92, 110, 98, 0.24);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  color: #1f2d2a;
  z-index: 25;
  transition: background 280ms ease, color 280ms ease, border-color 280ms ease;
}

.world-shell.astral .world-hud {
  background: rgba(10, 18, 32, 0.78);
  border-color: rgba(251, 191, 36, 0.25);
  color: #f8fafc;
}

.world-hud-left,
.world-hud-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.world-crumb {
  border: none;
  background: transparent;
  color: inherit;
  opacity: 0.72;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  padding: 4px 8px;
  border-radius: 8px;
}

.world-crumb.active {
  opacity: 1;
}

.world-crumb:hover {
  background: rgba(128, 128, 128, 0.12);
}

.world-sep {
  opacity: 0.35;
}

.world-hud-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid rgba(82, 102, 92, 0.3);
  background: rgba(255, 252, 244, 0.72);
  color: #1f2d2a;
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 160ms ease;
}

.world-hud-btn.popover-open {
  background: #275950;
  border-color: #275950;
  color: #f8f5ec;
}

.world-shell.astral .world-hud-btn {
  background: rgba(255, 255, 255, 0.08);
  border-color: rgba(255, 255, 255, 0.2);
  color: #f1f5f9;
}

.world-shell.astral .world-hud-btn.popover-open {
  background: #d97706;
  border-color: #d97706;
  color: #0b1220;
}

.world-hud-btn:hover {
  border-color: #2f6b58;
}

.meridian-toggle.active {
  background: rgba(251, 191, 36, 0.18);
  border-color: #fbbf24;
  color: #fde68a;
}

.meridian-toggle kbd {
  font-size: 10px;
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(128, 128, 128, 0.18);
  font-family: inherit;
}

.switch-2d {
  background: #275950;
  border-color: #275950;
  color: #f8f5ec;
}

.world-shell.astral .switch-2d {
  background: #0d9488;
  border-color: #0d9488;
}

/* Inbox Popover */
.inbox-wrap {
  position: relative;
}

.inbox-popover {
  position: absolute;
  top: calc(100% + 10px);
  right: 0;
  width: min(360px, 88vw);
  max-height: 68vh;
  overflow-y: auto;
  padding: 14px;
  border-radius: 16px;
  background: #fbf6eb;
  border: 1px solid rgba(92, 110, 98, 0.34);
  color: #1f2d2a;
  box-shadow: 0 18px 44px rgba(0, 0, 0, 0.26);
  z-index: 30;
}

.world-shell.astral .inbox-popover {
  background: #0d1726;
  border-color: rgba(251, 191, 36, 0.32);
  color: #f1f5f9;
}

.inbox-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding-bottom: 10px;
  border-bottom: 1px solid rgba(128, 128, 128, 0.2);
}

.inbox-head small,
.inbox-empty {
  font-size: 12px;
  opacity: 0.72;
}

.inbox-empty {
  margin: 14px 0 4px;
  line-height: 1.6;
}

.inbox-list {
  display: grid;
  gap: 10px;
  margin-top: 10px;
}

.letter-card {
  padding: 11px 12px;
  border-radius: 12px;
  background: rgba(128, 128, 128, 0.08);
  border: 1px solid rgba(128, 128, 128, 0.16);
}

.letter-meta {
  font-size: 11px;
  font-weight: 600;
  color: #0f766e;
}

.world-shell.astral .letter-meta {
  color: #5eead4;
}

.letter-body {
  margin: 6px 0 10px;
  font-size: 12.5px;
  line-height: 1.55;
  white-space: pre-wrap;
}

.letter-actions {
  display: flex;
  gap: 8px;
}

.btn-accept,
.btn-dismiss {
  padding: 4px 11px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  border: 1px solid transparent;
}

.btn-accept {
  background: #275950;
  color: #fff;
}

.btn-dismiss {
  background: transparent;
  border-color: rgba(128, 128, 128, 0.32);
  color: inherit;
}

/* Bottom Omnibar */
.omnibar-zone {
  position: absolute;
  left: 50%;
  bottom: 20px;
  transform: translateX(-50%);
  width: min(560px, calc(100vw - 32px));
  z-index: 16;
}

.omnibar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 999px;
  background: rgba(251, 246, 235, 0.94);
  border: 1px solid rgba(82, 102, 92, 0.34);
  color: #1f2d2a;
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  box-shadow: 0 12px 34px rgba(25, 38, 34, 0.18);
}

.world-shell.astral .omnibar {
  background: rgba(10, 18, 32, 0.9);
  border-color: rgba(251, 191, 36, 0.35);
  color: #f1f5f9;
  box-shadow: 0 12px 36px rgba(0, 0, 0, 0.5);
}

.omni-modes {
  display: inline-flex;
  background: rgba(39, 89, 80, 0.1);
  border-radius: 999px;
  padding: 2px;
  flex-shrink: 0;
}

.world-shell.astral .omni-modes {
  background: rgba(255, 255, 255, 0.08);
}

.omni-modes button {
  border: none;
  background: transparent;
  color: #2c3e39;
  font-size: 12px;
  font-weight: 600;
  padding: 5px 10px;
  border-radius: 999px;
  cursor: pointer;
}

.world-shell.astral .omni-modes button {
  color: #cbd5e1;
}

.omni-modes button.active {
  background: #275950;
  color: #ffffff;
}

.world-shell.astral .omni-modes button.active {
  background: #d97706;
  color: #0b1220;
}

.omnibar input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  color: #1f2d2a;
  font-size: 13px;
  padding: 4px 6px;
}

.omnibar input::placeholder {
  color: rgba(31, 45, 42, 0.58);
}

.world-shell.astral .omnibar input {
  color: #f8fafc;
}

.world-shell.astral .omnibar input::placeholder {
  color: rgba(226, 232, 240, 0.55);
}

.omni-submit {
  border: none;
  background: #275950;
  color: #fff;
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
  max-height: 44vh;
  overflow-y: auto;
  padding: 12px;
  border-radius: 16px;
  background: rgba(251, 246, 235, 0.96);
  border: 1px solid rgba(92, 110, 98, 0.28);
  color: #1f2d2a;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.22);
}

.world-shell.astral .omni-results {
  background: rgba(13, 23, 38, 0.95);
  border-color: rgba(251, 191, 36, 0.28);
  color: #f1f5f9;
}

.omni-results-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  font-weight: 600;
  padding-bottom: 8px;
  border-bottom: 1px solid rgba(128, 128, 128, 0.2);
}

.omni-results-head button {
  border: none;
  background: transparent;
  color: inherit;
  opacity: 0.7;
  cursor: pointer;
  font-size: 12px;
}

.omni-empty {
  font-size: 12px;
  opacity: 0.75;
  margin: 10px 0 4px;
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
  border: 1px solid rgba(128, 128, 128, 0.16);
  background: rgba(128, 128, 128, 0.06);
  color: inherit;
  cursor: pointer;
}

.omni-hit:hover {
  border-color: #275950;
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
  background: rgba(39, 89, 80, 0.15);
  color: #0f766e;
  font-weight: 600;
}

.world-shell.astral .omni-hit-tag {
  background: rgba(251, 191, 36, 0.18);
  color: #fde68a;
}

.omni-hit-loc {
  opacity: 0.65;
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
  opacity: 0.78;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.world-fallback {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  background: rgba(15, 23, 42, 0.92);
  color: #f8fafc;
  z-index: 30;
}
</style>
