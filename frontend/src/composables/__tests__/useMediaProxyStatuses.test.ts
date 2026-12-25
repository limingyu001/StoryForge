import { createRenderer, nextTick, type App } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const getProjectProxyStatuses = vi.fn()
const retryMediaProxy = vi.fn()
const getMediaPreviewUrl = vi.fn(
  (projectId: string, mediaId: string, revision?: string) =>
    `/api/projects/${projectId}/media/${mediaId}/content?preview=1${
      revision ? `&v=${revision}` : ''
    }`,
)
const getMediaContentUrl = vi.fn(
  (projectId: string, mediaId: string) =>
    `/api/projects/${projectId}/media/${mediaId}/content`,
)

vi.mock('@/api/projects', () => ({
  getProjectProxyStatuses: (...args: unknown[]) => getProjectProxyStatuses(...args),
  retryMediaProxy: (...args: unknown[]) => retryMediaProxy(...args),
  getMediaPreviewUrl: (...args: [string, string, string?]) => getMediaPreviewUrl(...args),
  getMediaContentUrl: (...args: [string, string]) => getMediaContentUrl(...args),
}))

vi.mock('@/api/client', () => ({
  extractErrorMessage: (error: unknown) =>
    error instanceof Error ? error.message : '未知错误',
}))

import { useMediaProxyStatuses } from '@/composables/useMediaProxyStatuses'
import type { MediaProxyStatus } from '@/types/project'

function proxyStatus(
  partial: Partial<MediaProxyStatus> & { media_id: string },
): MediaProxyStatus {
  return {
    required: true,
    status: 'queued',
    error: null,
    revision: null,
    progress: null,
    ...partial,
  }
}

function createHeadlessApp(setup: () => void): { app: App; mount: () => void } {
  const renderer = createRenderer<Record<string, unknown>, Record<string, unknown>>({
    patchProp() {},
    insert() {},
    remove() {},
    createElement: () => ({}),
    createText: () => ({}),
    createComment: () => ({}),
    setText() {},
    setElementText() {},
    parentNode: () => null,
    nextSibling: () => null,
  })
  const app = renderer.createApp({
    setup() {
      setup()
      return () => null
    },
  })
  const root = {}
  return { app, mount: () => app.mount(root) }
}

const mountedApps: App[] = []

function mountComposable(
  projectId: string,
  options?: { pollIntervalMs?: number; autoRefresh?: boolean },
): ReturnType<typeof useMediaProxyStatuses> {
  let result!: ReturnType<typeof useMediaProxyStatuses>
  const created = createHeadlessApp(() => {
    result = useMediaProxyStatuses(projectId, options)
  })
  mountedApps.push(created.app)
  created.mount()
  return result
}

async function flush(): Promise<void> {
  await nextTick()
  for (let index = 0; index < 20; index += 1) await Promise.resolve()
  await nextTick()
}

