<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { personalOnly, type Workspace } from '../api'
import { readRoute, rememberRoute } from '../navigation'
import { searchDestination, type SearchHit } from '../unifiedSearch'
import GlobalOmnibar from '../components/GlobalOmnibar.vue'
import InboxPopover from './InboxPopover.vue'
import SceneVisits from '../components/SceneVisits.vue'
import WorldDrawer from './WorldDrawer.vue'
import type { IslandSpec, ProjectedLabel, WorldDrawerTarget } from './biomes/types'
import { buildContinentBuildings, buildOverworldIslands, projectIslandId } from './data/worldLayout'
import {
  activeTraceTargets,
  recentVisitorByTarget,
  refreshWorldEcosystem,
  resetWorldEcosystem,
  runningWorkspaceIds,
  vitalityByWorkspace,
} from './data/worldStore'
import { formatRelativeTime, friendlyClientName } from './data/sceneVisits'
import { ScrollWorldEngine, type HoverCardInfo } from './engine/ScrollWorldEngine'
import { astralMode, cycleThemePreference, realmScroll, themePreference, toggleAstralTheme, toggleRealmScroll } from './themeMode'

const REALM_NAMES: Record<IslandSpec['kind'], string> = {
  personal: '桃源书院',
  wiki: '千里江山',
  project: '清明上河',
  skills: '天工开物',
  system: '紫微钦天',
}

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
const omniRef = ref<InstanceType<typeof GlobalOmnibar> | null>(null)
const visitsWrapEl = ref<HTMLElement | null>(null)
const dirWrapEl = ref<HTMLElement | null>(null)
const labels = ref<ProjectedLabel[]>([])
const hoverInfo = ref<HoverCardInfo | null>(null)
const rawInitialIsland = readRoute().params.get('island') || ''
const activeIslandId = ref<string>(rawInitialIsland === 'project:__empty__' ? '' : rawInitialIsland)
const drawerTarget = ref<WorldDrawerTarget | null>(
  rawInitialIsland === 'project:__empty__'
    ? { section: 'projects', title: '接入项目', subtitle: '选择一个源码目录即可生长新洲岛' }
    : null
)
const inboxOpen = ref(false)
const directoryOpen = ref(false)
const sceneVisitsOpen = ref(false)
const highlightedIslandId = ref('')

let engine: ScrollWorldEngine | null = null
function hoverSceneLabel(id: string | null) {
  engine?.setExternalHover(id)
}
let pollTimer: ReturnType<typeof setInterval> | undefined

const islands = computed<IslandSpec[]>(() =>
  buildOverworldIslands(props.workspaces, runningWorkspaceIds.value, vitalityByWorkspace.value)
    .filter(i => !personalOnly.value || i.kind !== 'skills')
)

const traceCounts = computed<Record<string, number>>(() => {
  const counts: Record<string, number> = {}
  for (const id of activeTraceTargets.value) {
    counts[id] = (counts[id] || 0) + 1
  }
  return counts
})

const recentVisitors = computed<Record<string, string>>(() => {
  const out: Record<string, string> = {}
  const now = Date.now()
  for (const [id, info] of Object.entries(recentVisitorByTarget.value)) {
    const client = friendlyClientName(info.client)
    const rel = info.startedAt ? formatRelativeTime(info.startedAt, now) : ''
    out[id] = rel ? `${client} · ${rel}` : client
  }
  return out
})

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
          directoryOpen.value = false
          sceneVisitsOpen.value = false
          hoverInfo.value = null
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
        realm: realmScroll.value,
        highlightedIslandId: highlightedIslandId.value,
        traceCounts: traceCounts.value,
        recentVisitors: recentVisitors.value,
        onEnterIsland: island => enterIsland(island.id),
      },
      keepCamera
    )
  }
}

