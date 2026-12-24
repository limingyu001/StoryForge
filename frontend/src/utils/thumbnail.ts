export const DEFAULT_THUMBNAIL_WIDTH = 320
const THUMB_HEIGHT = 180
const MAX_THUMBNAIL_WIDTH = 960
const MAX_CACHE_ENTRIES = 360
/**
 * 同时在解码的视频数。
 *
 * 取帧要等浏览器读元数据、seek、解码并呈现一帧，单帧通常要几百毫秒。
 * 实测 6 路比 4 路收尾更快、比 8 路更稳，既能把等待重叠起来，
 * 也不会一次开几十个解码器拖慢页面。
 */
export const MAX_THUMBNAIL_CONCURRENCY = 6
const METADATA_TIMEOUT_MS = 12_000
const FRAME_TIMEOUT_MS = 6_000
/** seeked 之后等画面真正呈现的兜底时限（requestVideoFrameCallback 没回来时用） */
const CAPTURE_FALLBACK_MS = 250
/** 浏览器没有 requestVideoFrameCallback 时，seeked 之后等多久再抓 */
const CAPTURE_DELAY_MS = 40

const cache = new Map<string, string>()
const inflight = new Map<string, Promise<string | null>>()

/** 取帧位置的单位：`ratio` 是整段时长的比例（0–1），`seconds` 是视频里的绝对秒数。 */
export type ThumbnailSeekUnit = 'ratio' | 'seconds'

export interface ThumbnailFrameOptions {
  /**
   * 按素材自身宽高比建画布：竖屏素材得到竖向缩略图（整幅画面可见），
   * 而不是被 16:9 画布裁成中间一条。默认 false，保持卡片封面等旧调用方的 16:9 输出。
   */
  nativeAspect?: boolean
}

/**
 * 缩略图画布尺寸。默认输出 16:9（宽 320 → 高 180，和卡片封面一致）；
 * 开启 nativeAspect 时按素材比例出图：横屏宽为 width、高度随比例，
 * 竖屏高为 width、宽度随比例（1080×1920 → 180×320）。
 */
export function thumbnailCanvasSize(
  width: number,
  videoWidth: number,
  videoHeight: number,
  nativeAspect = false,
): { width: number; height: number } {
  if (!nativeAspect || videoWidth <= 0 || videoHeight <= 0) {
    return { width, height: Math.round((width * THUMB_HEIGHT) / DEFAULT_THUMBNAIL_WIDTH) }
  }
  const aspect = videoWidth / videoHeight
  if (aspect >= 1) return { width, height: Math.max(1, Math.round(width / aspect)) }
  return { width: Math.max(1, Math.round(width * aspect)), height: width }
}

/** 片库主卡会比普通卡片大得多，允许按需生成更宽的封面，同时守住内存上限。 */
export function normalizeThumbnailWidth(width: number = DEFAULT_THUMBNAIL_WIDTH): number {
  if (!Number.isFinite(width)) return DEFAULT_THUMBNAIL_WIDTH
  return Math.min(Math.max(Math.round(width), DEFAULT_THUMBNAIL_WIDTH), MAX_THUMBNAIL_WIDTH)
}

/**
 * 同一个视频可以按不同时间点取多张画面，所以缓存键带上取帧位置。
 * 单位也写进键里：比例 0.5 和 0.5 秒是两帧，不能互相命中。
 * 输出宽度同样写进键里：项目主卡需要比普通卡片更清晰的封面。
 */
function cacheKey(
  url: string,
  at: number,
  unit: ThumbnailSeekUnit,
  width: number = DEFAULT_THUMBNAIL_WIDTH,
  nativeAspect = false,
): string {
  return `${url}#${unit}:${at.toFixed(3)}@${normalizeThumbnailWidth(width)}${nativeAspect ? ':native' : ''}`
}

/**
 * 默认 0.1 比例的帧是卡片主图（封面、双图卡的两张图、编辑器素材缩略图），
 * 优先进场；同一视频补齐用的后续帧排在后面，避免一张卡的四帧挡住后面所有项目。
 */
export function isPrimaryThumbnail(at: number, unit: ThumbnailSeekUnit): boolean {
  return unit === 'ratio' && Number.isFinite(at) && Math.abs(at - 0.1) < 1e-9
}

export function cachedThumbnail(
  url: string,
  at = 0.1,
  unit: ThumbnailSeekUnit = 'ratio',
  width: number = DEFAULT_THUMBNAIL_WIDTH,
  options: ThumbnailFrameOptions = {},
): string | null {
  return cache.get(cacheKey(url, at, unit, width, Boolean(options.nativeAspect))) ?? null
}

function remember(key: string, data: string): void {
  cache.set(key, data)
  if (cache.size <= MAX_CACHE_ENTRIES) return
  const oldest = cache.keys().next().value
  if (oldest) cache.delete(oldest)
}

