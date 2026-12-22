import { createSSRApp, defineComponent, h, type Component } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import RecordingBar from '@/components/editor/RecordingBar.vue'
import TimelineToolbar from '@/components/editor/shell/TimelineToolbar.vue'
import {
  buildDefaultRecordingName,
  computeWaveformBars,
  formatRecordingSavedMessage,
} from '@/composables/useRecordingSession'
import { useEditingStore } from '@/stores/editing'
import type {
  EditingAsset,
  EditingClipItem,
  EditingProject,
  EditingSequence,
  EditingTrack,
} from '@/types/editing'

const mocks = vi.hoisted(() => ({
  uploadRecording: vi.fn(),
  getEditingProject: vi.fn(),
  executeTransaction: vi.fn(),
}))

vi.mock('@/api/editing', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/editing')>()
  return {
    ...actual,
    uploadRecording: mocks.uploadRecording,
    getEditingProject: mocks.getEditingProject,
    executeTransaction: mocks.executeTransaction,
  }
})

async function render(
  component: Component,
  props: Record<string, unknown> = {},
): Promise<string> {
  const app = createSSRApp(
    defineComponent({ setup: () => () => h(component, props) }),
  )
  const pinia = createPinia()
  app.use(pinia)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  setActivePinia(pinia)
  return renderToString(app)
}

describe('RecordingBar', () => {
  it('stays hidden while idle so the toolbar record button is the only entry', async () => {
    const html = await render(RecordingBar, {
      phase: 'idle',
      latencyMs: 0,
      latencyCalibrated: false,
    })
    expect(html).not.toContain('recording-bar')
    expect(html).not.toContain('开始录音')
    expect(html).not.toContain('延迟补偿')
    expect(html).not.toContain('校准')
  })

  it('does not render calibration controls even when a stale calibrating flag is set', async () => {
    const html = await render(RecordingBar, {
      phase: 'idle',
      calibrating: true,
    })
    expect(html).not.toContain('校准')
    expect(html).not.toContain('recording-bar')
  })

  it('renders the requesting-permission state with disabled controls', async () => {
    const html = await render(RecordingBar, { phase: 'requesting' })
    expect(html).toContain('正在请求麦克风权限…')
    expect(html).toMatch(/disabled/)
  })

  it('renders the recording state with timer, level, waveform and controls', async () => {
    const html = await render(RecordingBar, {
      phase: 'recording',
      elapsedMs: 4200,
      level: 0.5,
      peaks: [0.1, 0.9],
      monitorMuted: true,
    })
    expect(html).toContain('录音中')
    expect(html).toContain('00:04')
    expect(html).toContain('静音原声')
    expect(html).toContain('width:50%')
    expect(html).toContain('<canvas')
    expect(html).toContain('暂停')
    expect(html).toContain('停止')
    expect(html).toContain('取消')
    expect(html).not.toContain('监听原声请戴耳机防回声')
  })

  it('renders the paused state with resume and the monitor warning', async () => {
    const html = await render(RecordingBar, {
      phase: 'paused',
      elapsedMs: 4200,
      monitorMuted: false,
    })
    expect(html).toContain('已暂停')
    expect(html).toContain('继续')
    expect(html).toContain('监听原声请戴耳机防回声')
  })

  it('renders the preview state with waveform, audio, name and actions', async () => {
    const html = await render(RecordingBar, {
      phase: 'preview',
      name: '访谈',
      take: {
        durationMs: 4200,
        peaks: [0.2, 0.8, 0.4],
        previewUrl: 'blob:test-preview',
      },
      latencyMs: 120,
    })
    expect(html).toContain('<audio')
    expect(html).toContain('controls')
    expect(html).toContain('blob:test-preview')
    expect(html).toContain('保存并落轨')
    expect(html).toContain('重录')
    expect(html).toContain('取消')
    expect(html).toContain('时长 00:04')
    expect(html).not.toContain('录音名称不能为空')
  })

  it('disables saving when the name is empty', async () => {
    const html = await render(RecordingBar, {
      phase: 'preview',
      name: '   ',
      take: { durationMs: 1000, peaks: [], previewUrl: 'blob:x' },
    })
    expect(html).toContain('录音名称不能为空')
    expect(html).toMatch(
      /class="recording-btn recording-btn--primary"[^>]*disabled/,
    )
  })

  it('shows saving progress and disables preview actions', async () => {
    const html = await render(RecordingBar, {
      phase: 'saving',
      name: '访谈',
      take: { durationMs: 1000, peaks: [], previewUrl: 'blob:x' },
    })
    expect(html).toContain('正在保存…')
    expect(html).toMatch(
      /class="recording-btn"[^>]*disabled[^>]*>\s*重录/,
    )
  })

  it('renders the inline error message while a take is being previewed', async () => {
    const html = await render(RecordingBar, {
      phase: 'preview',
      name: '访谈',
      take: { durationMs: 1000, peaks: [], previewUrl: 'blob:x' },
      errorMessage: '未获得麦克风权限，请在浏览器地址栏的站点设置中允许麦克风后重试。',
    })
    expect(html).toContain('role="alert"')
    expect(html).toContain('未获得麦克风权限')
  })
})

