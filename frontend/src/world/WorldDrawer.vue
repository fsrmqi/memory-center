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

const props = defineProps<{
  target: WorldDrawerTarget | null
  workspaces: Workspace[]
  selectedWorkspace: string
  localAuth: boolean
}>()

const emit = defineEmits<{
  close: []
  open2d: [target: WorldDrawerTarget]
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
          :workspace="activeWorkspace"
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
  top: 64px;
  right: 16px;
  bottom: 16px;
  width: min(680px, 56vw);
  max-width: calc(100vw - 32px);
  display: flex;
  flex-direction: column;
  background: color-mix(in srgb, var(--surface) 92%, transparent);
  backdrop-filter: blur(18px);
  -webkit-backdrop-filter: blur(18px);
  border: 1px solid var(--line);
  border-radius: 16px;
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.32);
  overflow: hidden;
  z-index: 20;
}

.world-drawer-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 18px;
  border-bottom: 1px solid var(--line);
  background: color-mix(in srgb, var(--surface) 96%, transparent);
}

.world-drawer-titles {
  min-width: 0;
}

.world-drawer-titles h3 {
  margin: 0;
  font-size: 15px;
  line-height: 1.3;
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
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 12px;
  cursor: pointer;
}

.world-btn-ghost:hover,
.world-btn-close:hover {
  border-color: var(--accent);
  color: var(--accent);
}

.world-drawer-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 18px 24px;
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
