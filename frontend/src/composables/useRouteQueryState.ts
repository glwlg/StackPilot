import { onBeforeUnmount, watch, type Ref } from 'vue'
import { useRoute, useRouter, type LocationQueryRaw } from 'vue-router'

type RouteQueryStateOptions<T> = {
  defaultValue: T
  parse?: (value: string) => T
  serialize?: (value: T) => string
  allowedValues?: readonly T[]
}

function queryValue(value: unknown) {
  if (Array.isArray(value)) return String(value[0] || '')
  return typeof value === 'string' ? value : ''
}

function sameQuery(left: LocationQueryRaw, right: LocationQueryRaw) {
  const leftKeys = Object.keys(left).sort()
  const rightKeys = Object.keys(right).sort()
  if (leftKeys.length !== rightKeys.length) return false
  return leftKeys.every((key, index) => key === rightKeys[index] && String(left[key] ?? '') === String(right[key] ?? ''))
}

export function useRouteQueryState<T extends string | number>(
  key: string,
  target: Ref<T>,
  options: RouteQueryStateOptions<T>,
) {
  const route = useRoute()
  const router = useRouter()
  const parse = options.parse || ((value: string) => value as T)
  const serialize = options.serialize || ((value: T) => String(value))
  const defaultSerialized = serialize(options.defaultValue)
  let applyingRoute = false
  let syncTimer: number | undefined

  function clearSyncTimer() {
    if (syncTimer !== undefined) {
      window.clearTimeout(syncTimer)
      syncTimer = undefined
    }
  }

  function commitQuery(value: T) {
    const serialized = serialize(value).trim()
    const nextQuery = { ...route.query } as LocationQueryRaw
    if (!serialized || serialized === defaultSerialized) delete nextQuery[key]
    else nextQuery[key] = serialized
    if (sameQuery(route.query as LocationQueryRaw, nextQuery)) return
    void router.replace({ query: nextQuery })
  }

  function routeValue() {
    const raw = queryValue(route.query[key])
    if (!raw) return options.defaultValue
    const parsed = parse(raw)
    if (options.allowedValues && !options.allowedValues.includes(parsed)) return options.defaultValue
    return parsed
  }

  watch(
    () => route.query[key],
    () => {
      const nextValue = routeValue()
      if (target.value === nextValue) return
      clearSyncTimer()
      applyingRoute = true
      target.value = nextValue
      applyingRoute = false
    },
    { immediate: true },
  )

  watch(target, (value) => {
    if (applyingRoute) return
    clearSyncTimer()
    if (options.allowedValues) {
      commitQuery(value)
      return
    }
    syncTimer = window.setTimeout(() => {
      syncTimer = undefined
      commitQuery(value)
    }, 180)
  })

  onBeforeUnmount(clearSyncTimer)
}
