package com.storyforge.lite.space

import java.util.Random
import kotlin.math.abs
import kotlin.math.max
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class SingleWallLayoutTest {
    private val eps = 1e-4f

    private fun sanitize(a: Float): Float = WallLayout.sanitizeAspect(a)

    private fun assertSingleWallValid(aspects: List<Float>) {
        val n = aspects.size
        val rects = WallLayout.layoutSingleWall(aspects)
        assertEquals("count mismatch for n=" + n, n, rects.size)
        if (n == 0) return
        val uMin = -RoomSpec.GALLERY_SAFE_WIDTH / 2f
        val uMax = RoomSpec.GALLERY_SAFE_WIDTH / 2f
        val vMin = RoomSpec.GALLERY_SAFE_CENTER_V - RoomSpec.GALLERY_SAFE_HEIGHT / 2f
        val vMax = RoomSpec.GALLERY_SAFE_CENTER_V + RoomSpec.GALLERY_SAFE_HEIGHT / 2f
        for (i in 0 until n) {
            val r = rects[i]
            assertEquals("photo " + i + " must be on wall 0", 0, r.wall)
            assertTrue("non-finite rect " + r, r.u.isFinite() && r.v.isFinite() && r.width.isFinite() && r.height.isFinite())
            assertTrue("non-positive size " + r, r.width > 0f && r.height > 0f)
            val expected = sanitize(aspects[i])
            assertEquals("aspect " + i, expected, r.width / r.height, 1e-3f * max(1f, expected))
            assertTrue("left out of gallery: " + r, r.u - r.width / 2f >= uMin - eps)
            assertTrue("right out of gallery: " + r, r.u + r.width / 2f <= uMax + eps)
            assertTrue("bottom out of gallery: " + r, r.v - r.height / 2f >= vMin - eps)
            assertTrue("top out of gallery: " + r, r.v + r.height / 2f <= vMax + eps)
        }
        for (i in 0 until n) {
            for (j in i + 1 until n) {
                val a = rects[i]
                val b = rects[j]
                val sepU = max((b.u - b.width / 2f) - (a.u + a.width / 2f), (a.u - a.width / 2f) - (b.u + b.width / 2f))
                val sepV = max((b.v - b.height / 2f) - (a.v + a.height / 2f), (a.v - a.height / 2f) - (b.v + b.height / 2f))
                assertTrue("overlap/insufficient gap: " + a + " vs " + b, sepU >= RoomSpec.CARD_GAP - eps || sepV >= RoomSpec.CARD_GAP - eps)
            }
        }
        for (i in 0 until n - 1) {
            val a = rects[i]
            val b = rects[i + 1]
            val sameRow = abs(a.v - b.v) < 1e-5f
            if (sameRow) assertTrue("row-major u violated at " + i, b.u > a.u)
            else assertTrue("row-major v violated at " + i, b.v < a.v - 1e-5f)
        }
        assertEquals("non-deterministic", rects, WallLayout.layoutSingleWall(aspects))
    }

    @Test
    fun empty_returnsEmpty() {
        assertEquals(emptyList<PhotoRect>(), WallLayout.layoutSingleWall(emptyList()))
    }

    @Test
    fun tooMany_throwsIllegalArgument() {
        try {
            WallLayout.layoutSingleWall(List(RoomSpec.MAX_PHOTOS + 1) { 1f })
            fail("expected IllegalArgumentException")
        } catch (e: IllegalArgumentException) {
            // expected
        }
    }

    @Test
    fun singlePhoto_fillsGallerySafeAreaAndIsCentered() {
        val r = WallLayout.layoutSingleWall(listOf(1.5f)).single()
        assertEquals(0, r.wall)
        assertEquals(0f, r.u, eps)
        assertEquals(RoomSpec.GALLERY_SAFE_CENTER_V, r.v, eps)
        // 1.5 宽高比：高度顶满安全区 1.8m，宽度 = 1.8 * 1.5 = 2.7m（水平居中）
        assertEquals(RoomSpec.GALLERY_SAFE_HEIGHT, r.height, eps)
        assertEquals(RoomSpec.GALLERY_SAFE_HEIGHT * 1.5f, r.width, eps)
        // 顶部低于牌位底部，底部高于地板
        val top = r.v + r.height / 2f
        val plaqueBottom = RoomSpec.PLAQUE_CENTER_V - RoomSpec.PLAQUE_HALF_H
        assertTrue(top < plaqueBottom)
        assertTrue(r.v - r.height / 2f > RoomSpec.FLOOR_Y)
    }

    @Test
    fun allCountsOneTo48_areValidOnOneWall() {
        for (n in 1..RoomSpec.MAX_PHOTOS) {
            assertSingleWallValid(List(n) { 1f })
        }
    }

    @Test
    fun mixedAndDegenerateAspects_areValid() {
        assertSingleWallValid(listOf(1.5f, 2f / 3f, 3f, 0.5f, 1f, Float.NaN, -2f, 0f, 10f, 0.05f))
        assertSingleWallValid(listOf(16f / 9f, 9f / 16f, 4f / 3f, 3f / 4f, 1f))
    }

    @Test
    fun randomAspects_areValid() {
        val rnd = Random(20261226L)
        repeat(10) {
            val n = 1 + rnd.nextInt(RoomSpec.MAX_PHOTOS)
            val aspects = List(n) { 0.25f + rnd.nextFloat() * 3.5f }
            assertSingleWallValid(aspects)
        }
    }

    @Test
    fun singleWall_givesLargerCardsThanOneWallOfFourWallLayout() {
        val aspects = List(12) { 4f / 3f }
        val singleArea = WallLayout.layoutSingleWall(aspects).sumOf { (it.width * it.height).toDouble() }
        val fourArea = WallLayout.layout(aspects).filter { it.wall == 0 }.sumOf { (it.width * it.height).toDouble() }
        assertTrue("single wall area $singleArea should exceed per-wall area $fourArea", singleArea > fourArea)
        // 48 张也必须完整排下并全部位于 0 号墙
        val full = WallLayout.layoutSingleWall(List(48) { 3f / 4f })
        assertEquals(48, full.size)
        assertTrue(full.all { it.wall == 0 })
    }
}