describe('TimelineToolbar recording button', () => {
  const props = {
    disabled: false,
    canSplit: false,
    canDelete: false,
    hasGroup: false,
    selectedCount: 0,
    zoomDisabled: false,
    checking: false,
    playheadMs: 0,
    pxPerSecond: 60,
    fps: 30,
    rippleMode: 'lift',
    rippleScope: 'linked',
  }

  it('exposes a record button in the add group', async () => {
    const html = await render(TimelineToolbar, props)
    expect(html).toContain('aria-label="录音"')
    expect(html).not.toMatch(/class="tl-btn tl-btn--record"[^>]*disabled/)
  })

  it('disables the record button while recording', async () => {
    const html = await render(TimelineToolbar, { ...props, recording: true })
    expect(html).toMatch(/class="tl-btn tl-btn--record"[^>]*disabled/)
  })
})

describe('recording session helpers', () => {
  it('builds the default recording name from local time', () => {
    const date = new Date(2026, 11, 21, 9, 5, 7)
    expect(buildDefaultRecordingName(date)).toBe('录音-20261221-090507')
  })

  it('formats the landing success message with track and duration', () => {
    expect(formatRecordingSavedMessage('A1', 4200)).toBe(
      '录音已放到 A1（4.2 秒）',
    )
    expect(formatRecordingSavedMessage('', 1000)).toBe(
      '录音已放到 音频轨（1.0 秒）',
    )
  })

  it('maps peaks to rolling and full waveform bars', () => {
    expect(computeWaveformBars([], 4, true)).toEqual([0, 0, 0, 0])
    expect(computeWaveformBars([0, 0.5, 1], 3, true)).toEqual([0, 0.5, 1])
    expect(computeWaveformBars([1, 0, 0, 1], 2, false)).toEqual([1, 1])
    expect(computeWaveformBars([0.2, 0.6, 0.4], 2, true)).toEqual([0.6, 0.4])
  })
})

function emptyTrack(
  id: string,
  name: string,
  type: EditingTrack['type'],
  index: number,
  items: EditingClipItem[] = [],
): EditingTrack {
  return {
    id,
    type,
    name,
    index,
    state: { locked: false, muted: false, solo: false, hidden: false },
    items,
  }
}

function clipItem(
  id: string,
  assetId: string,
  startMs: number,
  durationMs: number,
  name: string | null = null,
): EditingClipItem {
  return {
    id,
    kind: 'clip',
    name,
    timeline_start_ms: startMs,
    timeline_end_ms: startMs + durationMs,
    duration_ms: durationMs,
    speed: 1,
    enabled: true,
    shot_id: null,
    beat_id: null,
    linked_group_id: null,
    effects: [],
    transform: {
      x: 0,
      y: 0,
      scale: 1,
      rotation: 0,
      opacity: 1,
      anchor: 'center',
      keyframes: {},
    },
    source: { asset_id: assetId, in_ms: 0, out_ms: durationMs },
    blend_mode: 'normal',
    speed_curve: null,
    fade_in_ms: 0,
    fade_out_ms: 0,
    audio_envelope: null,
  }
}

