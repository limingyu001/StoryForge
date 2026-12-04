const THUMB_WIDTH = 320
const THUMB_HEIGHT = 180
const MAX_CACHE_ENTRIES = 120
const THUMB_TIMEOUT_MS = 12_000

const cache = new Map<string, string>()
const inflight = new Map<string, Promise<string | null>>()
let queue: Promise<unknown> = Promise.resolve()

export function cachedThumbnail(url: string): string | null {
  return cache.get(url) ?? null
}

function remember(url: string, data: string): void {
  cache.set(url, data)
  if (cache.size <= MAX_CACHE_ENTRIES) return
  const oldest = cache.keys().next().value
  if (oldest) cache.delete(oldest)
}

function drawFrame(video: HTMLVideoElement): string | null {
  const width = video.videoWidth
  const height = video.videoHeight
  if (!width || !height) return null
  const canvas = document.createElement('canvas')
  canvas.width = THUMB_WIDTH
  canvas.height = THUMB_HEIGHT
  const context = canvas.getContext('2d')
  if (!context) return null
  context.fillStyle = '#111713'
  context.fillRect(0, 0, THUMB_WIDTH, THUMB_HEIGHT)
  const scale = Math.min(THUMB_WIDTH / width, THUMB_HEIGHT / height)
  const drawWidth = width * scale
  const drawHeight = height * scale
  context.drawImage(
    video,
    (THUMB_WIDTH - drawWidth) / 2,
    (THUMB_HEIGHT - drawHeight) / 2,
    drawWidth,
    drawHeight,
  )
  try {
    return canvas.toDataURL('image/jpeg', 0.72)
  } catch {
    return null
  }
}

function generate(url: string): Promise<string | null> {
  return new Promise((resolve) => {
    const video = document.createElement('video')
    video.muted = true
    video.playsInline = true
    video.preload = 'metadata'

    let settled = false
    let timer = 0

    const finish = (data: string | null): void => {
      if (settled) return
      settled = true
      window.clearTimeout(timer)
      video.pause()
      video.removeAttribute('src')
      video.load()
      resolve(data)
    }

    const sampleTime = (): number => {
      const duration = Number.isFinite(video.duration) ? video.duration : 0
      return Math.min(1.5, Math.max(0, duration * 0.1))
    }

    const capture = (): void => {
      finish(drawFrame(video))
    }

    const seekToSample = (): void => {
      const target = sampleTime()
      if (Math.abs(video.currentTime - target) < 0.04) {
        if (video.readyState >= 2) capture()
        return
      }
      video.currentTime = target
    }

    const captureIfReady = (): void => {
      if (video.readyState < 2) return
      if (Math.abs(video.currentTime - sampleTime()) < 0.06) capture()
    }

    timer = window.setTimeout(() => finish(null), THUMB_TIMEOUT_MS)
    video.addEventListener('loadedmetadata', seekToSample, { once: true })
    video.addEventListener('seeked', captureIfReady, { once: true })
    video.addEventListener('loadeddata', captureIfReady, { once: true })
    video.addEventListener('error', () => finish(null), { once: true })
    video.src = url
    video.load()
  })
}

/**
 * Generate (or reuse) a JPEG poster for a media file. Rendering happens on a
 * detached video so the asset pool and timeline clips can share one image
 * without mounting one <video> per asset.
 */
export function loadThumbnail(url: string): Promise<string | null> {
  if (!url) return Promise.resolve(null)
  const hit = cache.get(url)
  if (hit) return Promise.resolve(hit)
  const pending = inflight.get(url)
  if (pending) return pending

  const job: Promise<string | null> = queue
    .then(() => generate(url))
    .then((data) => {
      if (data) remember(url, data)
      return data
    })
    .catch(() => null)
    .finally(() => {
      inflight.delete(url)
    })

  inflight.set(url, job)
  queue = job
  return job
}