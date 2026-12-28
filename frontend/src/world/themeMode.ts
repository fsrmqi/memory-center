import { ref, watch } from 'vue'

const THEME_STORAGE_KEY = 'mc.theme.astral.v1'
const REALM_STORAGE_KEY = 'mc.world.realm.v1'

export type RealmScroll = 'honghuang' | 'celadon'

function readInitialAstral(): boolean {
  try {
    return globalThis.localStorage?.getItem(THEME_STORAGE_KEY) === '1'
  } catch {
    return false
  }
}

function readInitialRealm(): RealmScroll {
  try {
    const val = globalThis.localStorage?.getItem(REALM_STORAGE_KEY)
    return val === 'celadon' ? 'celadon' : 'honghuang'
  } catch {
    return 'honghuang'
  }
}

export const astralMode = ref<boolean>(readInitialAstral())
export const realmScroll = ref<RealmScroll>(readInitialRealm())

export function syncRootThemeAttr(isAstral = astralMode.value) {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.mcTheme = isAstral ? 'astral' : 'celadon'
  }
}

export function toggleAstralTheme() {
  astralMode.value = !astralMode.value
}

export function toggleRealmScroll() {
  realmScroll.value = realmScroll.value === 'honghuang' ? 'celadon' : 'honghuang'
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

watch(realmScroll, val => {
  try {
    globalThis.localStorage?.setItem(REALM_STORAGE_KEY, val)
  } catch {
    // Ignore storage errors
  }
})
