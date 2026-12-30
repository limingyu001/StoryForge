package com.storyforge.lite.space

import kotlin.math.abs
import kotlin.math.atan
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SpaceVoiceP22Test {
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

    private fun openStage(gaze: GazeController, aspects: List<Float>, peers: List<List<Int>>): StagePanel {
        val rects = WallLayout.layoutSingleWall(aspects)
        gaze.setWall(rects, aspects.indices.toList(), 0, 1)
        val dir = RoomSpec.wallPoint(0, rects[0].u, rects[0].v, RoomSpec.CARD_OFFSET).normalized()
        updateAt(gaze, dir, 0f)
        val fired = updateAt(gaze, dir, GazeController.DEFAULT_DWELL_SECONDS)
        assertEquals(SpaceAction.OPEN_MEDIA, fired.firedAction)
        val panel = gaze.stagePanel
        assertNotNull(panel)
        return panel!!
    }

    @Test
    fun wallVoiceToggleHitAndDwellSuppress() {
        val aspects = listOf(1f)
        val gaze = GazeController(aspects, listOf(emptyList()))
        val rects = WallLayout.layoutSingleWall(aspects)
        gaze.setWall(rects, listOf(0), 0, 1)
        val dir = RoomSpec.voicePlateCenter().normalized()
        assertEquals(GazeTarget.VoiceToggle, updateAt(gaze, dir, 0f).target)
        val fired = updateAt(gaze, dir, GazeController.DEFAULT_DWELL_SECONDS)
        assertEquals(SpaceAction.TOGGLE_VOICE, fired.firedAction)
        // 持续注视不重复触发；移开后恢复
        assertNull(updateAt(gaze, dir, 2f).target)
        updateAt(gaze, Vec3(0f, 1f, 0f), 0.1f)
        assertEquals(GazeTarget.VoiceToggle, updateAt(gaze, dir, 0f).target)
        // 手持点按
        updateAt(gaze, dir, 0f, dwell = false)
        assertEquals(SpaceAction.TOGGLE_VOICE, gaze.tap())
    }

    @Test
    fun stageVoiceToggleHitAndTap() {
        val aspects = listOf(1.5f, 1f)
        val peers = listOf(listOf(1), listOf(0))
        val gaze = GazeController(aspects, peers)
        val panel = openStage(gaze, aspects, peers)
        val center = panel.origin + panel.right * FocusLayout.VOICE_BUTTON_CENTER_U +
            panel.up * FocusLayout.VOICE_BUTTON_CENTER_V
        val dir = center.normalized()
        assertEquals(GazeTarget.VoiceToggle, updateAt(gaze, dir, 0f, dwell = false).target)
        assertEquals(SpaceAction.TOGGLE_VOICE, gaze.tap())
    }

    @Test
    fun confirmModalDwellConfirmAndBlocksOtherTargets() {
        val aspects = listOf(1f)
        val gaze = GazeController(aspects, listOf(emptyList()))
        val rects = WallLayout.layoutSingleWall(aspects)
        gaze.setWall(rects, listOf(0), 0, 1)
        val forward = Vec3(0f, 0f, -1f)
        val right = Vec3(1f, 0f, 0f)
        val up = Vec3(0f, 1f, 0f)
        gaze.openConfirm(forward, right, up)
        assertTrue(gaze.hasConfirm)
        val panel = gaze.confirmPanelState!!
        // 确认卡期间其他世界目标（门）不参与命中
        val doorDir = RoomSpec.DOOR_CENTER.normalized()
        assertNull(updateAt(gaze, doorDir, 0f).target)
        val confirmDir = (panel.origin + panel.right * FocusLayout.CONFIRM_CONFIRM_U +
            panel.up * FocusLayout.CONFIRM_BUTTON_V).normalized()
        val first = updateAt(gaze, confirmDir, 0.8f)
        assertEquals(GazeTarget.ConfirmAction, first.target)
        assertNull(first.firedAction)
        val fired = updateAt(gaze, confirmDir, GazeController.DEFAULT_DWELL_SECONDS)
        assertEquals(SpaceAction.CONFIRM_ACTION, fired.firedAction)
        assertFalse(gaze.hasConfirm)
    }

    @Test
    fun confirmCancelByDwellAndLookAway() {
        val aspects = listOf(1f)
        val gaze = GazeController(aspects, listOf(emptyList()))
        val forward = Vec3(0f, 0f, -1f)
        val right = Vec3(1f, 0f, 0f)
        val up = Vec3(0f, 1f, 0f)

        gaze.openConfirm(forward, right, up)
        val panel = gaze.confirmPanelState!!
        val cancelDir = (panel.origin + panel.right * FocusLayout.CONFIRM_CANCEL_U +
            panel.up * FocusLayout.CONFIRM_BUTTON_V).normalized()
        assertEquals(GazeTarget.CancelAction, updateAt(gaze, cancelDir, 0f).target)
        assertEquals(SpaceAction.CANCEL_ACTION, updateAt(gaze, cancelDir, GazeController.DEFAULT_DWELL_SECONDS).firedAction)
        assertFalse(gaze.hasConfirm)

        // 移开视线：刚出现有宽限，之后超过离开时限自动取消
        gaze.openConfirm(forward, right, up)
        val away = Vec3(0f, 1f, 0f)
        val early = updateAt(gaze, away, 0.5f)
        assertNull(early.target)
        assertNull(early.firedAction)
        val late = updateAt(gaze, away, 0.9f)
        assertNull(late.target)
        assertEquals(SpaceAction.CANCEL_ACTION, late.firedAction)
        assertFalse(gaze.hasConfirm)
    }

    @Test
    fun confirmHandheldTapConfirmCancelAndOutside() {
        val aspects = listOf(1f)
        val gaze = GazeController(aspects, listOf(emptyList()))
        val forward = Vec3(0f, 0f, -1f)
        val right = Vec3(1f, 0f, 0f)
        val up = Vec3(0f, 1f, 0f)

        gaze.openConfirm(forward, right, up)
        var panel = gaze.confirmPanelState!!
        val confirmDir = (panel.origin + panel.right * FocusLayout.CONFIRM_CONFIRM_U +
            panel.up * FocusLayout.CONFIRM_BUTTON_V).normalized()
        updateAt(gaze, confirmDir, 0f, dwell = false)
        assertEquals(SpaceAction.CONFIRM_ACTION, gaze.tap())
        assertFalse(gaze.hasConfirm)

        gaze.openConfirm(forward, right, up)
        panel = gaze.confirmPanelState!!
        val cancelDir = (panel.origin + panel.right * FocusLayout.CONFIRM_CANCEL_U +
            panel.up * FocusLayout.CONFIRM_BUTTON_V).normalized()
        updateAt(gaze, cancelDir, 0f, dwell = false)
        assertEquals(SpaceAction.CANCEL_ACTION, gaze.tap())
        assertFalse(gaze.hasConfirm)

        // 点在卡片空白处/按钮外：手持取消
        gaze.openConfirm(forward, right, up)
        updateAt(gaze, forward, 0f, dwell = false)
        assertNull(updateAt(gaze, forward, 0f, dwell = false).target)
        assertEquals(SpaceAction.CANCEL_ACTION, gaze.tap())
        assertFalse(gaze.hasConfirm)
    }

    @Test
    fun voicePlateAndConfirmGeometryStayClear() {
        val eps = 1e-4f
        // 墙态语音牌在翻页牌与右上回正牌之间，不重叠
        val voiceLeft = RoomSpec.VOICE_WALL_U - RoomSpec.VOICE_HALF_W
        val voiceRight = RoomSpec.VOICE_WALL_U + RoomSpec.VOICE_HALF_W
        val nextRight = RoomSpec.PAGE_NEXT_U + RoomSpec.PAGE_BUTTON_HALF_W
        val recenterLeft = RoomSpec.RECENTER_FRONT_U - RoomSpec.PLAQUE_HALF_W
        assertTrue(voiceLeft > nextRight + 0.05f)
        assertTrue(voiceRight < recenterLeft - 0.05f)
        assertTrue(abs(RoomSpec.VOICE_WALL_CENTER_V - RoomSpec.PAGE_CENTER_V) < eps)
        // 舞台语音牌在分析预留列下方、按钮行上方，不遮挡分析牌/开始分析按钮/五个按钮
        val vTop = FocusLayout.VOICE_BUTTON_CENTER_V + FocusLayout.VOICE_BUTTON_HEIGHT / 2f
        val vBottom = FocusLayout.VOICE_BUTTON_CENTER_V - FocusLayout.VOICE_BUTTON_HEIGHT / 2f
        val analysisBottom = FocusLayout.ANALYSIS_BUTTON_CENTER_V - FocusLayout.ANALYSIS_BUTTON_HEIGHT / 2f
        val stageButtonsTop = FocusLayout.STAGE_BUTTON_ROW_V + FocusLayout.STAGE_BUTTON_HEIGHT / 2f
        assertTrue(vTop < analysisBottom - 0.05f)
        assertTrue(vBottom > stageButtonsTop + 0.05f)
        val zoneLeft = FocusLayout.ANALYSIS_ZONE_U - FocusLayout.ANALYSIS_ZONE_HALF_W
        val zoneRight = FocusLayout.ANALYSIS_ZONE_U + FocusLayout.ANALYSIS_ZONE_HALF_W
        assertTrue(FocusLayout.VOICE_BUTTON_CENTER_U - FocusLayout.VOICE_BUTTON_WIDTH / 2f > zoneLeft + 0.02f)
        assertTrue(FocusLayout.VOICE_BUTTON_CENTER_U + FocusLayout.VOICE_BUTTON_WIDTH / 2f < zoneRight - 0.02f)
        // 仍在手持竖屏视场与纵向 37.5° 内
        assertTrue(FocusLayout.VOICE_BUTTON_CENTER_U + FocusLayout.VOICE_BUTTON_WIDTH / 2f < 0.7813f * FocusLayout.STAGE_DISTANCE)
        assertTrue(FocusLayout.VOICE_BUTTON_CENTER_V - FocusLayout.VOICE_BUTTON_HEIGHT / 2f > -0.75f)
        // 确认卡按钮在卡片内、左右不重叠
        assertTrue(FocusLayout.CONFIRM_CARD_HALF_W > FocusLayout.CONFIRM_CONFIRM_U + FocusLayout.CONFIRM_BUTTON_HALF_W + 0.02f)
        assertTrue(FocusLayout.CONFIRM_CARD_HALF_H > abs(FocusLayout.CONFIRM_BUTTON_V) + FocusLayout.CONFIRM_BUTTON_HALF_H + 0.02f)
        val gap = (FocusLayout.CONFIRM_CONFIRM_U - FocusLayout.CONFIRM_BUTTON_HALF_W) -
            (FocusLayout.CONFIRM_CANCEL_U + FocusLayout.CONFIRM_BUTTON_HALF_W)
        assertTrue(gap > 0.1f)
        val confirmAngle = Math.toDegrees(atan((FocusLayout.CONFIRM_CONFIRM_U + FocusLayout.CONFIRM_BUTTON_HALF_W) / FocusLayout.CONFIRM_DISTANCE).toDouble()).toFloat()
        assertTrue(confirmAngle < 38f)
    }
}