function audioAsset(id: string, mediaId: string, name: string): EditingAsset {
  return {
    id,
    type: 'audio',
    name,
    media_id: mediaId,
    size_bytes: 1024,
    duration_ms: 4200,
    width: null,
    height: null,
    fps: null,
    has_audio: true,
    availability: 'online',
    analysis_status: 'ready',
    tags: [],
    rating: null,
  }
}

function makeSequence(
  revision: number,
  tracks: EditingTrack[],
): EditingSequence {
  return {
    id: 'seq-1',
    name: '主序列',
    revision,
    locked: false,
    duration_ms: 10000,
    storyboard_ref: null,
    format: {
      fps: 30,
      width: 1920,
      height: 1080,
      sample_rate: 48000,
      color_space: 'sRGB',
    },
    tracks,
    transitions: [],
    linked_groups: [],
    markers: [],
  }
}

function makeProject(overrides: Partial<EditingProject> = {}): EditingProject {
  return {
    schema_version: '1',
    project_id: 'p1',
    project_name: '录音测试',
    revision: 11,
    recovered_from: null,
    settings: {
      default_fps: 30,
      default_resolution: { width: 1920, height: 1080 },
      audio_sample_rate: 48000,
      color_space: 'sRGB',
      language: 'zh',
      frame_snap: false,
    },
    assets: [],
    fonts: [],
    sequences: [makeSequence(10, [emptyTrack('track-a1', 'A1', 'audio', 0)])],
    storyboards: [],
    text_styles: [],
    transcripts: [],
    warnings: [],
    ...overrides,
  }
}