const themeButtonLabel = computed(() =>
  themePreference.value === 'system'
    ? (astralMode.value ? '◐ 随系统 · 星宿' : '◐ 随系统 · 青绿')
    : (astralMode.value ? '✦ 星宿经脉' : '⛰ 青绿山水')
)
const themeButtonTitle = computed(() => {
  if (themePreference.value === 'system') return '当前跟随系统外观，点击固定为浅色；空格可快速翻转'
  if (themePreference.value === 'light') return '当前固定浅色，点击固定为深色；空格可快速翻转'
  return '当前固定深色，点击恢复跟随系统；空格可快速翻转'
})
function cycleThemeMode() {
  cycleThemePreference()
  engine?.setAstralMode(astralMode.value)
}
function toggleAstralMode() {
  toggleAstralTheme()
  engine?.setAstralMode(astralMode.value)
}
watch(astralMode, val => engine?.setAstralMode(val))
watch(realmScroll, val => engine?.setRealmScroll(val))

function enterIsland(id: string) {
  inboxOpen.value = false
  directoryOpen.value = false
  sceneVisitsOpen.value = false
  hoverInfo.value = null
  if (id === 'project:__empty__') {
    activeIslandId.value = ''
    rememberRoute({ island: '' })
    engine?.focusNode(id, 1.15)
    drawerTarget.value = { section: 'projects', title: '接入项目', subtitle: '选择一个源码目录即可生长新洲岛' }
    return
  }
  drawerTarget.value = null
  activeIslandId.value = id
  const found = islands.value.find(i => i.id === id)
  if (found?.workspaceId) emit('selectWorkspace', found.workspaceId)
  rememberRoute({ island: id })
}

function returnToOverworld() {
  drawerTarget.value = null
  directoryOpen.value = false
  sceneVisitsOpen.value = false
  hoverInfo.value = null
  activeIslandId.value = ''
  rememberRoute({ island: '', page: '', size: '', q: '', status: '', item: '', task: '', type: '' })
}

function locateIsland(id: string) {
  directoryOpen.value = false
  if (activeIsland.value) {
    enterIsland(id)
    return
  }
  highlightedIslandId.value = id
  syncScene(true)
  engine?.focusNode(id, 1.2)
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
    directoryOpen.value = false
    sceneVisitsOpen.value = false
    hoverInfo.value = null
    drawerTarget.value = b.drawer
  }
}

function handleHighlightTarget(info: { workspaceId?: string; source?: string }) {
  if (info.workspaceId) {
    const id = projectIslandId(info.workspaceId)
    highlightedIslandId.value = id
    if (!activeIsland.value) {
      syncScene(true)
      engine?.focusNode(id, 1.15)
    }
  } else if (info.source === 'wiki') {
    highlightedIslandId.value = 'wiki'
    if (!activeIsland.value) {
      syncScene(true)
      engine?.focusNode('wiki', 1.15)
    }
  } else {
    highlightedIslandId.value = ''
    if (!activeIsland.value) syncScene(true)
  }
}

function openSearchHit(hit: SearchHit) {
  const target = searchDestination(hit, props.selected)
  const nextIsland = target.section === 'document' ? projectIslandId(target.workspace) : target.section
  if (islands.value.some(i => i.id === nextIsland)) enterIsland(nextIsland)
  drawerTarget.value = target
}

function handleKeydown(e: KeyboardEvent) {
  if (e.isComposing || e.defaultPrevented || document.querySelector('dialog[open]')) return
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    if (drawerTarget.value) return
    e.preventDefault()
    inboxOpen.value = directoryOpen.value = sceneVisitsOpen.value = false
    omniRef.value?.focus(e.shiftKey ? 'note' : 'search')
    return
  }
  if (
    e.target instanceof HTMLInputElement ||
    e.target instanceof HTMLTextAreaElement ||
    e.target instanceof HTMLSelectElement
  ) {
    return
  }
  if (e.code === 'Space' && !(e.target instanceof HTMLButtonElement)) {
    e.preventDefault()
    toggleAstralMode()
  } else if (e.key === 'Escape') {
    if (inboxOpen.value) inboxOpen.value = false
    else if (sceneVisitsOpen.value) sceneVisitsOpen.value = false
    else if (directoryOpen.value) directoryOpen.value = false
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
  if (target === 'project:__empty__') {
    enterIsland('project:__empty__')
    return
  }
  const islandParam = personalOnly.value && target === 'skills' ? '' : target || ''
  if (islandParam !== activeIslandId.value) {
    drawerTarget.value = null
    activeIslandId.value = islandParam
  }
}

