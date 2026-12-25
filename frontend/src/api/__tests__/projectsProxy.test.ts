import { beforeEach, describe, expect, it, vi } from 'vitest'

const get = vi.fn<(url: string, config?: unknown) => Promise<{ data: unknown }>>()
const post = vi.fn<
  (url: string, payload?: unknown, config?: unknown) => Promise<{ data: unknown }>
>()

vi.mock('@/api/client', () => ({
  API_BASE_URL: '/api',
  apiClient: {
    get: (url: string, config?: unknown) => get(url, config),
    post: (url: string, payload?: unknown, config?: unknown) => post(url, payload, config),
  },
}))

import {
  getMediaContentUrl,
  getMediaPreviewUrl,
  getMediaProxyStatus,
  getProjectProxyStatuses,
  retryMediaProxy,
} from '@/api/projects'

const READY_STATUS = {
  media_id: 'media_1',
  required: true,
  status: 'ready' as const,
  error: null,
  revision: 'rev-1',
  progress: null,
}

describe('projects preview proxy API', () => {
  beforeEach(() => {
    get.mockReset()
    post.mockReset()
  })

  it('GETs a single media proxy status with encoded ids', async () => {
    get.mockResolvedValue({ data: READY_STATUS })
    await expect(getMediaProxyStatus('project 1', 'media 1')).resolves.toEqual(READY_STATUS)
    expect(get).toHaveBeenCalledWith('/projects/project%201/media/media%201/proxy', undefined)
  })

  it('POSTs proxy retry and returns the new status', async () => {
    const queued = { ...READY_STATUS, status: 'queued' as const, progress: 0 }
    post.mockResolvedValue({ data: queued })
    await expect(retryMediaProxy('project_1', 'media_1')).resolves.toEqual(queued)
    expect(post).toHaveBeenCalledWith(
      '/projects/project_1/media/media_1/proxy/retry',
      undefined,
      undefined,
    )
  })

  it('GETs the project-wide proxy status batch', async () => {
    const batch = { project_id: 'project_1', items: { media_1: READY_STATUS } }
    get.mockResolvedValue({ data: batch })
    await expect(getProjectProxyStatuses('project_1')).resolves.toEqual(batch)
    expect(get).toHaveBeenCalledWith('/projects/project_1/proxy-status', undefined)
  })

  it('builds preview URLs with preview=1 and optional revision', () => {
    expect(getMediaPreviewUrl('project 1', 'media 1')).toBe(
      '/api/projects/project%201/media/media%201/content?preview=1',
    )
    expect(getMediaPreviewUrl('project_1', 'media_1', 'rev-1')).toBe(
      '/api/projects/project_1/media/media_1/content?preview=1&v=rev-1',
    )
    expect(getMediaPreviewUrl('project_1', 'media_1', null)).toBe(
      '/api/projects/project_1/media/media_1/content?preview=1',
    )
    expect(getMediaPreviewUrl('project_1', 'media_1', 'rev:1')).toBe(
      '/api/projects/project_1/media/media_1/content?preview=1&v=rev%3A1',
    )
    expect(getMediaContentUrl('project_1', 'media_1')).toBe(
      '/api/projects/project_1/media/media_1/content',
    )
  })
})
