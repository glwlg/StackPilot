import { computed, ref } from 'vue'

export type ColorSchemePreference = 'system' | 'light' | 'dark'
export type ResolvedColorScheme = 'light' | 'dark'

const STORAGE_KEY = 'color-scheme'

function readStoredPreference(): ColorSchemePreference {
  if (typeof window === 'undefined') return 'system'
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY)
    if (stored === 'light' || stored === 'dark') return stored
  } catch {
    // Storage may be unavailable in restricted contexts; fall back to system.
  }
  return 'system'
}

function readSystemScheme(): ResolvedColorScheme {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return 'light'
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

const preference = ref<ColorSchemePreference>(readStoredPreference())
const systemScheme = ref<ResolvedColorScheme>(readSystemScheme())
let initialized = false

function syncMetaTag(pref: ColorSchemePreference) {
  if (typeof document === 'undefined') return
  let meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]')
  if (!meta) {
    meta = document.createElement('meta')
    meta.name = 'color-scheme'
    document.head.appendChild(meta)
  }
  meta.content = pref === 'system' ? 'light dark' : pref
}

function initListeners() {
  if (initialized || typeof window === 'undefined') return
  initialized = true
  syncMetaTag(preference.value)

  if (typeof window.matchMedia === 'function') {
    const media = window.matchMedia('(prefers-color-scheme: dark)')
    const onMediaChange = (event: MediaQueryListEvent) => {
      // Update resolved OS scheme only; never retroactively clear an explicit user pin.
      systemScheme.value = event.matches ? 'dark' : 'light'
    }
    media.addEventListener('change', onMediaChange)
  }

  window.addEventListener('storage', (event) => {
    if (event.key !== STORAGE_KEY) return
    const next: ColorSchemePreference =
      event.newValue === 'light' || event.newValue === 'dark' ? event.newValue : 'system'
    preference.value = next
    syncMetaTag(next)
  })
}

export function useColorScheme() {
  initListeners()

  const effectiveScheme = computed<ResolvedColorScheme>(() =>
    preference.value === 'system' ? systemScheme.value : preference.value,
  )

  function setScheme(next: ColorSchemePreference) {
    preference.value = next
    syncMetaTag(next)
    try {
      if (next === 'system') {
        window.localStorage.removeItem(STORAGE_KEY)
      } else {
        window.localStorage.setItem(STORAGE_KEY, next)
      }
    } catch {
      // Theme is already applied to the document even if persistence is blocked.
    }
  }

  function toggleScheme() {
    // Two-state chrome toggle: select the opposite of the currently rendered scheme,
    // and remove the stored override if toggling back matches the current OS preference.
    const target: ResolvedColorScheme = effectiveScheme.value === 'dark' ? 'light' : 'dark'
    if (target === systemScheme.value) {
      setScheme('system')
    } else {
      setScheme(target)
    }
  }

  return {
    preference,
    systemScheme,
    effectiveScheme,
    setScheme,
    toggleScheme,
  }
}