function handleOutsidePointer(e: PointerEvent) {
  const node = e.target as Node | null
  if (sceneVisitsOpen.value && visitsWrapEl.value && node && !visitsWrapEl.value.contains(node)) {
    sceneVisitsOpen.value = false
  }
  if (directoryOpen.value && dirWrapEl.value && node && !dirWrapEl.value.contains(node)) {
    directoryOpen.value = false
  }
}

onMounted(() => {
  if (rawInitialIsland === 'project:__empty__') rememberRoute({ island: '' })
  if (stageEl.value) {
    engine = new ScrollWorldEngine(stageEl.value, {
      onLabels: next => { labels.value = next },
      onHover: info => { hoverInfo.value = info },
      onBackgroundClick: () => {
        drawerTarget.value = null
        inboxOpen.value = false
        directoryOpen.value = false
        sceneVisitsOpen.value = false
      },
    })
    syncScene()
  }
  void refreshWorldEcosystem(props.workspaces)
  pollTimer = setInterval(() => {
    if (!document.hidden) void refreshWorldEcosystem(props.workspaces)
  }, 20000)
  document.addEventListener('pointerdown', handleOutsidePointer)
  window.addEventListener('keydown', handleKeydown)
  window.addEventListener('hashchange', syncRouteFromHash)
})

onUnmounted(() => {
  clearInterval(pollTimer)
  resetWorldEcosystem()
  document.removeEventListener('pointerdown', handleOutsidePointer)
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('hashchange', syncRouteFromHash)
  engine?.dispose()
  engine = null
})

watch(activeIslandId, () => syncScene(false))
watch([islands, traceCounts, recentVisitors], () => syncScene(true))
watch(() => props.workspaces.length, () => { void refreshWorldEcosystem(props.workspaces) })
</script>