function drawFrame(
  video: HTMLVideoElement,
  width: number,
  nativeAspect = false,
): string | null {
  if (!video.videoWidth || !video.videoHeight) return null
  const size = thumbnailCanvasSize(width, video.videoWidth, video.videoHeight, nativeAspect)
  const canvas = document.createElement('canvas')
  canvas.width = size.width
  canvas.height = size.height
  const context = canvas.getContext('2d')
  if (!context) return null
  context.fillStyle = '#111713'
  context.fillRect(0, 0, canvas.width, canvas.height)
  // 铺满缩略图：竖屏素材从中间裁一条出来，不留黑边
  const scale = Math.max(canvas.width / video.videoWidth, canvas.height / video.videoHeight)
  const drawWidth = video.videoWidth * scale
  const drawHeight = video.videoHeight * scale
  context.drawImage(
    video,
    (canvas.width - drawWidth) / 2,
    (canvas.height - drawHeight) / 2,
    drawWidth,
    drawHeight,
  )
  try {
    return canvas.toDataURL('image/jpeg', 0.72)
  } catch {
    return null
  }
}

/**
 * 把取帧位置换算成视频里的秒数。
 * `ratio`：`at` 是整段时长的比例（0–1），默认 0.1 处；
 * `seconds`：`at` 是绝对秒数（例如 0.5 就是第 0.5 秒）。
 * 两种情况都留出 0.05 秒尾部余量，避免落在最后一帧之后截不到画面。
 */
export function thumbnailSeekSeconds(
  duration: number,
  at: number,
  unit: ThumbnailSeekUnit = 'ratio',
): number {
  if (!Number.isFinite(duration) || duration <= 0) return 0
  const end = Math.max(duration - 0.05, 0)
  const value = Number.isFinite(at) ? at : 0
  if (unit === 'seconds') return Math.min(Math.max(value, 0), end)
  const fraction = Math.min(Math.max(value, 0), 0.98)
  return Math.min(duration * fraction, end)
}

interface FrameRequest {
  key: string
  at: number
  unit: ThumbnailSeekUnit
  width: number
  nativeAspect: boolean
  resolve: (data: string | null) => void
}

type JobState = 'queued' | 'active' | 'done'

interface SourceJob {
  url: string
  requests: FrameRequest[]
  state: JobState
  /** 在普通队列里又收到主图请求时，把它提升到优先队列。 */
  urgent: boolean
}

const urgentQueue: SourceJob[] = []
const normalQueue: SourceJob[] = []
const jobsByUrl = new Map<string, SourceJob>()
let activeJobs = 0

function enqueueRequest(job: SourceJob): void {
  if (job.state === 'done') return
  if (job.state === 'active') {
    // 正在解码的同一视频直接复用，等当前帧完成后再处理这一帧。
    return
  }
  if (job.urgent) {
    const normalIndex = normalQueue.indexOf(job)
    if (normalIndex >= 0) normalQueue.splice(normalIndex, 1)
    if (!urgentQueue.includes(job)) urgentQueue.push(job)
  } else if (!urgentQueue.includes(job) && !normalQueue.includes(job)) {
    normalQueue.push(job)
  }
}

function pumpQueue(): void {
  while (activeJobs < MAX_THUMBNAIL_CONCURRENCY) {
    const next = urgentQueue.shift() ?? normalQueue.shift()
    if (!next) return
    if (next.state !== 'queued') continue
    next.state = 'active'
    activeJobs += 1
    void runJob(next)
  }
}

/**
 * 一个视频只创建一个隐藏的 <video>，按目标时间从前往后依次 seek、取帧，
 * 所有等着同一素材的调用方共用它。
 *
 * 以前每个时间点、每种宽度都各自建一个 <video> 并把 src 删掉重载：
 * 首页一个项目就会同时发起一二十个 Range 请求，浏览器不停中断旧请求
 * （控制台的 net::ERR_ABORTED），27MB 的素材也被重复解码七八次。
 */
async function runJob(job: SourceJob): Promise<void> {
  const video = document.createElement('video')
  video.muted = true
  video.playsInline = true
  video.preload = 'metadata'

  const failRemaining = (): void => {
    while (job.requests.length) {
      const request = job.requests.shift() as FrameRequest
      inflight.delete(request.key)
      request.resolve(null)
    }
  }

  try {
    const ready = await loadMetadata(video, job.url)
    if (!ready) {
      failRemaining()
      return
    }
    while (job.requests.length) {
      const duration = Number.isFinite(video.duration) ? video.duration : 0
      job.requests.sort(
        (left, right) =>
          thumbnailSeekSeconds(duration, left.at, left.unit) -
          thumbnailSeekSeconds(duration, right.at, right.unit),
      )
      const request = job.requests.shift() as FrameRequest
      let data: string | null = null
      try {
        data = await extractFrame(
          video,
          request.at,
          request.unit,
          request.width,
          request.nativeAspect,
        )
      } catch {
        data = null
      }
      if (data) remember(request.key, data)
      inflight.delete(request.key)
      request.resolve(data)
    }
  } catch {
    failRemaining()
  } finally {
    job.state = 'done'
    if (jobsByUrl.get(job.url) === job) jobsByUrl.delete(job.url)
    releaseVideo(video)
    activeJobs -= 1
    pumpQueue()
  }
}

