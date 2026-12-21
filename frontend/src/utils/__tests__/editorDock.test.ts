import { describe, expect, it } from 'vitest'

import {
  ASSET_SUB_TABS,
  LEFT_CATEGORIES,
  RIGHT_DOCK_DEFAULT_RATIO,
  RIGHT_DOCK_MAX_RATIO,
  RIGHT_DOCK_MIN_RATIO,
  canApplyTransition,
  clampDockRatio,
  cutTargetForSelection,
  nextItemOnTrack,
  subtitleItemsForTracks,
  transitionDurationLabel,
  transitionEntriesForTrack,
} from '@/utils/editorDock'
import type {
  EditingClipItem,
  EditingSequence,
  EditingTextItem,
  EditingTrack,
  TransitionCatalogEntry,
} from '@/types/editing'

function clip(id: string, start: number, end: number): EditingClipItem {
  return {
    id,
    kind: 'clip',
    enabled: true,
    name: id,
    timeline_start_ms: start,
    timeline_end_ms: end,
    duration_ms: end - start,
    source: { asset_id: 'a1', in_ms: 0, out_ms: end - start },
    speed: 1,
  } as unknown as EditingClipItem
}

function text(id: string, start: number, end: number): EditingTextItem {
  return {
    id,
    kind: 'text',
    enabled: true,
    timeline_start_ms: start,
    timeline_end_ms: end,
    duration_ms: end - start,
    text: { content: id, role: 'subtitle', style_id: null, text_style: null },
  } as unknown as EditingTextItem
}

function track(id: string, type: EditingTrack['type'], items: EditingTrack['items']): EditingTrack {
  return {
    id,
    type,
    name: id,
    index: 0,
    state: { locked: false, muted: false, solo: false, hidden: false },
    items,
  }
}

const dissolve: TransitionCatalogEntry = {
  type: 'cross_dissolve',
  label: '叠化',
  track_types: ['video', 'overlay'],
  renderer: { kind: 'dissolve' },
  default_duration_ms: 400,
  min_duration_ms: 200,
  max_duration_ms: 1200,
  default_alignment: 'center',
  alignments: ['center', 'start', 'end'],
  params: [],
}

const audioFade: TransitionCatalogEntry = {
  ...dissolve,
  type: 'audio_crossfade',
  label: '音频交叉淡化',
  track_types: ['audio'],
}

describe('left dock categories', () => {
  it('offers the three top-level categories in a stable order', () => {
    expect(LEFT_CATEGORIES.map((entry) => entry.key)).toEqual([
      'assets',
      'subtitle',
      'transition',
    ])
  })

  it('keeps the asset sub tabs so no existing panel disappears', () => {
    expect(ASSET_SUB_TABS.map((entry) => entry.key)).toEqual([
      'assets',
      'library',
      'storyboard',
      'transcript',
    ])
  })
})

describe('right dock ratio', () => {
  it('clamps out-of-range and invalid values', () => {
    expect(clampDockRatio(0.1)).toBe(RIGHT_DOCK_MIN_RATIO)
    expect(clampDockRatio(0.99)).toBe(RIGHT_DOCK_MAX_RATIO)
    expect(clampDockRatio('abc')).toBe(RIGHT_DOCK_DEFAULT_RATIO)
    expect(clampDockRatio(0.5)).toBe(0.5)
  })

  it('rounds to three decimals so repeated drags stay stable', () => {
    expect(clampDockRatio(0.456789)).toBe(0.457)
  })
})

describe('transition catalog grouping', () => {
  it('filters by track type and falls back to everything without one', () => {
    const all = [dissolve, audioFade]
    expect(transitionEntriesForTrack(all, 'video').map((e) => e.type)).toEqual(['cross_dissolve'])
    expect(transitionEntriesForTrack(all, 'audio').map((e) => e.type)).toEqual(['audio_crossfade'])
    expect(transitionEntriesForTrack(all, null)).toHaveLength(2)
  })

  it('formats a duration range in seconds', () => {
    expect(transitionDurationLabel(dissolve)).toBe('0.2s–1.2s')
    expect(transitionDurationLabel({ min_duration_ms: 300, max_duration_ms: 300 })).toBe('0.3s')
  })
})

describe('cut target detection', () => {
  const tracks = [track('v1', 'video', [clip('c1', 0, 1000), clip('c2', 1000, 2000)])]

  it('finds the next item that starts at or after the selected end', () => {
    const next = nextItemOnTrack(tracks[0], tracks[0].items[0])
    expect(next?.id).toBe('c2')
  })

  it('accepts an adjacent cut point', () => {
    const target = cutTargetForSelection(tracks[0], tracks[0].items[0])
    expect(target?.from.id).toBe('c1')
    expect(target?.to.id).toBe('c2')
    expect(canApplyTransition(tracks[0], tracks[0].items[0], [dissolve])).toBe(true)
  })

  it('rejects a gap, a locked-off subtitle track, and an empty catalog', () => {
    const gapped = [track('v1', 'video', [clip('c1', 0, 1000), clip('c2', 1500, 2500)])]
    expect(cutTargetForSelection(gapped[0], gapped[0].items[0])).toBeNull()

    const subtitles = [track('s1', 'subtitle', [text('t1', 0, 500), text('t2', 500, 900)])]
    expect(cutTargetForSelection(subtitles[0], subtitles[0].items[0])).toBeNull()

    expect(canApplyTransition(tracks[0], tracks[0].items[0], [])).toBe(false)
  })

  it('returns null without a selection or track', () => {
    expect(cutTargetForSelection(null, tracks[0].items[0])).toBeNull()
    expect(cutTargetForSelection(tracks[0], null)).toBeNull()
  })
})

describe('subtitle listing', () => {
  it('collects subtitle-track text items sorted by timeline position', () => {
    const tracks = [
      track('v1', 'video', [clip('c1', 0, 1000)]),
      track('s2', 'subtitle', [text('t2', 2000, 2500)]),
      track('s1', 'subtitle', [text('t1', 0, 900)]),
    ]
    const items: ReturnType<typeof subtitleItemsForTracks> = subtitleItemsForTracks(
      tracks as unknown as EditingSequence['tracks'],
    )
    expect(items.map((item) => item.id)).toEqual(['t1', 't2'])
  })

  it('handles a missing sequence', () => {
    expect(subtitleItemsForTracks(null)).toEqual([])
  })
})