<template>
  <div class="world-shell" :class="{ astral: astralMode }">
    <div ref="stageEl" class="world-stage" />

    <!-- Projected Island / Building Labels -->
    <div class="world-labels" role="region" aria-label="洲岛与建筑导览">
      <button
        v-for="lbl in labels"
        v-show="lbl.visible"
        :key="lbl.id"
        type="button"
        class="world-label"
        :class="[astralMode ? 'dark' : 'light', { hovered: lbl.hovered, highlighted: highlightedIslandId === lbl.id }]"
        :style="{ left: `${lbl.x}px`, top: `${lbl.y}px`, '--lbl-accent': lbl.accent }"
        @mouseenter="hoverSceneLabel(lbl.id)"
        @mouseleave="hoverSceneLabel(null)"
        @focus="hoverSceneLabel(lbl.id)"
        @blur="hoverSceneLabel(null)"
        @click="handleLabelClick(lbl.id)"
      >
        <span class="world-label-dot" />
        <span class="world-label-text">{{ lbl.name }}</span>
        <span v-if="lbl.badgeCount" class="world-label-badge">{{ lbl.badgeCount }}</span>
      </button>
    </div>

    <!-- Floating Hover Micro-Card -->
    <div
      v-if="hoverInfo && !drawerTarget && !inboxOpen"
      class="hover-card"
      :style="{ left: `${hoverInfo.x}px`, top: `${hoverInfo.y}px` }"
      aria-hidden="true"
    >
      <div class="hover-card-title">
        <span v-if="hoverInfo.realmTag" class="realm-seal">{{ hoverInfo.realmTag }}</span>
        <span v-else class="hover-dot" :style="{ background: hoverInfo.accent }" />
        <strong>{{ hoverInfo.name }}</strong>
        <span v-if="hoverInfo.status === 'running'" class="hover-running">同步中</span>
      </div>
      <p>{{ hoverInfo.subtitle }}</p>
      <div v-if="hoverInfo.badgeCount || hoverInfo.traceCount || hoverInfo.recentVisitor" class="hover-meta">
        <small v-if="hoverInfo.badgeCount">{{ hoverInfo.badgeCount }} 项待你确认</small>
        <small v-if="hoverInfo.recentVisitor" class="visitor-meta">最近来访：{{ hoverInfo.recentVisitor }}</small>
        <small v-if="hoverInfo.traceCount" class="trace-meta">近期调用 {{ hoverInfo.traceCount }} 次</small>
      </div>
    </div>

    <!-- Top Minimal HUD -->
    <header class="world-hud">
      <div class="world-hud-left">
        <button type="button" class="world-crumb" :class="{ active: !activeIsland }" @click="returnToOverworld">
          {{ realmScroll === 'honghuang' ? '洪荒三仙岛' : '青绿云海' }}
        </button>
        <template v-if="activeIsland">
          <span class="world-sep">/</span>
          <span class="world-crumb realm-tag">{{ REALM_NAMES[activeIsland.kind] }}</span>
          <span class="world-sep">·</span>
          <span class="world-crumb active">{{ activeIsland.name }}</span>
        </template>
      </div>

      <div class="world-hud-right">
        <div v-if="activeIsland" ref="visitsWrapEl" class="dir-wrap">
          <button
            type="button"
            class="world-hud-btn"
            :aria-expanded="sceneVisitsOpen"
            title="查看最近访问过此场景的 Agent 与任务进度"
            @click="sceneVisitsOpen = !sceneVisitsOpen; inboxOpen = false; directoryOpen = false"
          >
            来访与进度
          </button>
          <div v-if="sceneVisitsOpen" class="scene-popover-anchor">
            <SceneVisits
              :target="{ islandKind: activeIsland.kind, workspace: activeIsland.workspaceId || undefined }"
              :label="activeIsland.name"
              variant="popover"
              show-jobs-tab
              @open-traces="sceneVisitsOpen = false; drawerTarget = { section: 'traces', title: `${activeIsland.name} · 调用监控`, subtitle: 'MCP 实时调用链路', workspace: activeIsland.workspaceId || props.selected }"
              @open-jobs="sceneVisitsOpen = false; drawerTarget = { section: 'jobs', title: '后台任务', subtitle: '索引与整理进度', workspace: activeIsland.workspaceId || props.selected }"
            />
          </div>
        </div>
        <button v-if="activeIsland" type="button" class="world-hud-btn" title="返回云海 (Esc)" @click="returnToOverworld">
          返回云海
        </button>
        <button
          v-else
          type="button"
          class="world-hud-btn"
          title="切换外景长卷：洪荒三仙岛 / 青绿云海"
          @click="toggleRealmScroll"
        >
          {{ realmScroll === 'honghuang' ? '❖ 洪荒三仙岛' : '◈ 青绿云海' }}
        </button>

        <div v-if="islands.length > 5" ref="dirWrapEl" class="dir-wrap">
          <button type="button" class="world-hud-btn" :aria-expanded="directoryOpen" @click="directoryOpen = !directoryOpen; inboxOpen = false">
            洲岛名录
          </button>
          <div v-if="directoryOpen" class="dir-popover" role="menu">
            <button
              v-for="item in islands"
              :key="item.id"
              type="button"
              role="menuitem"
              class="dir-item"
              @click="locateIsland(item.id)"
            >
              <span>{{ item.name }}</span>
              <small>{{ item.badgeCount ? `${item.badgeCount} 待审` : item.status === 'running' ? '准备中' : '' }}</small>
            </button>
          </div>
        </div>

        <button
          type="button"
          class="world-hud-btn meridian-toggle"
          :class="{ active: astralMode }"
          :title="themeButtonTitle"
          @click="cycleThemeMode"
        >
          <span>{{ themeButtonLabel }}</span>
          <kbd>空格</kbd>
        </button>

        <InboxPopover
          v-model:open="inboxOpen"
          :workspaces="workspaces"
          variant="world"
          @update:open="val => { if (val) directoryOpen = false }"
        />

        <button type="button" class="world-hud-btn switch-2d" @click="emit('exit2d')">2D 视图</button>
      </div>
    </header>

    <!-- Bottom Shared Omnibar (hidden when right drawer is open) -->
    <GlobalOmnibar
      :open="!drawerTarget"
      ref="omniRef"
      :workspaces="workspaces"
      :selected="selected"
      :local-auth="localAuth"
      mode="dock"
      @select-hit="openSearchHit"
      @highlight-target="handleHighlightTarget"
    />

    <!-- Right-side Scroll Drawer -->
    <WorldDrawer
      :target="drawerTarget"
      :workspaces="workspaces"
      :selected-workspace="selected"
      :local-auth="localAuth"
      :island-kind="activeIsland?.kind"
      @close="drawerTarget = null"
      @open2d="emit('exit2d', $event)"
      @open-section="drawerTarget = $event"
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
  background: var(--surface-alt);
  color: var(--ink);
  transition: background 420ms ease, color 280ms ease;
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
  background: rgba(251, 246, 234, 0.9);
  color: #1f2d2a;
  box-shadow: 0 4px 14px rgba(42, 54, 48, 0.14);
}

