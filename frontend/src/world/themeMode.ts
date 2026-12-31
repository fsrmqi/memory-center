import { computed, ref, watch } from 'vue'

export type ThemePreference = 'system' | 'light' | 'dark'
export type RealmScroll = 'honghuang' | 'celadon'

const THEME_PREF_STORAGE_KEY = 'mc.theme.preference.v1'
const REALM_STORAGE_KEY = 'mc.world.realm.v1'
const DARK_MEDIA_QUERY = '(prefers-color-scheme: dark)'

function getDarkMediaQuery(): MediaQueryList | null {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return null
  }
  return window.matchMedia(DARK_MEDIA_QUERY)
}

function readSystemDark(): boolean {
  return Boolean(getDarkMediaQuery()?.matches)
}

export function resolveAstralMode(preference: ThemePreference, isSystemDark: boolean): boolean {
  if (preference === 'dark') return true
  if (preference === 'light') return false
  return isSystemDark
}

function readInitialPreference(): ThemePreference {
  try {
    const val = globalThis.localStorage?.getItem(THEME_PREF_STORAGE_KEY)
    if (val === 'system' || val === 'light' || val === 'dark') return val
  } catch {
    // Ignore storage errors
  }
  return 'system'
}

function readInitialRealm(): RealmScroll {
  try {
    const val = globalThis.localStorage?.getItem(REALM_STORAGE_KEY)
    return val === 'celadon' ? 'celadon' : 'honghuang'
  } catch {
    return 'honghuang'
  }
}

export const themePreference = ref<ThemePreference>(readInitialPreference())
export const systemDark = ref<boolean>(readSystemDark())
export const astralMode = computed<boolean>(() =>
  resolveAstralMode(themePreference.value, systemDark.value)
)
export const realmScroll = ref<RealmScroll>(readInitialRealm())

function syncThemeColorMeta(isAstral: boolean) {
  if (typeof document === 'undefined') return
  const color = isAstral ? '#08101b' : '#efe8d5'
  const existing = document.querySelectorAll('meta[name="theme-color"]')
  if (!existing.length) {
    const meta = document.createElement('meta')
    meta.name = 'theme-color'
    meta.content = color
    document.head?.appendChild(meta)
    return
  }
  existing.forEach(node => {
    node.setAttribute('content', color)
    node.removeAttribute('media')
  })
}

export function syncRootThemeAttr(
  isAstral = astralMode.value,
  preference: ThemePreference = themePreference.value
) {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  root.dataset.mcTheme = isAstral ? 'astral' : 'celadon'
  root.dataset.mcThemeMode = preference
  root.style.colorScheme = isAstral ? 'dark' : 'light'
  syncThemeColorMeta(isAstral)
}

export function setThemePreference(next: ThemePreference) {
  themePreference.value = next
}

export function cycleThemePreference() {
  const order: ThemePreference[] = ['system', 'light', 'dark']
  const idx = order.indexOf(themePreference.value)
  themePreference.value = order[(idx + 1) % order.length]
}

export function toggleAstralTheme() {
  themePreference.value = astralMode.value ? 'light' : 'dark'
}

export function toggleRealmScroll() {
  realmScroll.value = realmScroll.value === 'honghuang' ? 'celadon' : 'honghuang'
}

const mediaQuery = getDarkMediaQuery()
if (mediaQuery) {
  const handleSystemChange = (event: MediaQueryListEvent) => {
    systemDark.value = event.matches
  }
  if (typeof mediaQuery.addEventListener === 'function') {
    mediaQuery.addEventListener('change', handleSystemChange)
  } else if (typeof mediaQuery.addListener === 'function') {
    mediaQuery.addListener(handleSystemChange)
  }
}

syncRootThemeAttr(astralMode.value, themePreference.value)

watch([astralMode, themePreference], ([isAstral, pref]) => {
  syncRootThemeAttr(isAstral, pref)
})

watch(themePreference, pref => {
  try {
    globalThis.localStorage?.setItem(THEME_PREF_STORAGE_KEY, pref)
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
