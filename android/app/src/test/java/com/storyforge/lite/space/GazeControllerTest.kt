package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class GazeControllerTest {
    private fun basis(forward: Vec3, rightOut: FloatArray, upOut: FloatArray) {
        val f = forward.normalized()
        val right = (f cross Vec3.UP).normalized()
        val up = (right cross f).normalized()
        rightOut[0] = right.x; rightOut[1] = right.y; rightOut[2] = right.z
        upOut[0] = up.x; upOut[1] = up.y; upOut[2] = up.z
    }

    private fun updateAt(gaze: GazeController, forward: Vec3, dt: Float = 0f, dwell: Boolean = true): GazeUpdate {
        val r = FloatArray(3)
        val u = FloatArray(3)
        basis(forward, r, u)
        return gaze.update(forward, Vec3(r[0], r[1], r[2]), Vec3(u[0], u[1], u[2]), dt, dwell)
    }

    private fun tapAt(gaze: GazeController, forward: Vec3): SpaceAction? {
        updateAt(gaze, forward, 0f, dwell = false)
        return gaze.tap()
    }

    private fun openAt(gaze: GazeController, forward: Vec3): GazeUpdate {
        var last = updateAt(gaze, forward, 0f)
        last = updateAt(gaze, forward, GazeController.DEFAULT_DWELL_SECONDS)
        return last
    }

    private fun wall(gaze: GazeController, aspects: List<Float>, peers: List<List<Int>>, pageIndex: Int = 0, pageCount: Int = 1): List<PhotoRect> {
        val rects = WallLayout.layoutSingleWall(aspects)
        gaze.setWall(rects, aspects.indices.toList(), pageIndex, pageCount)
        return rects
    }

    @Test fun dwellSecondsInRequiredRange() {
        assertTrue(GazeController.DEFAULT_DWELL_SECONDS >= 1.2f)
        assertTrue(GazeController.DEFAULT_DWELL_SECONDS <= 1.5f)
    }

    @Test fun wallItemDwellFiresAndLookAwayCancels() {
        val aspects = listOf(1.5f, 1f, 3f)
        val gaze = GazeController(aspects, List(3) { emptyList() })
        val rects = wall(gaze, aspects, List(3) { emptyList() })
        val dir = RoomSpec.wallPoint(0, rects[0].u, rects[0].v, RoomSpec.CARD_OFFSET).normalized()

        val first = updateAt(gaze, dir, 0.8f)
        assertEquals(GazeTarget.WallItem(0), first.target)
        assertNull(first.firedAction)
        assertTrue(first.progress > 0.5f && first.progress < 0.7f)

        val away = updateAt(gaze, Vec3(0f, 1f, 0f), 0.1f)
        assertNull(away.target)
        assertEquals(0f, away.progress, 0.0001f)

        val second = updateAt(gaze, dir, 0.8f)
        assertNull(second.firedAction)
        assertTrue(second.progress < 0.7f)

        val fired = updateAt(gaze, dir, 1f)
        assertEquals(SpaceAction.OPEN_MEDIA, fired.firedAction)
        assertNotNull(gaze.stagePanel)
        assertEquals(0, gaze.stagePanel!!.heroIndex)
    }

    @Test fun doorExitRequiresDwell() {
        val aspects = listOf(1f)
        val gaze = GazeController(aspects, listOf(emptyList()))
        wall(gaze, aspects, listOf(emptyList()))
        val dir = RoomSpec.DOOR_CENTER.normalized()
        val mid = updateAt(gaze, dir, 0.6f)
        assertEquals(GazeTarget.Door, mid.target)
        assertNull(mid.firedAction)
        val fired = updateAt(gaze, dir, 0.8f)
        assertEquals(SpaceAction.EXIT_DOOR, fired.firedAction)
    }

    @Test fun recenterPlaquesOnAllWalls() {
        val aspects = listOf(1f)
        val gaze = GazeController(aspects, listOf(emptyList()))
        wall(gaze, aspects, listOf(emptyList()))
        for (w in 0 until 4) {
            val dir = RoomSpec.recenterPlaqueCenter(w).normalized()
            val u = updateAt(gaze, dir, 0f)
            assertEquals(GazeTarget.Recenter(w), u.target)
            val fired = updateAt(gaze, dir, GazeController.DEFAULT_DWELL_SECONDS)
            assertEquals(SpaceAction.RECENTER, fired.firedAction)
        }
    }

    @Test fun pageButtonsFlipOnlyWhenAvailable() {
        val aspects = listOf(1f, 1f)
        val gaze = GazeController(aspects, List(2) { emptyList() })
        wall(gaze, aspects, List(2) { emptyList() }, pageIndex = 0, pageCount = 2)
        val prevDir = RoomSpec.pageButtonCenter(RoomSpec.PAGE_PREV_U).normalized()
        val nextDir = RoomSpec.pageButtonCenter(RoomSpec.PAGE_NEXT_U).normalized()
        assertNull(updateAt(gaze, prevDir, 0.2f).target)
        assertEquals(GazeTarget.PageNext, updateAt(gaze, nextDir, 0.2f).target)
        assertEquals(SpaceAction.PAGE_NEXT, updateAt(gaze, nextDir, 1.2f).firedAction)

        wall(gaze, aspects, List(2) { emptyList() }, pageIndex = 1, pageCount = 2)
        assertEquals(SpaceAction.PAGE_PREV, updateAt(gaze, prevDir, 1.3f).firedAction)
    }

    @Test fun openShowsSameProjectPeersOnOrbit() {
        val aspects = listOf(1.5f, 1f, 0.75f, 2f, 1.2f)
        val peers = listOf(listOf(1, 2), listOf(0, 2), listOf(0, 1), listOf(4), listOf(3))
        val gaze = GazeController(aspects, peers)
        val rects = wall(gaze, aspects, peers)
        val dir = RoomSpec.wallPoint(0, rects[0].u, rects[0].v, RoomSpec.CARD_OFFSET).normalized()
        assertEquals(SpaceAction.OPEN_MEDIA, openAt(gaze, dir).firedAction)
        val panel = gaze.stagePanel!!
        assertEquals(0, panel.heroIndex)
        assertEquals(setOf(1, 2), gaze.orbitTiles.map { it.photoIndex }.toSet())
        assertTrue(gaze.orbitTiles.all { it.ring >= 0 })
    }

    @Test fun orbitItemDwellSwitchesHero() {
        val aspects = listOf(1.5f, 1f, 0.75f)
        val peers = listOf(listOf(1, 2), listOf(0, 2), listOf(0, 1))
        val gaze = GazeController(aspects, peers)
        val rects = wall(gaze, aspects, peers)
        val dir0 = RoomSpec.wallPoint(0, rects[0].u, rects[0].v, RoomSpec.CARD_OFFSET).normalized()
        openAt(gaze, dir0)
        val tile = gaze.orbitTiles.first { it.photoIndex == 2 }
        val panel = gaze.stagePanel!!
        val center = panel.origin + panel.right * tile.u + panel.up * tile.v - panel.normal * tile.depth
        val targetDir = center.normalized()
        val update = updateAt(gaze, targetDir, 0f)
        assertEquals(GazeTarget.OrbitItem(2), update.target)
        val fired = updateAt(gaze, targetDir, GazeController.DEFAULT_DWELL_SECONDS)
        assertEquals(SpaceAction.SWITCH_HERO, fired.firedAction)
        assertEquals(2, gaze.stagePanel!!.heroIndex)
        assertEquals(setOf(0, 1), gaze.orbitTiles.map { it.photoIndex }.toSet())
    }

    @Test fun stagePlayAndBackButtons() {
        val aspects = listOf(1.5f, 1f)
        val peers = listOf(listOf(1), listOf(0))
        val gaze = GazeController(aspects, peers)
        val rects = wall(gaze, aspects, peers)
        val dir = RoomSpec.wallPoint(0, rects[0].u, rects[0].v, RoomSpec.CARD_OFFSET).normalized()
        openAt(gaze, dir)
        val panel = gaze.stagePanel!!
        val playCenter = panel.origin + panel.right * panel.playCenterU + panel.up * panel.playCenterV
        val playDir = playCenter.normalized()
        assertEquals(GazeTarget.PlayPause, updateAt(gaze, playDir, 0f).target)
        assertEquals(SpaceAction.TOGGLE_PLAY, updateAt(gaze, playDir, GazeController.DEFAULT_DWELL_SECONDS).firedAction)

        val backCenter = panel.origin + panel.right * panel.backCenterU + panel.up * panel.backCenterV
        val backDir = backCenter.normalized()
        assertEquals(GazeTarget.BackButton, updateAt(gaze, backDir, 0f).target)
        assertEquals(SpaceAction.BACK_TO_WALL, updateAt(gaze, backDir, GazeController.DEFAULT_DWELL_SECONDS).firedAction)
        assertNull(gaze.stagePanel)
        assertTrue(gaze.orbitTiles.isEmpty())

        // 回到墙面后原英雄素材被屏蔽停留，移开视线后解除
        val blocked = updateAt(gaze, dir, 2f)
        assertNull(blocked.firedAction)
        updateAt(gaze, Vec3(1f, 0f, 0f), 0.1f)
        val reopened = updateAt(gaze, dir, GazeController.DEFAULT_DWELL_SECONDS)
        assertEquals(SpaceAction.OPEN_MEDIA, reopened.firedAction)
    }

    @Test fun handheldTapOpensSwitchesAndReturns() {
        val aspects = listOf(1.5f, 1f, 0.75f)
        val peers = listOf(listOf(1, 2), listOf(0, 2), listOf(0, 1))
        val gaze = GazeController(aspects, peers)
        val rects = wall(gaze, aspects, peers)
        val dir0 = RoomSpec.wallPoint(0, rects[0].u, rects[0].v, RoomSpec.CARD_OFFSET).normalized()
        val noDwell = updateAt(gaze, dir0, 2f, dwell = false)
        assertEquals(GazeTarget.WallItem(0), noDwell.target)
        assertNull(noDwell.firedAction)
        assertEquals(SpaceAction.OPEN_MEDIA, tapAt(gaze, dir0))

        val tile = gaze.orbitTiles.first { it.photoIndex == 1 }
        val panel = gaze.stagePanel!!
        val tileCenter = panel.origin + panel.right * tile.u + panel.up * tile.v - panel.normal * tile.depth
        assertEquals(SpaceAction.SWITCH_HERO, tapAt(gaze, tileCenter.normalized()))
        assertEquals(1, gaze.stagePanel!!.heroIndex)

        val newPanel = gaze.stagePanel!!
        val backCenter = newPanel.origin + newPanel.right * newPanel.backCenterU + newPanel.up * newPanel.backCenterV
        assertEquals(SpaceAction.BACK_TO_WALL, tapAt(gaze, backCenter.normalized()))
        assertNull(gaze.stagePanel)
    }

    @Test fun tapReturnsNullWithoutTargetAndWhenLocked() {
        val aspects = listOf(1f)
        val gaze = GazeController(aspects, listOf(emptyList()))
        wall(gaze, aspects, listOf(emptyList()))
        assertEquals(null, tapAt(gaze, Vec3(0f, 1f, 0f)))
        gaze.setInputLocked(true)
        assertNull(tapAt(gaze, RoomSpec.pageButtonCenter(0f).normalized()))
        val u = updateAt(gaze, Vec3(0f, 0f, -1f), 0f)
        assertNull(u.target)
    }

    @Test fun closeStageFromBackKeyBlocksImmediateRefire() {
        val aspects = listOf(1.2f)
        val gaze = GazeController(aspects, listOf(emptyList()))
        val rects = wall(gaze, aspects, listOf(emptyList()))
        val dir = RoomSpec.wallPoint(0, rects[0].u, rects[0].v, RoomSpec.CARD_OFFSET).normalized()
        openAt(gaze, dir)
        assertTrue(gaze.closeStageFromBackKey())
        assertFalse(gaze.closeStageFromBackKey())
        assertNull(updateAt(gaze, dir, 2f).firedAction)
    }
}
