import { ref, watch } from 'vue'

const THEME_STORAGE_KEY = 'mc.theme.astral.v1'

function readInitialAstral(): boolean {
  try {
    return globalThis.localStorage?.getItem(THEME_STORAGE_KEY) === '1'
  } catch {
    return false
  }
}

export const astralMode = ref<boolean>(readInitialAstral())

export function syncRootThemeAttr(isAstral = astralMode.value) {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.mcTheme = isAstral ? 'astral' : 'celadon'
  }
}

export function toggleAstralTheme() {
  astralMode.value = !astralMode.value
}

syncRootThemeAttr(astralMode.value)

watch(astralMode, val => {
  syncRootThemeAttr(val)
  try {
    globalThis.localStorage?.setItem(THEME_STORAGE_KEY, val ? '1' : '0')
  } catch {
    // Ignore storage errors
  }
})
