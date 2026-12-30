package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class StudioEnvironmentTest {
    private val size = 64
    private val faces: Array<ByteArray> by lazy { StudioEnvironment.generate(size) }

    private fun sampleDir(dx: Float, dy: Float, dz: Float): IntArray {
        val s = StudioEnvironment.sample(faces, size, dx, dy, dz)
        assertNotNull(s)
        return s!!
    }

    private fun samplePoint(x: Float, y: Float, z: Float): IntArray = sampleDir(x, y, z)

    private fun lum(c: IntArray): Float = (c[0] * 0.2126f + c[1] * 0.7152f + c[2] * 0.0722f) / 255f

    private fun dist(a: IntArray, b: IntArray): Int =
        Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]) + Math.abs(a[2] - b[2])

    @Test fun generateHasSixFacesCorrectSizeAndOpaqueAlpha() {
        assertEquals(6, faces.size)
        for (face in faces) {
            assertEquals(size * size * 4, face.size)
            var i = 3
            while (i < face.size) {
                assertEquals("alpha at index " + i, 255, face[i].toInt() and 0xFF)
                i += 4
            }
        }
    }

    @Test fun generationIsDeterministic() {
        val a = StudioEnvironment.generateFace(4, 24)
        val b = StudioEnvironment.generateFace(4, 24)
        assertTrue(a.contentEquals(b))
        val door = StudioEnvironment.generateFace(4, 24, 2.5f, -1.6f, 1.2f)
        assertTrue(a.contentEquals(door))
    }

    @Test fun sampleRejectsInvalidInputsAndMapsFaceCenters() {
        assertNull(StudioEnvironment.sample(faces, size, 0f, 0f, 0f))
        assertNull(StudioEnvironment.sample(faces, size, Float.NaN, 0f, -1f))
        val short = arrayOf(ByteArray(3))
        assertNull(StudioEnvironment.sample(short, size, 1f, 0f, 0f))
        // 面中心采样应等于该面位图中心像素
        val plusX = sampleDir(1f, 0f, 0f)
        val idx = ((size / 2) * size + size / 2) * 4
        val f0 = faces[0]
        assertEquals(f0[idx].toInt() and 0xFF, plusX[0])
        assertEquals(f0[idx + 1].toInt() and 0xFF, plusX[1])
        assertEquals(f0[idx + 2].toInt() and 0xFF, plusX[2])
    }

    @Test fun frontWallIsCleanWarmPlaster() {
        val c = sampleDir(0f, 0f, -1f)
        val l = lum(c)
        assertTrue("front wall should be bright plaster", l > 0.6f && l < 0.95f)
        assertTrue("warm plaster r>=g>=b", c[0] >= c[1] && c[1] >= c[2])
    }

    @Test fun ceilingAndWoodFloorDifferFromWalls() {
        val ceil = sampleDir(0f, 1f, 0f)
        assertTrue(lum(ceil) > 0.7f)
        val wood = samplePoint(1.25f, -1.6f, 1.35f)
        assertTrue("wood floor brown", wood[0] > wood[1] && wood[1] > wood[2])
        assertTrue("floor darker than wall", lum(wood) < 0.62f)
    }

    @Test fun doorIsBrownPanelAndDiffersFromSurroundingWall() {
        val door = samplePoint(RoomSpec.DOOR_CENTER_X, -0.8f, RoomSpec.WALL_HALF)
        val wall = samplePoint(1.35f, -0.8f, RoomSpec.WALL_HALF)
        assertTrue(dist(door, wall) > 30)
        assertTrue("door wood r>g>b", door[0] > door[1] && door[1] > door[2])
        val knob = samplePoint(RoomSpec.DOOR_CENTER_X + RoomSpec.DOOR_HALF_WIDTH - 0.12f, -0.62f, RoomSpec.WALL_HALF)
        assertTrue("knob brass brighter than door", lum(knob) > lum(door) + 0.05f)
    }

    @Test fun windowShowsBlueSkyAndFrame() {
        val sky = samplePoint(-RoomSpec.WALL_HALF, 0.30f, -0.55f)
        assertTrue("sky blue dominant", sky[2] > sky[0] && sky[2] > 150)
        val frame = samplePoint(-RoomSpec.WALL_HALF, 0.20f, -0.55f + 0.78f)
        assertTrue("window frame warm light", lum(frame) > 0.65f && frame[0] >= frame[2])
        val wall = samplePoint(-RoomSpec.WALL_HALF, 0.20f, 1.0f)
        assertTrue(dist(sky, wall) > 40)
    }

    @Test fun deskLampAndBooksAreVisibleOnRightSide() {
        val desk = samplePoint(1.78f, -0.57f, 0.0f)
        val wallBehind = samplePoint(RoomSpec.WALL_HALF, -0.20f, 0.20f)
        assertTrue("desk wood differs from wall", dist(desk, wallBehind) > 30)
        assertTrue("desk wood brown", desk[0] > desk[1] && desk[1] > desk[2])
        val lampShade = samplePoint(1.90f, 0.05f, -0.55f)
        assertTrue("lamp shade warm and bright", lampShade[0] > 200 && lampShade[0] > lampShade[2] + 60)
        val book = samplePoint(1.72f, -0.54f, -0.10f)
        assertTrue("book red-ish", book[0] > book[2])
    }

    @Test fun plantIsGreenNearLeftWindow() {
        val leaf = samplePoint(-1.82f, -0.50f, -1.55f)
        assertTrue("leaf green dominant", leaf[1] > leaf[0] && leaf[1] > leaf[2])
        val pot = samplePoint(-1.82f, -1.25f, -1.50f)
        assertTrue("terracotta pot red/brown", pot[0] > pot[2] && pot[0] > pot[1])
    }

    @Test fun rugDiffersFromWoodFloorAndDoorMatExists() {
        val rug = samplePoint(0.10f, -1.6f, -0.15f)
        val wood = samplePoint(1.25f, -1.6f, 1.35f)
        assertTrue(dist(rug, wood) > 25)
        val mat = samplePoint(RoomSpec.DOOR_CENTER_X, -1.6f, 2.22f)
        assertTrue("doormat dark brown", mat[0] < 140 && mat[0] > mat[2])
        val sun = samplePoint(-1.60f, -1.6f, -0.20f)
        assertTrue("sun patch warmer/brighter", lum(sun) > lum(wood) + 0.08f)
    }

    @Test fun postersAndClockDifferentFromPlainWall() {
        // 右墙海报 A 的内部蓝绿底
        val poster = samplePoint(RoomSpec.WALL_HALF, 0.30f - 0.36f + 0.58f, -0.78f - 0.26f + 0.21f)
        val wall = samplePoint(RoomSpec.WALL_HALF, 0.0f, -0.40f)
        assertTrue("poster differs from wall", dist(poster, wall) > 30)
        // 挂钟表盘/外圈
        val clockCenter = samplePoint(RoomSpec.WALL_HALF, 0.42f, 0.66f)
        val wallNearClock = samplePoint(RoomSpec.WALL_HALF, 0.80f, 0.66f)
        assertTrue("clock differs from wall", dist(clockCenter, wallNearClock) > 8)
        val clockRim = samplePoint(RoomSpec.WALL_HALF, 0.42f, 0.66f + 0.185f)
        assertTrue("clock rim dark", lum(clockRim) < 0.5f)
    }

    @Test fun cornerDarkerThanWallCenterAndNoPureBlackHoles() {
        val front = lum(samplePoint(0f, 0.1f, -RoomSpec.WALL_HALF))
        val corner = lum(samplePoint(2.2f, 0.8f, -RoomSpec.WALL_HALF))
        assertTrue(front > 0.5f)
        assertTrue(corner > 0.3f)
        assertTrue(lum(sampleDir(1f, -0.2f, 1f)) > 0.1f)
        assertTrue(lum(sampleDir(-1f, -0.2f, -1f)) > 0.1f)
    }
}
