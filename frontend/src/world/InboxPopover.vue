<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import type { Workspace } from '../api'
import { decideLetter, pendingLetters, refreshWorldEcosystem } from '../world/data/worldStore'

const props = defineProps<{
  workspaces: Workspace[]
  open: boolean
  variant?: 'world' | 'header'
}>()

const emit = defineEmits<{
  'update:open': [value: boolean]
}>()

const wrapEl = ref<HTMLElement | null>(null)

function onToggle() {
  const next = !props.open
  emit('update:open', next)
  if (next) void refreshWorldEcosystem(props.workspaces)
}

function onDocClick(e: MouseEvent) {
  if (!props.open || !wrapEl.value) return
  if (!wrapEl.value.contains(e.target as Node)) {
    emit('update:open', false)
  }
}

function onDocKeydown(e: KeyboardEvent) {
  if (props.open && e.key === 'Escape') {
    emit('update:open', false)
  }
}

onMounted(() => {
  document.addEventListener('pointerdown', onDocClick)
  document.addEventListener('keydown', onDocKeydown)
})
onUnmounted(() => {
  document.removeEventListener('pointerdown', onDocClick)
  document.removeEventListener('keydown', onDocKeydown)
})
</script>

<template>
  <div v-if="open || pendingLetters.length" ref="wrapEl" class="inbox-wrap">
    <button
      type="button"
      class="inbox-trigger"
      :class="[variant === 'header' ? 'header-style' : 'world-style', { open }]"
      :aria-expanded="open"
      aria-haspopup="dialog"
      @click="onToggle"
    >
      <span>信笺匣</span>
      <span v-if="pendingLetters.length" class="cinnabar-badge">{{ pendingLetters.length }}</span>
    </button>

    <div v-if="open" class="inbox-popover" role="dialog" aria-label="待我拍板">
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
</template>

<style scoped>
.inbox-wrap {
  position: relative;
  display: inline-flex;
}

.inbox-trigger {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  border: 1px solid var(--line-control);
  background: var(--surface-raised);
  color: var(--ink-secondary);
  transition: all 160ms ease;
}

.inbox-trigger:hover {
  border-color: var(--accent);
  color: var(--accent);
}

.inbox-trigger.open {
  background: var(--accent-fill);
  border-color: var(--accent-fill);
  color: #f8f5ec;
}

.cinnabar-badge {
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

.inbox-popover {
  position: absolute;
  top: calc(100% + 10px);
  right: 0;
  width: min(360px, 88vw);
  max-height: 68vh;
  overflow-y: auto;
  padding: 14px;
  border-radius: 16px;
  background: var(--surface);
  border: 1px solid var(--line-accent);
  border-top: 3px solid var(--accent-fill);
  color: var(--ink);
  box-shadow: 0 18px 44px var(--overlay-shadow);
  z-index: 40;
}

.inbox-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line);
}

.inbox-head strong {
  font-family: "Songti SC", "STSong", "Noto Serif SC", "PingFang SC", serif;
  font-size: 15px;
}

.inbox-head small,
.inbox-empty {
  font-size: 12px;
  color: var(--muted);
}

.inbox-empty {
  margin: 14px 0 4px;
  line-height: 1.65;
}

.inbox-list {
  display: grid;
  gap: 10px;
  margin-top: 10px;
}

.letter-card {
  padding: 11px 12px;
  border-radius: 12px;
  background: var(--surface-alt);
  border: 1px solid var(--line);
}

.letter-meta {
  font-size: 11px;
  font-weight: 600;
  color: var(--accent);
}

.letter-body {
  margin: 6px 0 10px;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--ink);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.letter-actions {
  display: flex;
  gap: 8px;
}

.btn-accept,
.btn-dismiss {
  padding: 4px 12px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  border: 1px solid transparent;
}

.btn-accept {
  background: var(--accent-fill);
  color: #f8f5ec;
}

.btn-dismiss {
  background: transparent;
  border-color: var(--line-control);
  color: var(--ink-secondary);
}
</style>