describe('editing store landRecording', () => {
  beforeEach(() => {
    mocks.uploadRecording.mockReset()
    mocks.getEditingProject.mockReset()
    mocks.executeTransaction.mockReset()
    setActivePinia(createPinia())
    // Node tests have no DOM window; the store schedules workspace saves via
    // window timers after a successful mutation. Keep that callback inert.
    vi.stubGlobal('window', {
      setTimeout: () => 0,
      clearTimeout: () => undefined,
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('uploads once, syncs the asset and lands it with the required transaction shape', async () => {
    const serverDurationMs = 4200
    const uploaded = {
      media_id: 'media-rec-1',
      file_name: '访谈.wav',
      name: '访谈',
      duration_ms: serverDurationMs,
      size_bytes: 1024,
      sample_rate: 48000,
      channels: 1,
    }
    const asset = audioAsset('asset-rec-1', 'media-rec-1', '访谈')
    const syncedProject = makeProject({
      revision: 12,
      assets: [asset],
      sequences: [makeSequence(9, [emptyTrack('track-a1', 'A1', 'audio', 0)])],
    })
    const newItem = clipItem('item-rec-1', 'asset-rec-1', 5980, serverDurationMs, '访谈')
    const responseSequence = makeSequence(12, [
      emptyTrack('track-a1', 'A1', 'audio', 0),
      emptyTrack('track-a2', 'A2', 'audio', 1, [newItem]),
    ])
    mocks.uploadRecording.mockResolvedValue(uploaded)
    mocks.getEditingProject.mockResolvedValue(syncedProject)
    mocks.executeTransaction.mockResolvedValue({
      revision: 12,
      sequence: responseSequence,
      created_items: [newItem],
      updated_items: [],
      deleted_item_ids: [],
      warnings: [],
      dry_run: false,
      valid: true,
      issues: [],
      idempotent_replay: false,
    })

    const store = useEditingStore()
    store.projectId = 'p1'
    store.project = makeProject()

    const blob = new Blob(['wav'], { type: 'audio/wav' })
    const result = await store.landRecording({
      blob,
      name: '访谈',
      durationMs: 4200,
      timelineStartMs: 5980.4,
      takeId: 'take-1',
    })

    expect(mocks.uploadRecording).toHaveBeenCalledTimes(1)
    const [uploadProjectId, uploadBlob, uploadOptions] =
      mocks.uploadRecording.mock.calls[0]
    expect(uploadProjectId).toBe('p1')
    expect(uploadBlob).toBe(blob)
    expect(uploadOptions).toEqual({ name: '访谈', durationMs: 4200 })

    expect(mocks.executeTransaction).toHaveBeenCalledTimes(1)
    const [txProjectId, body] = mocks.executeTransaction.mock.calls[0]
    expect(txProjectId).toBe('p1')
    expect(body.sequence_id).toBe('seq-1')
    // Must be the sequence revision (9), not the document revision (12):
    // adding the recording asset only bumps the document-level revision.
    expect(body.expected_revision).toBe(9)
    expect(body.idempotency_key).toBe('recording:take-1')
    expect(body.operations).toEqual([
      {
        op: 'add_item',
        payload: {
          kind: 'clip',
          asset_id: 'asset-rec-1',
          track_id: null,
          timeline_start_ms: 5980,
          source_in_ms: 0,
          source_out_ms: serverDurationMs,
          link_audio: false,
          name: '访谈',
        },
      },
    ])
    expect(result).toEqual({
      assetId: 'asset-rec-1',
      itemId: 'item-rec-1',
      trackName: 'A2',
      durationMs: serverDurationMs,
      createdTrack: true,
    })
    expect(store.selectedItemId).toBe('item-rec-1')
    expect(store.recordingLocked).toBe(false)
  })

  it('reuses the uploaded media and idempotency key when retrying the same take', async () => {
    const uploaded = {
      media_id: 'media-rec-2',
      file_name: '重试.wav',
      name: '重试',
      duration_ms: 2400,
      size_bytes: 512,
      sample_rate: 48000,
      channels: 1,
    }
    const asset = audioAsset('asset-rec-2', 'media-rec-2', '重试')
    const syncedProject = makeProject({ revision: 14, assets: [asset] })
    const newItem = clipItem('item-rec-2', 'asset-rec-2', 1000, 2400, '重试')
    const responseSequence = makeSequence(14, [
      emptyTrack('track-a1', 'A1', 'audio', 0, [newItem]),
    ])
    mocks.uploadRecording.mockResolvedValue(uploaded)
    mocks.getEditingProject.mockResolvedValue(syncedProject)
    mocks.executeTransaction
      .mockRejectedValueOnce(new Error('临时失败'))
      .mockResolvedValueOnce({
        revision: 14,
        sequence: responseSequence,
        created_items: [newItem],
        updated_items: [],
        deleted_item_ids: [],
        warnings: [],
        dry_run: false,
        valid: true,
        issues: [],
        idempotent_replay: false,
      })

    const store = useEditingStore()
    store.projectId = 'p1'
    store.project = makeProject()

    const payload = {
      blob: new Blob(['wav'], { type: 'audio/wav' }),
      name: '重试',
      durationMs: 2400,
      timelineStartMs: 1000,
      takeId: 'take-retry',
    }
    const first = await store.landRecording(payload)
    expect(first).toBeNull()
    expect(store.error).toContain('临时失败')
    expect(store.saving).toBe(false)

    const second = await store.landRecording(payload)
    expect(second).not.toBeNull()
    expect(second?.itemId).toBe('item-rec-2')
    expect(mocks.uploadRecording).toHaveBeenCalledTimes(1)
    expect(mocks.executeTransaction).toHaveBeenCalledTimes(2)
    for (const call of mocks.executeTransaction.mock.calls) {
      expect(call[1].idempotency_key).toBe('recording:take-retry')
      expect(call[1].operations[0].payload.source_out_ms).toBe(2400)
      expect(call[1].operations[0].payload.track_id).toBeNull()
    }
  })
})
