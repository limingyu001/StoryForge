package com.storyforge.lite.space

import java.util.Random
import kotlin.math.abs
import kotlin.math.max
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class WallLayoutTest {
    private val eps = 1e-4f

    private fun sanitize(a: Float): Float = when {
        !a.isFinite() || a <= 0f -> 1f
        a < 0.2f -> 0.2f
        a > 5f -> 5f
        else -> a
    }

    private fun expectedWallCounts(n: Int): IntArray {
        val base = n / 4
        val extra = n % 4
        return IntArray(4) { w -> base + if (w < extra) 1 else 0 }
    }

    private fun assertLayoutValid(aspects: List<Float>) {
        val n = aspects.size
        val rects = WallLayout.layout(aspects)
        assertEquals("count mismatch for n=" + n, n, rects.size)
        if (n == 0) return

        val counts = expectedWallCounts(n)
        val expectedWalls = IntArray(n)
        var idx = 0
        for (w in 0 until 4) {
            repeat(counts[w]) { expectedWalls[idx++] = w }
        }

        // 数量、墙号、顺序（连续分块到 0..3 号墙）
        val actualCounts = IntArray(4)
        for (i in 0 until n) {
            val r = rects[i]
            assertTrue("wall out of range: " + r, r.wall in 0..3)
            assertEquals("photo " + i + " assigned to wrong wall (n=" + n + ")", expectedWalls[i], r.wall)
            actualCounts[r.wall]++
            assertTrue(
                "non-finite rect at " + i + ": " + r,
                r.u.isFinite() && r.v.isFinite() && r.width.isFinite() && r.height.isFinite()
            )
            assertTrue("non-positive card size at " + i + ": " + r, r.width > 0f && r.height > 0f)
        }
        val maxCount = actualCounts.maxOrNull()!!
        val minCount = actualCounts.minOrNull()!!
        assertTrue("walls unbalanced for n=" + n, maxCount - minCount <= 1)

        // 宽高比保持（按 clamp 后的 aspect）
        for (i in 0 until n) {
            val r = rects[i]
            val expectedAspect = sanitize(aspects[i])
            val actualAspect = r.width / r.height
            assertEquals(
                "aspect mismatch at " + i + " input=" + aspects[i],
                expectedAspect,
                actualAspect,
                1e-4f * max(1f, expectedAspect)
            )
        }

        // 全部位于安全区内
        val uMin = -RoomSpec.SAFE_WIDTH / 2f
        val uMax = RoomSpec.SAFE_WIDTH / 2f
        val vMin = RoomSpec.SAFE_CENTER_V - RoomSpec.SAFE_HEIGHT / 2f
        val vMax = RoomSpec.SAFE_CENTER_V + RoomSpec.SAFE_HEIGHT / 2f
        for (r in rects) {
            assertTrue("left out of safe area: " + r, r.u - r.width / 2f >= uMin - eps)
            assertTrue("right out of safe area: " + r, r.u + r.width / 2f <= uMax + eps)
            assertTrue("bottom out of safe area: " + r, r.v - r.height / 2f >= vMin - eps)
            assertTrue("top out of safe area: " + r, r.v + r.height / 2f <= vMax + eps)
        }

        // 同墙任意两张严格不重叠，且至少在一个轴向保留接近 CARD_GAP 的间隔
        for (i in 0 until n) {
            for (j in i + 1 until n) {
                val a = rects[i]
                val b = rects[j]
                if (a.wall != b.wall) continue
                val sepU = max(
                    (b.u - b.width / 2f) - (a.u + a.width / 2f),
                    (a.u - a.width / 2f) - (b.u + b.width / 2f)
                )
                val sepV = max(
                    (b.v - b.height / 2f) - (a.v + a.height / 2f),
                    (a.v - a.height / 2f) - (b.v + b.height / 2f)
                )
                assertTrue(
                    "overlap/insufficient gap on wall " + a.wall + ": " + a + " vs " + b,
                    sepU >= RoomSpec.CARD_GAP - eps || sepV >= RoomSpec.CARD_GAP - eps
                )
            }
        }

        // 同墙内按行优先（从上到下、从左到右）摆放
        for (i in 0 until n - 1) {
            val a = rects[i]
            val b = rects[i + 1]
            if (a.wall != b.wall) continue
            val sameRow = abs(a.v - b.v) < 1e-5f
            if (sameRow) {
                assertTrue("row-major order violated (u) at " + i + ": " + a + " -> " + b, b.u > a.u)
            } else {
                assertTrue("row-major order violated (v) at " + i + ": " + a + " -> " + b, b.v < a.v - 1e-5f)
            }
        }

        // 确定性：重复调用逐位相等
        assertEquals("non-deterministic output for n=" + n, rects, WallLayout.layout(aspects))
    }

    @Test
    fun emptyList_returnsEmpty() {
        assertEquals(emptyList<PhotoRect>(), WallLayout.layout(emptyList()))
        assertEquals(emptyList<PhotoRect>(), WallLayout.layout(emptyList<Float>()))
    }

    @Test
    fun tooManyPhotos_throwsIllegalArgument() {
        for (n in intArrayOf(RoomSpec.MAX_PHOTOS + 1, RoomSpec.MAX_PHOTOS + 10, 100)) {
            try {
                WallLayout.layout(List(n) { 1f })
                fail("expected IllegalArgumentException for n=" + n)
            } catch (e: IllegalArgumentException) {
                // expected
            }
        }
        // MAX_PHOTOS 恰好允许
        assertEquals(RoomSpec.MAX_PHOTOS, WallLayout.layout(List(RoomSpec.MAX_PHOTOS) { 1f }).size)
    }

    @Test
    fun uniformAspects_allCounts0to48() {
        for (n in 0..RoomSpec.MAX_PHOTOS) {
            assertLayoutValid(List(n) { 1.0f })
            assertLayoutValid(List(n) { 1.5f })
            assertLayoutValid(List(n) { 0.75f })
            assertLayoutValid(List(n) { 4.0f })
            assertLayoutValid(List(n) { 0.25f })
        }
    }

    @Test
    fun randomMixedAspects_fixedSeed_allCounts0to48() {
        val rnd = Random(20240607L)
        for (n in 0..RoomSpec.MAX_PHOTOS) {
            val aspects = List(n) { 0.2f + rnd.nextFloat() * 4.8f }
            assertLayoutValid(aspects)
        }
    }

    @Test
    fun randomExtremeAndIllegalAspects_fixedSeed_allCounts0to48() {
        val rnd = Random(987654321L)
        val pool = floatArrayOf(
            0.2f, 5.0f, 0.01f, 0.199f, 5.01f, 0f, -0f, -1f, -0.5f,
            Float.NaN, Float.POSITIVE_INFINITY, Float.NEGATIVE_INFINITY,
            1f, 100f, 1e-6f, 2.5f
        )
        for (n in 0..RoomSpec.MAX_PHOTOS) {
            val aspects = List(n) { pool[rnd.nextInt(pool.size)] }
            assertLayoutValid(aspects)
        }
    }

    @Test
    fun boundaryAndIllegalAspects_sanitizedAndPreserved() {
        val cases = listOf(
            0.2f to 0.2f,
            0.199f to 0.2f,
            0.0001f to 0.2f,
            5.0f to 5.0f,
            5.001f to 5.0f,
            1000f to 5.0f,
            1.0f to 1.0f,
            0f to 1.0f,
            -0f to 1.0f,
            -0.1f to 1.0f,
            Float.NaN to 1.0f,
            Float.POSITIVE_INFINITY to 1.0f,
            Float.NEGATIVE_INFINITY to 1.0f
        )
        for ((input, expected) in cases) {
            // N=4：每面墙 1 张
            val rects = WallLayout.layout(listOf(input, input, input, input))
            assertEquals(4, rects.size)
            for (r in rects) {
                val ratio = r.width / r.height
                assertEquals("clamped aspect for input " + input, expected, ratio, 1e-4f * max(1f, expected))
                assertTrue(r.width > 0f && r.height > 0f)
            }
        }
    }

    @Test
    fun orderIsPreservedWithinWall_contiguousBlocks() {
        // 16 张互不相同的 aspect：每个墙 4 张，检查每张卡片比例与输入顺序一致
        val aspects = listOf(0.5f, 1.0f, 1.5f, 2.0f, 0.7f, 1.2f, 1.8f, 2.4f, 0.9f, 1.4f, 2.1f, 2.8f, 1.1f, 1.6f, 2.2f, 3.0f)
        val rects = WallLayout.layout(aspects)
        assertEquals(16, rects.size)
        for (i in aspects.indices) {
            val r = rects[i]
            assertEquals(i / 4, r.wall)
            assertEquals("order/aspect " + i, aspects[i], r.width / r.height, 1e-4f * max(1f, aspects[i]))
        }
    }

    @Test
    fun wallDistribution_examples() {
        val expected = mapOf(
            1 to intArrayOf(1, 0, 0, 0),
            2 to intArrayOf(1, 1, 0, 0),
            3 to intArrayOf(1, 1, 1, 0),
            4 to intArrayOf(1, 1, 1, 1),
            5 to intArrayOf(2, 1, 1, 1),
            6 to intArrayOf(2, 2, 1, 1),
            7 to intArrayOf(2, 2, 2, 1),
            8 to intArrayOf(2, 2, 2, 2),
            9 to intArrayOf(3, 2, 2, 2),
            47 to intArrayOf(12, 12, 12, 11),
            48 to intArrayOf(12, 12, 12, 12)
        )
        for ((n, expectedCounts) in expected) {
            val rects = WallLayout.layout(List(n) { 1f })
            val counts = IntArray(4)
            for (r in rects) counts[r.wall]++
            assertEquals("counts for n=" + n, expectedCounts.toList(), counts.toList())
            // 各墙照片在输出中连续且按 0,1,2,3 顺序分块
            var lastWall = 0
            for (r in rects) {
                assertTrue("wall order regressed for n=" + n, r.wall >= lastWall)
                lastWall = r.wall
            }
        }
    }

    @Test
    fun tieBreak_prefersFewerEmptyCells_2x2ForFourWidePhotos() {
        // 每面墙 4 张 aspect=1.5：cols=2(2x2, 0 空) 与 cols=3(2x3, 2 空) 面积相同，应选 2x2
        val rects = WallLayout.layout(List(16) { 1.5f })
        assertEquals(16, rects.size)
        val cellW = (RoomSpec.SAFE_WIDTH - RoomSpec.CARD_GAP) / 2f
        val cellH = (RoomSpec.SAFE_HEIGHT - RoomSpec.CARD_GAP) / 2f
        val safeLeft = -RoomSpec.SAFE_WIDTH / 2f
        val safeTop = RoomSpec.SAFE_CENTER_V + RoomSpec.SAFE_HEIGHT / 2f
        for (wall in 0 until 4) {
            for (k in 0 until 4) {
                val r = rects[wall * 4 + k]
                assertEquals(wall, r.wall)
                val row = k / 2
                val col = k % 2
                val expU = safeLeft + col * (cellW + RoomSpec.CARD_GAP) + cellW / 2f
                val expV = safeTop - row * (cellH + RoomSpec.CARD_GAP) - cellH / 2f
                assertEquals("wall " + wall + " k " + k + " u", expU, r.u, eps)
                assertEquals("wall " + wall + " k " + k + " v", expV, r.v, eps)
                assertEquals("wall " + wall + " k " + k + " w", cellH * 1.5f, r.width, eps)
                assertEquals("wall " + wall + " k " + k + " h", cellH, r.height, eps)
            }
        }
    }

    @Test
    fun maximizeArea_prefersSingleRowForFourSquarePhotos() {
        // 每面墙 4 张 aspect=1：1x4 每张 1.015x1.015（合计 4.12）大于 2x2 的 4x0.71^2（2.016）
        val rects = WallLayout.layout(List(16) { 1f })
        val card = (RoomSpec.SAFE_WIDTH - 3 * RoomSpec.CARD_GAP) / 4f
        for (k in 0 until 4) {
            val r = rects[k]
            assertEquals("k=" + k + " v", RoomSpec.SAFE_CENTER_V, r.v, eps)
            assertEquals("k=" + k + " w", card, r.width, eps)
            assertEquals("k=" + k + " h", card, r.height, eps)
        }
        assertEquals(-RoomSpec.SAFE_WIDTH / 2f + card / 2f, rects[0].u, eps)
        for (k in 1 until 4) {
            assertEquals("k=" + k + " spacing", rects[k - 1].u + card + RoomSpec.CARD_GAP, rects[k].u, eps)
        }
    }

    @Test
    fun singlePhotoOnWall_isCenteredInSafeArea() {
        val rect = WallLayout.layout(listOf(1.5f)).single()
        assertEquals(0, rect.wall)
        assertEquals(0f, rect.u, eps)
        assertEquals(RoomSpec.SAFE_CENTER_V, rect.v, eps)
        assertEquals(1.5f, rect.width / rect.height, 1e-4f)
        // cell 为整个安全区，aspect 1.5 < 4.3/1.5 → 高度占满安全区
        assertEquals(RoomSpec.SAFE_HEIGHT, rect.height, eps)
        assertEquals(RoomSpec.SAFE_HEIGHT * 1.5f, rect.width, eps)
    }
}
