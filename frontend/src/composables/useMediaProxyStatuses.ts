import {
  computed,
  getCurrentInstance,
  getCurrentScope,
  onBeforeUnmount,
  onMounted,
  onScopeDispose,
  ref,
  shallowReactive,
  shallowRef,
  toValue,
  watch,
  type MaybeRefOrGetter,
  type Ref,
} from 'vue'

import { extractErrorMessage } from '@/api/client'
import {
  getMediaContentUrl,
  getMediaPreviewUrl,
  getProjectProxyStatuses,
  retryMediaProxy,
} from '@/api/projects'
import type { MediaProxyStatus, ProjectProxyStatusResponse } from '@/types/project'

export const PROXY_POLL_INTERVAL_MS = 1000

export interface UseMediaProxyStatusesOptions {
  /** queued/generating 状态下的轮询间隔，默认 1s。 */
  pollIntervalMs?: number
  /** 挂载后是否自动拉取一次批量状态，默认 true。 */
  autoRefresh?: boolean
}

interface ProjectProxyStore {
  projectId: string
  statuses: Ref<Record<string, MediaProxyStatus>>
  error: Ref<string>
  loading: Ref<boolean>
  hasLoaded: Ref<boolean>
  retrying: Ref<Record<string, boolean>>
  subscribers: number
  timer: ReturnType<typeof setTimeout> | null
  inflight: Promise<void> | null
  requestToken: number
  pollIntervalMs: number
}

const stores = new Map<string, ProjectProxyStore>()
const EMPTY_STATUSES: Record<string, MediaProxyStatus> = {}

export function isProxyPending(status: MediaProxyStatus | null | undefined): boolean {
  return Boolean(status && (status.status === 'queued' || status.status === 'generating'))
}

export function isProxyPlayable(status: MediaProxyStatus | null | undefined): boolean {
  return Boolean(status && (status.status === 'direct' || status.status === 'ready'))
}

export function isProxyFailed(status: MediaProxyStatus | null | undefined): boolean {
  return Boolean(status && status.status === 'failed')
}

function needsPolling(statuses: Record<string, MediaProxyStatus>): boolean {
  return Object.values(statuses).some((status) => isProxyPending(status))
}

function cancelPoll(target: ProjectProxyStore): void {
  if (target.timer === null) return
  clearTimeout(target.timer)
  target.timer = null
}

function schedulePoll(target: ProjectProxyStore): void {
  if (target.timer !== null) return
  if (target.subscribers <= 0) return
  if (!needsPolling(target.statuses.value)) return
  target.timer = setTimeout(() => {
    target.timer = null
    if (target.subscribers <= 0) return
    if (!needsPolling(target.statuses.value)) return
    void refreshStore(target)
  }, target.pollIntervalMs)
}

function syncPolling(target: ProjectProxyStore): void {
  if (needsPolling(target.statuses.value)) schedulePoll(target)
  else cancelPoll(target)
}

function applyStatus(
  target: ProjectProxyStore,
  status: MediaProxyStatus | null | undefined,
): void {
  if (!status || !status.media_id) return
  target.statuses.value = { ...target.statuses.value, [status.media_id]: status }
}

function createStore(projectId: string, pollIntervalMs: number): ProjectProxyStore {
  return {
    projectId,
    statuses: ref<Record<string, MediaProxyStatus>>({}),
    error: ref(''),
    loading: ref(false),
    hasLoaded: ref(false),
    retrying: ref<Record<string, boolean>>({}),
    subscribers: 0,
    timer: null,
    inflight: null,
    requestToken: 0,
    pollIntervalMs,
  }
}

function acquireStore(projectId: string, pollIntervalMs: number): ProjectProxyStore {
  let target = stores.get(projectId)
  if (!target) {
    target = createStore(projectId, pollIntervalMs)
    stores.set(projectId, target)
  }
  target.subscribers += 1
  return target
}

function releaseStore(target: ProjectProxyStore): void {
  target.subscribers = Math.max(0, target.subscribers - 1)
  if (target.subscribers > 0) return
  cancelPoll(target)
  target.requestToken += 1
  target.inflight = null
  if (stores.get(target.projectId) === target) stores.delete(target.projectId)
}