function loadMetadata(video: HTMLVideoElement, url: string): Promise<boolean> {
  return new Promise((resolve) => {
    let settled = false
    let timer = 0
    const finish = (ok: boolean): void => {
      if (settled) return
      settled = true
      window.clearTimeout(timer)
      video.removeEventListener('loadedmetadata', onLoaded)
      video.removeEventListener('error', onError)
      resolve(ok)
    }
    const onLoaded = (): void => finish(true)
    const onError = (): void => finish(false)
    timer = window.setTimeout(() => finish(false), METADATA_TIMEOUT_MS)
    video.addEventListener('loadedmetadata', onLoaded)
    video.addEventListener('error', onError)
    video.src = url
  })
}

function extractFrame(
  video: HTMLVideoElement,
  at: number,
  unit: ThumbnailSeekUnit,
  width: number,
  nativeAspect: boolean,
): Promise<string | null> {
  return new Promise((resolve) => {
    let settled = false
    let timeout = 0
    let captureTimer = 0
    let frameCallback = 0

    const cleanup = (): void => {
      window.clearTimeout(timeout)
      window.clearTimeout(captureTimer)
      video.removeEventListener('seeked', onSeeked)
      if (
        frameCallback &&
        typeof video.cancelVideoFrameCallback === 'function'
      ) {
        video.cancelVideoFrameCallback(frameCallback)
      }
    }

    const finish = (data: string | null): void => {
      if (settled) return
      settled = true
      cleanup()
      resolve(data)
    }

    const captureWhenPainted = (): void => {
      if (settled) return
      const draw = (): void => finish(drawFrame(video, width, nativeAspect))
      if (typeof video.requestVideoFrameCallback === 'function') {
        frameCallback = video.requestVideoFrameCallback(draw)
        captureTimer = window.setTimeout(draw, CAPTURE_FALLBACK_MS)
        return
      }
      captureTimer = window.setTimeout(draw, CAPTURE_DELAY_MS)
    }

    const target = thumbnailSeekSeconds(video.duration, at, unit)
    // 取片头（第 0 秒）时 currentTime 本来就是 0，浏览器不会真的去 seek；
    // 而后挪 1 毫秒强制走一次 seek，等 seeked 之后的画面才是解码好的那一帧。
    const desired = target > 0 ? target : 0.001

    const onSeeked = (): void => {
      if (video.readyState < 2) return
      if (Math.abs(video.currentTime - target) < 0.06) captureWhenPainted()
    }

    timeout = window.setTimeout(() => finish(null), FRAME_TIMEOUT_MS)
    // 同一视频的多帧复用一个元素时，不同时间点可能落到同一个目标秒数
    // （例如片尾附近的多个请求都被夹到 duration-0.05）。此时不会触发
    // seeked，直接抓当前已解码画面，避免白等 6 秒超时。
    if (Math.abs(video.currentTime - desired) < 1e-3 && video.readyState >= 2) {
      captureWhenPainted()
      return
    }
    video.addEventListener('seeked', onSeeked)
    try {
      video.currentTime = desired
    } catch {
      finish(null)
    }
  })
}

function releaseVideo(video: HTMLVideoElement): void {
  try {
    video.pause()
    video.removeAttribute('src')
    video.load()
  } catch {
    // 元素已不可用时忽略清理异常
  }
}

/**
 * Generate (or reuse) a JPEG poster for a media file. Rendering happens on a
 * detached video so the asset pool and timeline clips can share one image
 * without mounting one <video> per asset.
 *
 * `at` 默认按整段时长的比例（0–1）理解，不传就是原来 0.1 处的默认帧；
 * 传 `unit = 'seconds'` 时 `at` 是视频里的绝对秒数（例如 0 / 0.5 / 1）。
 * `width` 默认 320，项目主卡可传入更大的宽度，上限 960。
 */
export function loadThumbnail(
  url: string,
  at = 0.1,
  unit: ThumbnailSeekUnit = 'ratio',
  width: number = DEFAULT_THUMBNAIL_WIDTH,
  options: ThumbnailFrameOptions = {},
): Promise<string | null> {
  if (!url) return Promise.resolve(null)
  const normalizedWidth = normalizeThumbnailWidth(width)
  const nativeAspect = Boolean(options.nativeAspect)
  const key = cacheKey(url, at, unit, normalizedWidth, nativeAspect)
  const hit = cache.get(key)
  if (hit) return Promise.resolve(hit)
  const pending = inflight.get(key)
  if (pending) return pending

  const job = new Promise<string | null>((resolve) => {
    let existing = jobsByUrl.get(url)
    if (!existing || existing.state === 'done') {
      existing = { url, requests: [], state: 'queued', urgent: false }
      jobsByUrl.set(url, existing)
    }
    const request: FrameRequest = {
      key,
      at,
      unit,
      width: normalizedWidth,
      nativeAspect,
      resolve,
    }
    existing.requests.push(request)
    if (isPrimaryThumbnail(at, unit)) existing.urgent = true
    enqueueRequest(existing)
    pumpQueue()
  })

  inflight.set(key, job)
  return job
}
