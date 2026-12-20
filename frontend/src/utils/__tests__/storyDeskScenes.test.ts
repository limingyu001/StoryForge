import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

import {
  DESK_SCENE_COUNT,
  DESK_SCENES,
  deskScenePosterIndexes,
  getDeskScene,
} from '@/utils/storyDeskScenes'

const ASSET_ROOT = fileURLToPath(new URL('../../assets/', import.meta.url))

describe('story desk scenes', () => {
  it('designs a separate desktop for every project count from zero through ten', () => {
    expect(DESK_SCENE_COUNT).toBe(11)
    expect(Object.keys(DESK_SCENES).map(Number).sort((a, b) => a - b)).toEqual([
      0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10,
    ])

    const scenes = Object.values(DESK_SCENES)
    expect(new Set(scenes.map((scene) => scene.id)).size).toBe(11)
    expect(new Set(scenes.map((scene) => scene.title)).size).toBe(11)
  })

  it('normalizes missing, negative, fractional and overflowing counts', () => {
    expect(getDeskScene(undefined).id).toBe('first-draft')
    expect(getDeskScene(-3).id).toBe('first-draft')
    expect(getDeskScene(Number.NaN).id).toBe('first-draft')
    expect(getDeskScene(3.9).id).toBe('rough-cut')
    expect(getDeskScene(24).id).toBe('wrap-reel')
  })

  it('only references bundled physical props', () => {
    for (const scene of Object.values(DESK_SCENES)) {
      for (const item of scene.props) {
        expect(existsSync(join(ASSET_ROOT, `${item.asset}.png`)), `${scene.id}: ${item.asset}`).toBe(true)
      }
      for (const memo of scene.memos ?? []) {
        expect(existsSync(join(ASSET_ROOT, `${memo.asset}.png`)), `${scene.id}: ${memo.asset}`).toBe(true)
      }
    }
  })

  it('keeps the original pen and paper plane for an empty wall', () => {
    expect(getDeskScene(0)).toMatchObject({
      id: 'first-draft',
      title: '灵感起稿',
      props: [
        expect.objectContaining({ asset: 'decor/object-03' }),
        expect.objectContaining({ asset: 'decor/object-07' }),
      ],
    })
  })

  it('ties real projects to the desktop through photos, film and proof frames', () => {
    expect(getDeskScene(1).prints?.map((print) => print.projectIndex)).toEqual([0])
    expect(getDeskScene(3).prints?.map((print) => print.projectIndex)).toEqual([0, 1, 2])
    expect(getDeskScene(3).memos ?? []).toHaveLength(0)
    expect(getDeskScene(5).memos?.map((memo) => memo.projectIndex)).toEqual([0, 1, 2, 3, 4])

    const duo = getDeskScene(2).film
    expect(duo).toMatchObject({ kind: 'hero3', projectIndexes: [0, 0, 0] })
    expect(getDeskScene(4).film).toMatchObject({ kind: 'projects', projectIndexes: [0, 1, 2, 3] })
    expect(getDeskScene(8).proofSheet?.projectIndexes).toEqual([0, 1, 2, 3, 4, 5, 6, 7])
    expect(getDeskScene(10).film).toMatchObject({
      kind: 'projects',
      projectIndexes: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    })
  })

  it('only requests first-frame posters that the current scene actually shows', () => {
    expect(deskScenePosterIndexes(getDeskScene(0))).toEqual([])
    expect(deskScenePosterIndexes(getDeskScene(1))).toEqual([0])
    expect(deskScenePosterIndexes(getDeskScene(2))).toEqual([])
    expect(deskScenePosterIndexes(getDeskScene(3))).toEqual([0, 1, 2])
    expect(deskScenePosterIndexes(getDeskScene(4))).toEqual([0, 1, 2, 3])
    expect(deskScenePosterIndexes(getDeskScene(5))).toEqual([])
    expect(deskScenePosterIndexes(getDeskScene(6))).toEqual([])
    expect(deskScenePosterIndexes(getDeskScene(7))).toEqual([])
    expect(deskScenePosterIndexes(getDeskScene(8))).toEqual([0, 1, 2, 3, 4, 5, 6, 7])
    expect(deskScenePosterIndexes(getDeskScene(9))).toEqual([])
    expect(deskScenePosterIndexes(getDeskScene(10))).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9])
  })

  it('gives the archive scene a labelled kraft card instead of another photo row', () => {
    const archive = getDeskScene(7)
    expect(archive.id).toBe('archive')
    expect(archive.archiveTag).toBeDefined()
    expect(archive.props.map((item) => item.asset)).toEqual([
      'decor/stationery-24',
      'decor/stationery-11',
      'img/stationery-02',
    ])
  })
})