async function refreshStore(target: ProjectProxyStore): Promise<void> {
  if (!target.projectId) return
  if (target.inflight) return target.inflight
  const token = ++target.requestToken
  target.loading.value = true
  const task = (async () => {
    try {
      const response: ProjectProxyStatusResponse = await getProjectProxyStatuses(
        target.projectId,
      )
      if (token !== target.requestToken) return
      target.statuses.value = { ...(response?.items ?? {}) }
      target.error.value = ''
      target.hasLoaded.value = true
      syncPolling(target)
    } catch (error) {
      if (token !== target.requestToken) return
      target.error.value = extractErrorMessage(error)
      target.hasLoaded.value = true
      // 接口不可用（例如后端尚未部署预览代理）时停止轮询，避免无限报错。
      cancelPoll(target)
    } finally {
      if (token === target.requestToken) target.loading.value = false
    }
  })()
  target.inflight = task
  try {
    await task
  } finally {
    if (target.inflight === task) target.inflight = null
  }
}

async function retryStore(target: ProjectProxyStore, mediaId: string): Promise<void> {
  if (!target.projectId || !mediaId) return
  target.retrying.value = { ...target.retrying.value, [mediaId]: true }
  // 让仍在途的旧批量请求失效，避免重试后又被旧状态覆盖。
  target.requestToken += 1
  target.inflight = null
  target.loading.value = false
  try {
    const status = await retryMediaProxy(target.projectId, mediaId)
    if (target.subscribers <= 0) return
    applyStatus(target, status)
    target.error.value = ''
    target.hasLoaded.value = true
    syncPolling(target)
    await refreshStore(target)
  } catch (error) {
    if (target.subscribers > 0) target.error.value = extractErrorMessage(error)
  } finally {
    const next = { ...target.retrying.value }
    delete next[mediaId]
    target.retrying.value = next
  }
}

function previewUrlForStore(
  target: ProjectProxyStore | null | undefined,
  projectId: string,
  mediaId: string,
  assetType?: string,
): string {
  if (!projectId || !mediaId) return ''
  const status = target?.statuses.value[mediaId] ?? null
  if (isProxyPlayable(status)) {
    return getMediaPreviewUrl(projectId, mediaId, status?.revision ?? undefined)
  }
  // 图片/音频不需要代理转码；状态未抵达或后端不可用时仍直出原文件，
  // 避免非视频素材被状态请求阻塞。
  if (assetType && assetType !== 'video') {
    return getMediaContentUrl(projectId, mediaId)
  }
  return ''
}

/**
 * 按项目共享的预览代理状态。多个组件订阅同一个 projectId 时共用一份状态、
 * 一个轮询定时器，并在最后一个订阅者销毁时清理。
 */
export function useMediaProxyStatuses(
  projectIdSource: MaybeRefOrGetter<string | null | undefined>,
  options: UseMediaProxyStatusesOptions = {},
) {
  const pollIntervalMs = options.pollIntervalMs ?? PROXY_POLL_INTERVAL_MS
  const autoRefresh = options.autoRefresh !== false
  const activeProjectId = computed(() => String(toValue(projectIdSource) ?? '').trim())
  const store = shallowRef<ProjectProxyStore | null>(null)
  let mounted = false
  let disposed = false

  function bindProject(projectId: string): void {
    if (disposed) return
    if (store.value?.projectId === projectId) return
    if (store.value) releaseStore(store.value)
    store.value = projectId ? acquireStore(projectId, pollIntervalMs) : null
    if (
      mounted &&
      autoRefresh &&
      store.value &&
      !store.value.hasLoaded.value &&
      !store.value.inflight
    ) {
      void refreshStore(store.value)
    }
  }

  bindProject(activeProjectId.value)
  const stopWatch = watch(activeProjectId, (id) => bindProject(id))

  function cleanup(): void {
    if (disposed) return
    disposed = true
    stopWatch()
    if (store.value) {
      releaseStore(store.value)
      store.value = null
    }
  }

  if (getCurrentInstance()) {
    onMounted(() => {
      mounted = true
      const target = store.value
      if (autoRefresh && target && !target.hasLoaded.value && !target.inflight) {
        void refreshStore(target)
      }
    })
    onBeforeUnmount(cleanup)
  }
  if (getCurrentScope()) onScopeDispose(cleanup)

  const statuses = computed<Record<string, MediaProxyStatus>>(
    () => store.value?.statuses.value ?? EMPTY_STATUSES,
  )
  const error = computed(() => store.value?.error.value ?? '')
  const loading = computed(() => store.value?.loading.value ?? false)
  const hasLoaded = computed(() => store.value?.hasLoaded.value ?? false)

  function statusFor(mediaId: string): MediaProxyStatus | null {
    if (!mediaId) return null
    return store.value?.statuses.value[mediaId] ?? null
  }

  function previewUrlFor(mediaId: string, assetType?: string): string {
    return previewUrlForStore(store.value, activeProjectId.value, mediaId, assetType)
  }

  function retry(mediaId: string): Promise<void> {
    const target = store.value
    if (!target) return Promise.resolve()
    return retryStore(target, mediaId)
  }

  function refresh(): Promise<void> {
    const target = store.value
    if (!target) return Promise.resolve()
    return refreshStore(target)
  }

  function isRetrying(mediaId: string): boolean {
    return Boolean(store.value?.retrying.value[mediaId])
  }

  return {
    statuses,
    error,
    loading,
    hasLoaded,
    statusFor,
    previewUrlFor,
    retry,
    refresh,
    isRetrying,
  }
}

