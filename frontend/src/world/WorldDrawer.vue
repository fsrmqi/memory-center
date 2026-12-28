<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Workspace } from '../api'
import type { WorldDrawerTarget } from './biomes/types'
import Governance from '../components/Governance.vue'
import Skills from '../components/Skills.vue'
import Projects from '../components/Projects.vue'
import Personal from '../components/Personal.vue'
import Jobs from '../components/Jobs.vue'
import CallTraces from '../components/CallTraces.vue'
import Knowledge from '../components/Knowledge.vue'
import WikiSources from '../components/WikiSources.vue'
import Settings from '../components/Settings.vue'
import SceneVisits from '../components/SceneVisits.vue'

const props = defineProps<{
  target: WorldDrawerTarget | null
  workspaces: Workspace[]
  selectedWorkspace: string
  localAuth: boolean
  islandKind?: 'personal' | 'wiki' | 'project' | 'skills' | 'system'
}>()

const emit = defineEmits<{
  close: []
  open2d: [target: WorldDrawerTarget]
  openSection: [target: WorldDrawerTarget]
  selectWorkspace: [id: string]
  refreshWorkspaces: []
}>()

const personalView = ref<'today' | 'records' | 'reviews' | 'candidates'>('today')

watch(
  () => props.target,
  next => {
    if (next?.personalView) personalView.value = next.personalView
  },
  { immediate: true }
)

const activeWorkspace = computed(() => props.target?.workspace || props.selectedWorkspace || props.workspaces[0]?.workspace_id || '')
</script>

<template>
  <Transition name="world-drawer">
    <aside v-if="target" class="world-drawer" role="dialog" :aria-label="target.title">
      <header class="world-drawer-header">
        <div class="world-drawer-titles">
          <h3>{{ target.title }}</h3>
          <p v-if="target.subtitle">{{ target.subtitle }}</p>
        </div>
        <div class="world-drawer-actions">
          <button type="button" class="world-btn-ghost" @click="emit('open2d', target)">在 2D 全页打开</button>
          <button type="button" class="world-btn-close" aria-label="关闭抽屉" @click="emit('close')">✕</button>
        </div>
      </header>
      <div class="world-drawer-body">
        <SceneVisits
          v-if="target.section !== 'traces'"
          :target="{ section: target.section, personalView: target.personalView, workspace: activeWorkspace, islandKind: props.islandKind }"
          :label="target.title"
          variant="strip"
          @open-traces="emit('openSection', { section: 'traces', title: '调用监控', subtitle: 'MCP 实时调用链路', workspace: activeWorkspace })"
        />
        <Projects
          v-if="target.section === 'projects'"
          :workspaces="workspaces"
          :selected="activeWorkspace"
          @select="emit('selectWorkspace', $event)"
          @refresh="emit('refreshWorkspaces')"
        />
        <Personal
          v-else-if="target.section === 'personal'"
          :workspaces="workspaces"
          :view="personalView"
          @select-view="personalView = $event"
        />
        <Jobs
          v-else-if="target.section === 'jobs'"
          @storage="emit('open2d', { section: 'projects', title: '项目', workspace: activeWorkspace })"
        />
        <CallTraces
          v-else-if="target.section === 'traces'"
          :workspaces="workspaces"
        />
        <Governance v-else-if="target.section === 'governance'" />
        <Skills v-else-if="target.section === 'skills'" />
        <WikiSources
          v-else-if="target.section === 'wiki-sources'"
          :workspaces="workspaces"
        />
        <Knowledge
          v-else-if="target.section === 'document' || target.section === 'wiki' || target.section === 'memory'"
          :key="target.section + activeWorkspace"
          :workspace="workspaces.some(w=>w.workspace_id===activeWorkspace&&w.status==='active')?activeWorkspace:''"
          :kind="target.section"
        />
        <Settings
          v-else-if="target.section === 'models' || target.section === 'credentials'"
          :key="target.section"
          :section="target.section"
          :workspaces="workspaces"
          :local="localAuth"
        />
      </div>
    </aside>
  </Transition>
</template>

<style scoped>
.world-drawer {
  position: absolute;
  top: 68px;
  right: 18px;
  bottom: 18px;
  height: auto;
  max-height: calc(100vh - 86px);
  width: min(660px, 54vw);
  max-width: calc(100vw - 36px);
  display: flex;
  flex-direction: column;
  background: color-mix(in srgb, var(--surface) 95%, transparent);
  backdrop-filter: blur(18px);
  -webkit-backdrop-filter: blur(18px);
  border: 1px solid var(--line-accent);
  border-top: 3px solid var(--accent-fill);
  border-radius: 16px;
  box-shadow: 0 20px 54px var(--overlay-shadow);
  color: var(--ink);
  overflow: hidden;
  z-index: 20;
}

.world-drawer-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 13px 20px;
  border-bottom: 1px solid var(--line);
  background: color-mix(in srgb, var(--surface-alt) 72%, var(--surface));
}

.world-drawer-titles {
  min-width: 0;
}

.world-drawer-titles h3 {
  margin: 0;
  font-size: 16px;
  line-height: 1.35;
  font-family: "Songti SC", "STSong", "Noto Serif SC", "PingFang SC", serif;
  letter-spacing: 0.02em;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.world-drawer-titles p {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--muted);
}

.world-drawer-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.world-btn-ghost,
.world-btn-close {
  border: 1px solid var(--line-control);
  background: var(--surface-raised);
  color: var(--ink-secondary);
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 150ms ease;
}

.world-btn-ghost:hover,
.world-btn-close:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--surface-hover);
}

.world-drawer-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 14px 20px 26px;
}

/* Harmonize embedded 2D views inside the scroll drawer */
.world-drawer-body :deep(.page-title) {
  padding: 6px 0 16px;
}

.world-drawer-body :deep(.page-title h1) {
  font-size: 20px;
}

.world-drawer-body :deep(.library-layout),
.world-drawer-body :deep(.knowledge-columns),
.world-drawer-body :deep(.personal-grid) {
  grid-template-columns: 1fr;
  gap: 16px;
}

.world-drawer-body :deep(.reader-panel) {
  position: static;
  min-height: 260px;
  max-height: none;
}

.world-drawer-body :deep(.reader-empty) {
  min-height: 220px;
  padding: 24px;
}

.world-drawer-body :deep(.entry-list) {
  max-height: 280px;
}

.world-drawer-body :deep(.table-wrap table) {
  min-width: 100%;
}

.world-drawer-body :deep(.form-panel),
.world-drawer-body :deep(.detail),
.world-drawer-body :deep(.search-panel),
.world-drawer-body :deep(.library-list),
.world-drawer-body :deep(.reader-panel) {
  background: var(--surface-raised);
  border-color: var(--line);
}

.world-drawer-enter-active,
.world-drawer-leave-active {
  transition: transform 220ms cubic-bezier(0.22, 1, 0.36, 1), opacity 180ms ease;
}

.world-drawer-enter-from,
.world-drawer-leave-to {
  transform: translateX(32px);
  opacity: 0;
}
</style>
