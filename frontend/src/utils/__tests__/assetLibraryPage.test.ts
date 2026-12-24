import { describe, expect, it } from 'vitest'

import {
  CANONICAL_LIBRARY_TYPES,
  buildLibraryFilterParams,
  emptyLibraryFilters,
  hasActiveLibraryFilters,
  importButtonLabel,
  importDisabledReason,
  isAudioLibraryItem,
  isEffectLibraryItem,
  isVideoLibraryItem,
  libraryTypeLabel,
  structuredFactEntries,
} from '@/utils/assetLibraryPage'

describe('assetLibraryPage helpers', () => {
  it('keeps all eight canonical library types', () => {
    expect(CANONICAL_LIBRARY_TYPES.map((item) => item.type)).toEqual([
      'bgm',
      'sfx',
      'fonts',
      'art_text',
      'filters',
      'transitions',
      'overlays',
      'motion_graphics',
    ])
    expect(libraryTypeLabel('sfx')).toBe('音效')
    expect(libraryTypeLabel('unknown_type')).toBe('unknown_type')
  })

  it('parses structured filter inputs and converts seconds to ms', () => {
    const params = buildLibraryFilterParams({
      genre: ' folk ',
      mood: 'calm',
      bpm: '95',
      bpmMin: '80',
      bpmMax: '120',
      durationMinSec: '1.5',
      durationMaxSec: '120',
    })
    expect(params).toEqual({
      genre: 'folk',
      mood: 'calm',
      bpm: 95,
      bpm_min: 80,
      bpm_max: 120,
      duration_min_ms: 1500,
      duration_max_ms: 120000,
    })
    const empty = emptyLibraryFilters()
    expect(hasActiveLibraryFilters(empty)).toBe(false)
    expect(buildLibraryFilterParams({ ...empty, bpm: 'abc' })).toEqual({})
  })

  it('describes import disabled reasons and button labels', () => {
    const base = { type: 'bgm', imported: false, installed: false }
    expect(importDisabledReason(base, null)).toContain('未打开项目')
    expect(importDisabledReason(base, 'project_1')).toBe('')
    expect(importDisabledReason({ ...base, imported: true }, null)).toBe('')
    expect(importDisabledReason({ type: 'filters', imported: false, installed: true }, null)).toBe('')
    expect(importButtonLabel(base)).toBe('导入到当前项目')
    expect(importButtonLabel({ ...base, imported: true })).toBe('已导入')
    expect(importButtonLabel({ type: 'filters', imported: false, installed: true })).toBe('已安装')
    expect(importButtonLabel({ type: 'fonts', imported: false, installed: false })).toBe('导入字体')
  })

  it('classifies media preview types and formats structured facts', () => {
    expect(isAudioLibraryItem({ type: 'bgm' })).toBe(true)
    expect(isEffectLibraryItem({ type: 'transitions' })).toBe(true)
    expect(isVideoLibraryItem({ type: 'overlays', format: 'mp4' })).toBe(true)
    expect(isVideoLibraryItem({ type: 'overlays', format: 'png' })).toBe(false)

    const facts = structuredFactEntries({
      genre: 'folk',
      bpm: 96,
      mood: 'warm, happy',
      duration_ms: 90000,
      license: 'CC0',
      manifest_category: 'vintage',
      nested: { skip: true },
    })
    expect(facts.map((item) => item.key)).toEqual([
      'genre',
      'mood',
      'bpm',
      'duration_ms',
      'manifest_category',
    ])
    expect(facts[0]).toMatchObject({ key: 'genre', label: '风格', value: 'folk' })
    expect(facts[3].value).toBe('01:30')
  })
})
