<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { closeDialog, dialogIsClosing } from '../motion'

const props = withDefaults(defineProps<{
  open: boolean
  title: string
  subtitle?: string
  ariaLabel?: string
  size?: 'md' | 'lg' | 'xl'
  closeLabel?: string
}>(), {
  subtitle: '',
  ariaLabel: '',
  size: 'lg',
  closeLabel: '关闭',
})

const emit = defineEmits<{
  close: []
}>()

const dialogEl = ref<HTMLDialogElement | null>(null)
const headingEl = ref<HTMLElement | null>(null)
const rendered = ref(props.open)
const titleId = useId()
let pointerDownOnBackdrop = false
let restoreFocusEl: HTMLElement | null = null
let transitionSeq = 0

function restorePreviousFocus() {
  const prev = restoreFocusEl
  restoreFocusEl = null
  if (prev && prev.isConnected) {
    prev.focus({ preventScroll: true })
  }
}

async function syncOpen(isOpen: boolean) {
  const seq = ++transitionSeq
  if (isOpen) {
    if (!restoreFocusEl && typeof document !== 'undefined' && document.activeElement instanceof HTMLElement) {
      restoreFocusEl = document.activeElement
    }
    rendered.value = true
    await nextTick()
    if (seq !== transitionSeq || !props.open) return
    const target = dialogEl.value
    if (target && !target.open) target.showModal()
    headingEl.value?.focus({ preventScroll: true })
    return
  }
  const el = dialogEl.value
  if (el?.open && !dialogIsClosing(el)) {
    await closeDialog(el)
    if (seq !== transitionSeq) return
  } else if (el?.open && dialogIsClosing(el)) {
    await closeDialog(el)
    if (seq !== transitionSeq) return
  }
  rendered.value = false
  restorePreviousFocus()
}

watch(() => props.open, isOpen => {
  void syncOpen(isOpen)
}, { immediate: true })

onBeforeUnmount(() => {
  transitionSeq++
  const el = dialogEl.value
  if (el?.open) el.close()
  restorePreviousFocus()
})

function onPointerDown(event: PointerEvent) {
  pointerDownOnBackdrop = event.target === dialogEl.value
}

function onClick(event: MouseEvent) {
  const shouldClose = pointerDownOnBackdrop && event.target === dialogEl.value
  pointerDownOnBackdrop = false
  if (shouldClose) emit('close')
}

function requestClose() {
  emit('close')
}
</script>

<template>
  <dialog
    v-if="rendered"
    ref="dialogEl"
    :class="['detail-dialog', `detail-dialog--${size}`]"
    :aria-labelledby="ariaLabel ? undefined : titleId"
    :aria-label="ariaLabel || undefined"
    @cancel.prevent="requestClose"
    @pointerdown="onPointerDown"
    @click="onClick"
  >
    <div class="detail-dialog-surface">
      <header class="detail-dialog-header">
        <div class="detail-dialog-heading">
          <h2 :id="titleId" ref="headingEl" tabindex="-1">{{ title }}</h2>
          <p v-if="subtitle" class="muted">{{ subtitle }}</p>
        </div>
        <div class="detail-dialog-controls">
          <slot name="header-extra" />
          <button type="button" class="detail-dialog-close" :aria-label="closeLabel" @click="requestClose">
            {{ closeLabel }}
          </button>
        </div>
      </header>
      <div class="detail-dialog-body">
        <slot />
      </div>
      <footer v-if="$slots.footer" class="detail-dialog-footer">
        <slot name="footer" />
      </footer>
    </div>
  </dialog>
</template>

<style scoped>
dialog.detail-dialog {
  padding: 0;
  border: 0;
  background: transparent;
  overflow: visible;
  width: min(760px, 94vw);
  max-width: min(760px, 94vw);
  max-height: 88vh;
  max-height: 88dvh;
}

dialog.detail-dialog--md {
  width: min(620px, 94vw);
  max-width: min(620px, 94vw);
}

dialog.detail-dialog--lg {
  width: min(820px, 94vw);
  max-width: min(820px, 94vw);
}

dialog.detail-dialog--xl {
  width: min(980px, 95vw);
  max-width: min(980px, 95vw);
}

dialog.detail-dialog[open] {
  position: fixed;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  margin: 0;
  padding: 0;
  border: 0;
  background: transparent;
  box-shadow: none;
  overflow: visible;
}

.detail-dialog-surface {
  display: flex;
  flex-direction: column;
  max-height: 88vh;
  max-height: 88dvh;
  background: var(--surface-raised);
  color: var(--ink);
  border: 1px solid var(--line-accent);
  border-radius: 16px;
  box-shadow: 0 24px 64px var(--overlay-shadow);
  overflow: hidden;
}

.detail-dialog-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 18px 24px;
  border-bottom: 1px solid var(--line);
  background: color-mix(in srgb, var(--surface-alt) 68%, var(--surface-raised));
  flex-shrink: 0;
}

.detail-dialog-heading {
  min-width: 0;
  flex: 1;
}

.detail-dialog-heading h2 {
  margin: 0;
  font-size: 18px;
  line-height: 1.4;
  color: var(--ink);
  overflow-wrap: anywhere;
  font-family: "Songti SC", "STSong", "Noto Serif SC", "PingFang SC", serif;
}

.detail-dialog-heading h2:focus {
  outline: none;
}

.detail-dialog-heading p {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.detail-dialog-controls {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}

.detail-dialog-close {
  border-radius: 999px;
  padding: 5px 14px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid var(--line-control);
  background: var(--surface);
  color: var(--ink-secondary);
}

.detail-dialog-body {
  padding: 20px 24px 24px;
  overflow-y: auto;
  min-height: 0;
  flex: 1;
  display: grid;
  gap: 14px;
}

.detail-dialog-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 10px;
  padding: 14px 24px;
  border-top: 1px solid var(--line);
  background: color-mix(in srgb, var(--surface-alt) 48%, var(--surface-raised));
  flex-shrink: 0;
}

@media (max-width: 700px) {
  .detail-dialog-header,
  .detail-dialog-footer {
    padding: 14px 16px;
  }
  .detail-dialog-body {
    padding: 16px;
  }
  .detail-dialog-header {
    flex-wrap: wrap;
  }
}
</style>