.world-label.dark {
  background: rgba(8, 17, 29, 0.84);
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

.world-label-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 17px;
  height: 17px;
  padding: 0 5px;
  border-radius: 999px;
  background: #9e2a25;
  color: #fff8f0;
  font-size: 11px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.hover-card {
  position: absolute;
  transform: translate(-50%, 6px);
  pointer-events: none;
  max-width: 268px;
  padding: 8px 12px;
  border-radius: 12px;
  background: color-mix(in srgb, var(--surface) 95%, transparent);
  border: 1px solid var(--line-accent);
  color: var(--ink);
  box-shadow: 0 10px 26px var(--overlay-shadow);
  z-index: 18;
}

.hover-card-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
}

.hover-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.hover-running {
  margin-left: auto;
  font-size: 10.5px;
  color: var(--caution);
  font-weight: 600;
}

.hover-card p {
  margin: 4px 0 0;
  font-size: 11.5px;
  color: var(--muted);
  line-height: 1.45;
}

.hover-card small {
  display: inline-block;
  font-size: 11px;
  color: var(--negative);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.hover-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 4px;
}

.hover-card .trace-meta,
.hover-card .visitor-meta {
  color: var(--accent);
}

.realm-seal {
  display: inline-flex;
  align-items: center;
  padding: 1px 5px;
  border-radius: 3px;
  background: #9e2a25;
  color: #fff8f0;
  font-size: 10px;
  font-weight: 600;
  font-family: "Songti SC", "STSong", "Noto Serif SC", serif;
  letter-spacing: 0.04em;
  flex-shrink: 0;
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
  background: color-mix(in srgb, var(--surface) 84%, transparent);
  border: 1px solid var(--line-accent);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  color: var(--ink);
  z-index: 25;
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
  color: var(--ink);
  opacity: 0.72;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  padding: 4px 8px;
  border-radius: 8px;
}

.world-crumb.active { opacity: 1; }
.world-crumb.realm-tag { color: var(--accent); opacity: 0.92; cursor: default; font-family: "Songti SC", "STSong", "Noto Serif SC", serif; }
.world-crumb.realm-tag:hover { background: transparent; }
.world-crumb:hover { background: var(--surface-hover); }
.world-sep { opacity: 0.35; }

.world-hud-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--line-control);
  background: var(--surface-raised);
  color: var(--ink-secondary);
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 160ms ease;
}

.world-hud-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
}

.meridian-toggle.active {
  background: rgba(251, 191, 36, 0.16);
  border-color: var(--accent);
  color: var(--accent);
}

.meridian-toggle kbd {
  font-size: 10px;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--surface-hover);
  font-family: inherit;
}

.switch-2d {
  background: var(--accent-fill);
  border-color: var(--accent-fill);
  color: #f8f5ec;
}

.switch-2d:hover {
  background: var(--accent-fill-hover);
  color: #f8f5ec;
}

.dir-wrap {
  position: relative;
}

.scene-popover-anchor {
  position: absolute;
  top: calc(100% + 10px);
  right: 0;
  z-index: 42;
}

.dir-popover {
  position: absolute;
  top: calc(100% + 10px);
  right: 0;
  min-width: 220px;
  max-height: 60vh;
  overflow-y: auto;
  padding: 8px;
  display: grid;
  gap: 4px;
  border-radius: 14px;
  background: var(--surface);
  border: 1px solid var(--line-accent);
  box-shadow: 0 18px 44px var(--overlay-shadow);
  z-index: 40;
}

.dir-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 10px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--ink);
  font-size: 12.5px;
  cursor: pointer;
  text-align: left;
}

.dir-item:hover {
  background: var(--surface-hover);
}

.dir-item small {
  color: var(--negative);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
</style>
