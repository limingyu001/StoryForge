<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { AudioEnvelopePoint } from '../audioEnvelope'

interface PeakEntry {
  durationMs: number
  peaks: number[]
}

const props = defineProps<{
  projectId: string
  assetId: string
  sourceInMs: number
  sourceOutMs: number
  assetDurationMs: number
  widthPx: number
  heightPx?: number
  color?: string
  envelope?: AudioEnvelopePoint[] | null
  envelopeDurationMs?: number
}>()

const cache = new Map<string, PeakEntry>()
const CACHE_LIMIT = 24
const canvasRef = ref<HTMLCanvasElement | null>(null)
let loadToken = 0
let redrawTimer: ReturnType<typeof setTimeout> | null = null

function trimCache() {
  while (cache.size > CACHE_LIMIT) {
    const first = cache.keys().next().value
    if (first === undefined) break
    cache.delete(first)
  }
}

async function loadPeaks(): Promise<PeakEntry | null> {
  const key = `${props.projectId}:${props.assetId}`
  const hit = cache.get(key)
  if (hit) {
    cache.delete(key)
    cache.set(key, hit)
    return hit
  }
  try {
    const res = await fetch(
      `/api/projects/${encodeURIComponent(props.projectId)}/assets/${encodeURIComponent(props.assetId)}/waveform?points=800`,
    )
    if (!res.ok) return null
    const data = await res.json()
    const peaks = Array.isArray(data.peaks) ? data.peaks.map((v: unknown) => Number(v) || 0) : []
    const entry: PeakEntry = {
      durationMs: Number(data.duration_ms) || props.assetDurationMs || 1,
      peaks,
    }
    if (peaks.length) {
      cache.set(key, entry)
      trimCache()
    }
    return entry
  } catch {
    return null
  }
}

function drawEnvelope(ctx: CanvasRenderingContext2D, canvas: HTMLCanvasElement, dpr: number) {
  const envelope = props.envelope
  const durationMs = props.envelopeDurationMs ?? 0
  if (!envelope || envelope.length < 2 || !(durationMs > 0)) return
  const ordered = [...envelope].sort((left, right) => left.at_ms - right.at_ms)
  const top = 2 * dpr
  const bottom = canvas.height - 2 * dpr
  const span = Math.max(1, bottom - top)
  const positions = ordered.map((point) => {
    const timeRatio = Math.max(0, Math.min(1, point.at_ms / durationMs))
    const gainRatio = Math.max(0, Math.min(1, -point.gain_db / 60))
    return {
      x: timeRatio * canvas.width,
      y: top + gainRatio * span,
    }
  })
  ctx.save()
  ctx.strokeStyle = '#ffd166'
  ctx.fillStyle = '#ffd166'
  ctx.lineWidth = 1.5 * dpr
  ctx.lineJoin = 'round'
  ctx.lineCap = 'round'
  ctx.beginPath()
  positions.forEach((position, index) => {
    if (index === 0) ctx.moveTo(position.x, position.y)
    else ctx.lineTo(position.x, position.y)
  })
  ctx.stroke()
  const radius = 2 * dpr
  for (const position of positions) {
    ctx.beginPath()
    ctx.arc(position.x, position.y, radius, 0, Math.PI * 2)
    ctx.fill()
  }
  ctx.restore()
}

function draw(entry: PeakEntry | null) {
  const canvas = canvasRef.value
  if (!canvas) return
  const cssW = Math.max(20, Math.min(1400, Math.round(props.widthPx || 100)))
  const cssH = props.heightPx || 34
  const dpr = Math.min(2, typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1)
  canvas.width = Math.round(cssW * dpr)
  canvas.height = Math.round(cssH * dpr)
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.clearRect(0, 0, canvas.width, canvas.height)
  if (!entry || !entry.peaks.length) {
    ctx.strokeStyle = 'rgba(255,255,255,0.22)'
    ctx.lineWidth = Math.max(1, dpr)
    ctx.beginPath()
    ctx.moveTo(0, canvas.height / 2)
    ctx.lineTo(canvas.width, canvas.height / 2)
    ctx.stroke()
    return
  }
  const totalMs = Math.max(1, entry.durationMs)
  const startRatio = Math.max(0, Math.min(1, props.sourceInMs / totalMs))
  const endRatio = Math.max(startRatio + 0.0001, Math.min(1, props.sourceOutMs / totalMs))
  const startIdx = startRatio * entry.peaks.length
  const span = Math.max(1, (endRatio - startRatio) * entry.peaks.length)
  const bars = Math.max(8, Math.floor(cssW / 3))
  const mid = canvas.height / 2
  const barW = canvas.width / bars
  ctx.fillStyle = props.color || 'rgba(214, 244, 224, 0.82)'
  for (let i = 0; i < bars; i++) {
    const from = Math.floor(startIdx + (i / bars) * span)
    const to = Math.max(from + 1, Math.floor(startIdx + ((i + 1) / bars) * span))
    let peak = 0
    for (let j = from; j < to && j < entry.peaks.length; j++) {
      const v = entry.peaks[j] || 0
      if (v > peak) peak = v
    }
    const h = Math.max(1, peak * canvas.height * 0.86)
    ctx.fillRect(i * barW, mid - h / 2, Math.max(1, barW * 0.62), h)
  }
  drawEnvelope(ctx, canvas, dpr)
}

async function refresh() {
  const token = ++loadToken
  const entry = await loadPeaks()
  if (token === loadToken) draw(entry)
}

watch(
  () => [
    props.assetId,
    props.sourceInMs,
    props.sourceOutMs,
    props.widthPx,
    props.projectId,
    props.color,
    props.envelope,
    props.envelopeDurationMs,
  ],
  () => {
    if (redrawTimer) clearTimeout(redrawTimer)
    redrawTimer = setTimeout(() => {
      void refresh()
    }, 30)
  },
)

onMounted(() => {
  void refresh()
})

onBeforeUnmount(() => {
  if (redrawTimer) clearTimeout(redrawTimer)
  loadToken += 1
})
</script>

<template>
  <canvas ref="canvasRef" class="waveform-canvas" :style="{ height: (heightPx || 34) + 'px' }"></canvas>
</template>

<style scoped>
.waveform-canvas {
  display: block;
  width: 100%;
  pointer-events: none;
}
</style>
