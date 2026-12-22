export const DEFAULT_THUMBNAIL_WIDTH = 320
const THUMB_HEIGHT = 180
const MAX_THUMBNAIL_WIDTH = 960
const MAX_CACHE_ENTRIES = 360
/**
 * 同时在解码的视频数。
 *
 * 取帧要等浏览器读元数据、seek、解码并呈现一帧，单帧通常要几百毫秒。
 * 以前所有调用挂在同一根 Promise 链上，一墙二三十张图只能一张一张排队；
 * 实测 6 路比 4 路收尾更快、比 8 路更稳，既能把等待重叠起来，
 * 也不会一次开几十个解码器拖慢页面。
 */
export const MAX_THUMBNAIL_CONCURRENCY = 6
const THUMB_TIMEOUT_MS = 12_000
/** seeked 之后等画面真正呈现的兜底时限（requestVideoFrameCallback 没回来时用） */
const CAPTURE_FALLBACK_MS = 250
/** 浏览器没有 requestVideoFrameCallback 时，seeked 之后等多久再抓 */
const CAPTURE_DELAY_MS = 40

const cache = new Map<string, string>()
const inflight = new Map<string, Promise<string | null>>()

interface PendingThumbnail {
  start: () => void
}

const urgentQueue: PendingThumbnail[] = []
const normalQueue: PendingThumbnail[] = []
let activeJobs = 0

/**
 * 默认 0.1 比例的帧是卡片主图（封面、双图卡的两张图、编辑器素材缩略图），
 * 优先进场；同一视频补齐用的后续帧排在后面，避免一张卡的四帧挡住后面所有项目。
 */
export function isPrimaryThumbnail(at: number, unit: ThumbnailSeekUnit): boolean {
  return unit === 'ratio' && Number.isFinite(at) && Math.abs(at - 0.1) < 1e-9
}

function pumpQueue(): void {
  while (activeJobs < MAX_THUMBNAIL_CONCURRENCY) {
    const next = urgentQueue.shift() ?? normalQueue.shift()
    if (!next) return
    activeJobs += 1
    next.start()
  }
}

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

function generate(
  url: string,
  at: number,
  unit: ThumbnailSeekUnit,
  width: number,
  nativeAspect = false,
): Promise<string | null> {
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

    const capture = (): void => {
      finish(drawFrame(video, width, nativeAspect))
    }

    let captureQueued = false

    /**
     * seeked 只说明 currentTime 到位了，不保证这一帧已经画进 video 元素：连着从同一段
     * 视频取很多帧时，在 seeked 里立刻 drawImage 偶尔会抓出一张只有底色的空片。
     * 所以优先等浏览器报告「这一帧已经呈现」（requestVideoFrameCallback）再抓；
     * 没有这个 API 的浏览器退成等一小会儿；再挂一个兜底定时器，防止回调迟迟不来。
     */
    const captureWhenPainted = (): void => {
      if (captureQueued || settled) return
      captureQueued = true
      const draw = (): void => capture()
      if (typeof video.requestVideoFrameCallback === 'function') {
        video.requestVideoFrameCallback(draw)
        window.setTimeout(draw, CAPTURE_FALLBACK_MS)
        return
      }
      window.setTimeout(draw, CAPTURE_DELAY_MS)
    }

    const seekToSample = (): void => {
      const target = thumbnailSeekSeconds(video.duration, at, unit)
      // 取片头（第 0 秒）时 currentTime 本来就是 0，浏览器不会真的去 seek；
      // 而 loadeddata 阶段首帧还没解码进画面，drawImage 出来是一整张黑。
      // 往后挪 1 毫秒强制走一次 seek，等 seeked 之后的画面才是解码好的那一帧。
      video.currentTime = target > 0 ? target : 0.001
    }

    const captureIfSeeked = (): void => {
      if (video.readyState < 2) return
      const target = thumbnailSeekSeconds(video.duration, at, unit)
      if (Math.abs(video.currentTime - target) < 0.06) captureWhenPainted()
    }

    timer = window.setTimeout(() => finish(null), THUMB_TIMEOUT_MS)
    video.addEventListener('loadedmetadata', seekToSample, { once: true })
    // 不用 once：万一浏览器先来一次别的 seeked，还等得到落在目标时间点上的那次
    video.addEventListener('seeked', captureIfSeeked)
    video.addEventListener('error', () => finish(null), { once: true })
    video.src = url
    video.load()
  })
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
    const start = (): void => {
      void Promise.resolve()
        .then(() => generate(url, at, unit, normalizedWidth, nativeAspect))
        .then((data) => {
          if (data) remember(key, data)
          resolve(data)
        })
        .catch(() => resolve(null))
        .finally(() => {
          inflight.delete(key)
          activeJobs -= 1
          pumpQueue()
        })
    }

    const entry: PendingThumbnail = { start }
    if (isPrimaryThumbnail(at, unit)) urgentQueue.push(entry)
    else normalQueue.push(entry)
    pumpQueue()
  })

  inflight.set(key, job)
  return job
}