/**
 * 多项目订阅版本，供故事墙桌面等同时展示多个项目的组件使用。
 */
export function useMultiProjectProxyStatuses(
  projectIdsSource: MaybeRefOrGetter<Array<string | null | undefined>>,
  options: UseMediaProxyStatusesOptions = {},
) {
  const pollIntervalMs = options.pollIntervalMs ?? PROXY_POLL_INTERVAL_MS
  const autoRefresh = options.autoRefresh !== false
  const projectStores = shallowReactive(new Map<string, ProjectProxyStore>())
  let mounted = false
  let disposed = false

  const normalizeIds = (ids: Array<string | null | undefined> | null | undefined) =>
    Array.from(
      new Set(
        (ids ?? [])
          .map((id) => String(id ?? '').trim())
          .filter((id) => id.length > 0),
      ),
    )

  function syncProjects(ids: string[], allowFetch: boolean): void {
    if (disposed) return
    const wanted = new Set(ids)
    for (const [projectId, entry] of Array.from(projectStores.entries())) {
      if (wanted.has(projectId)) continue
      projectStores.delete(projectId)
      releaseStore(entry)
    }
    for (const projectId of wanted) {
      if (projectStores.has(projectId)) continue
      const entry = acquireStore(projectId, pollIntervalMs)
      projectStores.set(projectId, entry)
      if (allowFetch && autoRefresh && !entry.hasLoaded.value && !entry.inflight) {
        void refreshStore(entry)
      }
    }
  }

  syncProjects(normalizeIds(toValue(projectIdsSource)), false)
  const stopWatch = watch(
    () => normalizeIds(toValue(projectIdsSource)).join('\u0000'),
    () => syncProjects(normalizeIds(toValue(projectIdsSource)), mounted),
  )

  function cleanup(): void {
    if (disposed) return
    disposed = true
    stopWatch()
    for (const entry of projectStores.values()) releaseStore(entry)
    projectStores.clear()
  }

  if (getCurrentInstance()) {
    onMounted(() => {
      mounted = true
      if (!autoRefresh) return
      for (const entry of projectStores.values()) {
        if (!entry.hasLoaded.value && !entry.inflight) void refreshStore(entry)
      }
    })
    onBeforeUnmount(cleanup)
  }
  if (getCurrentScope()) onScopeDispose(cleanup)

  function statusFor(projectId: string, mediaId: string): MediaProxyStatus | null {
    if (!projectId || !mediaId) return null
    return projectStores.get(projectId)?.statuses.value[mediaId] ?? null
  }

  function previewUrlFor(
    projectId: string,
    mediaId: string,
    assetType?: string,
  ): string {
    return previewUrlForStore(
      projectStores.get(projectId) ?? null,
      projectId,
      mediaId,
      assetType,
    )
  }

  function errorFor(projectId: string): string {
    return projectStores.get(projectId)?.error.value ?? ''
  }

  function retry(projectId: string, mediaId: string): Promise<void> {
    const target = projectStores.get(projectId)
    if (!target) return Promise.resolve()
    return retryStore(target, mediaId)
  }

  function refresh(projectId?: string): Promise<void> {
    if (projectId) {
      const target = projectStores.get(projectId)
      return target ? refreshStore(target) : Promise.resolve()
    }
    return Promise.all(
      Array.from(projectStores.values()).map((entry) => refreshStore(entry)),
    ).then(() => undefined)
  }

  return {
    statusFor,
    previewUrlFor,
    errorFor,
    retry,
    refresh,
  }
}