describe('useMediaProxyStatuses', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    getProjectProxyStatuses.mockReset()
    retryMediaProxy.mockReset()
    getMediaPreviewUrl.mockClear()
    getMediaContentUrl.mockClear()
  })

  afterEach(() => {
    while (mountedApps.length) mountedApps.pop()?.unmount()
    vi.useRealTimers()
  })

  it('polls queued/generating once per second and exposes preview URL only when ready', async () => {
    getProjectProxyStatuses
      .mockResolvedValueOnce({
        project_id: 'p1',
        items: { m1: proxyStatus({ media_id: 'm1', status: 'queued' }) },
      })
      .mockResolvedValueOnce({
        project_id: 'p1',
        items: {
          m1: proxyStatus({ media_id: 'm1', status: 'generating', progress: 40 }),
        },
      })
      .mockResolvedValueOnce({
        project_id: 'p1',
        items: {
          m1: proxyStatus({ media_id: 'm1', status: 'ready', revision: 'rev-2' }),
        },
      })

    const proxy = mountComposable('p1', { pollIntervalMs: 1000 })
    await flush()

    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(1)
    expect(proxy.statusFor('m1')?.status).toBe('queued')
    expect(proxy.previewUrlFor('m1')).toBe('')
    // 图片/音频在状态未知或非 direct/ready 时仍直出原文件，避免预览延迟。
    expect(proxy.previewUrlFor('img-1', 'image')).toBe(
      '/api/projects/p1/media/img-1/content',
    )
    expect(proxy.previewUrlFor('aud-1', 'audio')).toBe(
      '/api/projects/p1/media/aud-1/content',
    )

    await vi.advanceTimersByTimeAsync(1000)
    await flush()
    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(2)
    expect(proxy.statusFor('m1')?.status).toBe('generating')
    expect(proxy.statusFor('m1')?.progress).toBe(40)
    expect(proxy.previewUrlFor('m1')).toBe('')

    await vi.advanceTimersByTimeAsync(1000)
    await flush()
    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(3)
    expect(proxy.statusFor('m1')?.status).toBe('ready')
    expect(proxy.previewUrlFor('m1')).toBe(
      '/api/projects/p1/media/m1/content?preview=1&v=rev-2',
    )

    // 就绪后停止轮询。
    await vi.advanceTimersByTimeAsync(5000)
    await flush()
    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(3)
  })

  it('does not poll when every media item is direct or ready', async () => {
    getProjectProxyStatuses.mockResolvedValue({
      project_id: 'p2',
      items: {
        m1: proxyStatus({ media_id: 'm1', status: 'direct', revision: null }),
        m2: proxyStatus({ media_id: 'm2', status: 'ready', revision: 'r2' }),
      },
    })

    const proxy = mountComposable('p2', { pollIntervalMs: 1000 })
    await flush()
    expect(proxy.previewUrlFor('m1')).toBe(
      '/api/projects/p2/media/m1/content?preview=1',
    )
    expect(proxy.previewUrlFor('m2')).toBe(
      '/api/projects/p2/media/m2/content?preview=1&v=r2',
    )

    await vi.advanceTimersByTimeAsync(5000)
    await flush()
    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(1)
  })

  it('retry clears failure, queues media, refreshes and resumes polling', async () => {
    getProjectProxyStatuses
      .mockResolvedValueOnce({
        project_id: 'p3',
        items: {
          m1: proxyStatus({
            media_id: 'm1',
            status: 'failed',
            error: '解码失败',
          }),
        },
      })
      .mockResolvedValueOnce({
        project_id: 'p3',
        items: { m1: proxyStatus({ media_id: 'm1', status: 'queued' }) },
      })
      .mockResolvedValueOnce({
        project_id: 'p3',
        items: {
          m1: proxyStatus({ media_id: 'm1', status: 'ready', revision: 'rev-r' }),
        },
      })
    retryMediaProxy.mockResolvedValueOnce(
      proxyStatus({ media_id: 'm1', status: 'queued', progress: 0 }),
    )

    const proxy = mountComposable('p3', { pollIntervalMs: 1000 })
    await flush()
    expect(proxy.statusFor('m1')?.status).toBe('failed')
    expect(proxy.previewUrlFor('m1')).toBe('')

    const retrying = proxy.retry('m1')
    await flush()
    await retrying
    expect(retryMediaProxy).toHaveBeenCalledWith('p3', 'm1')
    expect(proxy.statusFor('m1')?.status).toBe('queued')
    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(2)

    await vi.advanceTimersByTimeAsync(1000)
    await flush()
    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(3)
    expect(proxy.statusFor('m1')?.status).toBe('ready')
    expect(proxy.previewUrlFor('m1')).toBe(
      '/api/projects/p3/media/m1/content?preview=1&v=rev-r',
    )
  })

  it('shares one status store and poll timer across subscribers, cleaning up on unmount', async () => {
    getProjectProxyStatuses.mockResolvedValue({
      project_id: 'p4',
      items: { m1: proxyStatus({ media_id: 'm1', status: 'queued' }) },
    })
    const first = mountComposable('p4', { pollIntervalMs: 1000 })
    const second = mountComposable('p4', { pollIntervalMs: 1000 })
    await flush()
    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(1000)
    await flush()
    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(2)
    expect(first.statusFor('m1')?.status).toBe('queued')
    expect(second.statusFor('m1')?.status).toBe('queued')

    mountedApps.pop()?.unmount()
    await vi.advanceTimersByTimeAsync(1000)
    await flush()
    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(3)

    mountedApps.pop()?.unmount()
    await vi.advanceTimersByTimeAsync(5000)
    await flush()
    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(3)
  })

  it('fails gracefully and stops polling when the status endpoint is unavailable', async () => {
    getProjectProxyStatuses.mockRejectedValue(new Error('连接失败'))

    const proxy = mountComposable('p5', { pollIntervalMs: 1000 })
    await flush()
    expect(proxy.error.value).toBe('连接失败')
    expect(proxy.hasLoaded.value).toBe(true)
    expect(proxy.statusFor('m1')).toBeNull()
    expect(proxy.previewUrlFor('m1')).toBe('')

    await vi.advanceTimersByTimeAsync(5000)
    await flush()
    expect(getProjectProxyStatuses).toHaveBeenCalledTimes(1)
  })
})
