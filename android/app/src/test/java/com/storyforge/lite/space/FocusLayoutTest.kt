package com.storyforge.lite.space

import kotlin.math.abs
import kotlin.math.atan
import kotlin.math.hypot
import kotlin.math.max
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FocusLayoutTest {
    private val eps = 1e-4f

    @Test
    fun heroSize_fitsWithinMaxAndKeepsAspect() {
        for (a in listOf(0.2f, 0.5f, 0.75f, 1.0f, 1.4828f, 1.5f, 1.7778f, 3f, 5f)) {
            val s = FocusLayout.heroSize(a)
            assertTrue(s[0] <= FocusLayout.HERO_MAX_WIDTH + eps)
            assertTrue(s[1] <= FocusLayout.HERO_MAX_HEIGHT + eps)
            assertTrue(abs(s[0] / s[1] - a) < 1e-3f * max(1f, a))
            val hitW = abs(s[0] - FocusLayout.HERO_MAX_WIDTH) < 1e-4f
            val hitH = abs(s[1] - FocusLayout.HERO_MAX_HEIGHT) < 1e-4f
            assertTrue("one dimension should hit max for " + a, hitW || hitH)
        }
        val bad = FocusLayout.heroSize(Float.NaN)
        assertEquals(1f, bad[0] / bad[1], eps)
    }

    @Test
    fun heroSize_landscapeAndPortraitHitExpectedEdges() {
        val wide = FocusLayout.heroSize(2f)
        assertEquals(FocusLayout.HERO_MAX_WIDTH, wide[0], eps)
        assertEquals(FocusLayout.HERO_MAX_WIDTH / 2f, wide[1], eps)
        val tall = FocusLayout.heroSize(0.5f)
        assertEquals(FocusLayout.HERO_MAX_HEIGHT, tall[1], eps)
        assertEquals(FocusLayout.HERO_MAX_HEIGHT * 0.5f, tall[0], eps)
    }

    @Test
    fun orbitTiles_noOtherPhotos_orInvalidHero() {
        assertTrue(FocusLayout.orbitTiles(emptyList(), 0).isEmpty())
        assertTrue(FocusLayout.orbitTiles(listOf(1f), 0).isEmpty())
        assertTrue(FocusLayout.orbitTiles(listOf(1f, 1f), -1).isEmpty())
        assertTrue(FocusLayout.orbitTiles(listOf(1f, 1f), 2).isEmpty())
    }

    @Test
    fun orbitTiles_singleOther_sitsLeftOfHero() {
        val t = FocusLayout.orbitTiles(listOf(1f, 1f), 0).single()
        assertEquals(1, t.photoIndex)
        assertEquals(0, t.ring)
        assertEquals(-FocusLayout.RING_RX[0], t.u, eps)
        assertEquals(0f, t.v, 1e-3f)
        assertEquals(FocusLayout.RING_DEPTH[0], t.depth, 0f)
        assertEquals(t.width, t.height, eps)
        assertTrue(t.width <= FocusLayout.RING_MAX_TILE[0] + eps)
    }

    @Test
    fun orbitTiles_allOthersExactlyOnce_andHeroExcluded() {
        val aspects = List(12) { i -> 0.6f + (i % 5) * 0.5f }
        for (hero in listOf(0, 5, 11)) {
            val tiles = FocusLayout.orbitTiles(aspects, hero)
            assertEquals(aspects.size - 1, tiles.size)
            val ids = tiles.map { it.photoIndex }.toSet()
            assertFalse(hero in ids)
            assertEquals(aspects.indices.toSet() - hero, ids)
            for (tile in tiles) {
                val a = WallLayout.sanitizeAspect(aspects[tile.photoIndex])
                assertEquals(a, tile.width / tile.height, 1e-3f * max(1f, a))
                assertTrue(tile.width <= FocusLayout.RING_MAX_TILE[tile.ring] + eps)
                assertTrue(tile.height <= FocusLayout.RING_MAX_TILE[tile.ring] + eps)
                assertEquals(FocusLayout.RING_DEPTH[tile.ring], tile.depth, 0f)
                assertTrue(tile.ring in 0..2)
            }
        }
    }

    @Test
    fun ringCounts_thresholdsAndSums() {
        assertArrayEquals(intArrayOf(0, 0, 0), FocusLayout.ringCounts(0))
        assertArrayEquals(intArrayOf(1, 0, 0), FocusLayout.ringCounts(1))
        assertArrayEquals(intArrayOf(16, 0, 0), FocusLayout.ringCounts(16))
        val c17 = FocusLayout.ringCounts(17)
        assertEquals(17, c17.sum())
        assertTrue(c17[0] > 0 && c17[1] > 0 && c17[2] == 0)
        val c40 = FocusLayout.ringCounts(40)
        assertEquals(40, c40.sum())
        assertEquals(0, c40[2])
        assertTrue(c40[0] > 0 && c40[1] > 0)
        val c41 = FocusLayout.ringCounts(41)
        assertEquals(41, c41.sum())
        assertTrue(c41.all { it > 0 })
        val c47 = FocusLayout.ringCounts(47)
        assertEquals(47, c47.sum())
        assertTrue(c47.all { it > 0 })
        for (n in 1..47) {
            val c = FocusLayout.ringCounts(n)
            assertEquals(n, c.sum())
            assertTrue(c[0] > 0)
            if (n > 16) assertTrue(c[1] > 0)
            if (n > 40) assertTrue(c[2] > 0)
        }
    }

    @Test
    fun orbitTiles_48Photos_allPresent_andAllRingsUsed() {
        val aspects = List(48) { i -> if (i % 3 == 0) 1f else if (i % 3 == 1) 4f / 3f else 3f / 4f }
        val tiles = FocusLayout.orbitTiles(aspects, 7)
        assertEquals(47, tiles.size)
        assertEquals(47, tiles.map { it.photoIndex }.toSet().size)
        assertFalse(tiles.any { it.photoIndex == 7 })
        assertTrue(tiles.any { it.ring == 0 } && tiles.any { it.ring == 1 } && tiles.any { it.ring == 2 })
        assertEquals(tiles, FocusLayout.orbitTiles(aspects, 7))
    }

    @Test
    fun orbitTiles_allRingsStayClearOfAnalysisZoneAndInsideView() {
        val zoneLeft = FocusLayout.ANALYSIS_ZONE_U - FocusLayout.ANALYSIS_ZONE_HALF_W
        val maxHalfHorizontalTan = 0.7813f // 手持竖屏约 38° 水平半视场
        val maxVerticalDeg = 37.5f
        for (n in listOf(1, 2, 3, 5, 10, 15, 16, 17, 24, 31, 40, 41, 47)) {
            val aspects = List(n + 1) { i ->
                when (i % 3) {
                    0 -> 9f / 16f
                    1 -> 16f / 9f
                    else -> 1f
                }
            }
            val tiles = FocusLayout.orbitTiles(aspects, 0)
            assertEquals(n, tiles.size)
            for (t in tiles) {
                val rightEdge = t.u + t.width * 0.5f
                assertTrue("tile crosses analysis reserved zone for N=" + n + ": right=" + rightEdge + " zoneLeft=" + zoneLeft, rightEdge <= zoneLeft - 0.01f)
                val lateral = abs(t.u) + t.width * 0.5f
                assertTrue("tile lateral angle out of handheld FOV for N=" + n, atan((lateral / FocusLayout.STAGE_DISTANCE).toDouble()) <= atan(maxHalfHorizontalTan.toDouble()))
                val vertical = abs(t.v) + t.height * 0.5f
                val verticalDeg = Math.toDegrees(atan((vertical / FocusLayout.STAGE_DISTANCE).toDouble()).toDouble()).toFloat()
                assertTrue("tile vertical angle " + verticalDeg + " out of FOV for N=" + n, verticalDeg < maxVerticalDeg)
            }
        }
    }

    @Test
    fun orbitTiles_boundingCirclesDoNotOverlap_squarePhotos() {
        val cases = listOf(2, 3, 5, 10, 16, 17, 24, 31, 40, 41, 47)
        for (n in cases) {
            val aspects = List(n + 1) { 1f }
            val tiles = FocusLayout.orbitTiles(aspects, 0)
            assertEquals(n, tiles.size)
            for (i in tiles.indices) {
                for (j in i + 1 until tiles.size) {
                    val a = tiles[i]
                    val b = tiles[j]
                    if (a.ring != b.ring) continue
                    val dist = hypot((a.u - b.u).toDouble(), (a.v - b.v).toDouble()).toFloat()
                    val sumR = (max(a.width, a.height) + max(b.width, b.height)) * 0.5f
                    assertTrue("tiles overlap in ring " + a.ring + " for N=" + n + ": dist=" + dist + " sumR=" + sumR, dist >= sumR * 0.97f)
                }
            }
        }
    }

    @Test
    fun stageGeometry_heroOrbitButtonsAndAnalysisZoneDoNotOverlap() {
        val heroHalfW = FocusLayout.HERO_MAX_WIDTH / 2f
        val heroHalfH = FocusLayout.HERO_MAX_HEIGHT / 2f
        val heroTop = FocusLayout.HERO_CENTER_UP + heroHalfH
        val heroBottom = FocusLayout.HERO_CENTER_UP - heroHalfH
        val zoneLeft = FocusLayout.ANALYSIS_ZONE_U - FocusLayout.ANALYSIS_ZONE_HALF_W
        // 英雄大屏不进入右侧分析牌预留区
        assertTrue("hero should clear analysis zone", heroHalfW < zoneLeft - 0.04f)
        // 内圈缩略图内缘在英雄四周之外
        val innerTopInner = FocusLayout.RING_RY[0] - FocusLayout.RING_MAX_TILE[0] / 2f
        val innerBottomInner = -FocusLayout.RING_RY[0] + FocusLayout.RING_MAX_TILE[0] / 2f
        val innerLeftInner = -FocusLayout.RING_RX[0] + FocusLayout.RING_MAX_TILE[0] / 2f
        assertTrue("inner ring top should clear hero top", innerTopInner > heroTop + 0.02f)
        assertTrue("inner ring bottom should clear hero bottom", innerBottomInner < heroBottom - 0.02f)
        assertTrue("inner ring left should clear hero left", innerLeftInner < -heroHalfW - 0.02f)
        // 按钮牌在英雄与全部轨道下方
        val backTop = FocusLayout.BACK_CENTER_V + FocusLayout.BACK_BUTTON_HEIGHT / 2f
        assertTrue("buttons should clear hero bottom", backTop < heroBottom - 0.1f)
        for (ring in 0..2) {
            val ringBottom = -FocusLayout.RING_RY[ring] - FocusLayout.RING_MAX_TILE[ring] / 2f
            assertTrue("ring " + ring + " bottom should clear buttons", backTop < ringBottom - 0.02f)
        }
        // 三条轨道半径递增且向墙内错开
        for (i in 1 until 3) {
            assertTrue(FocusLayout.RING_RX[i] > FocusLayout.RING_RX[i - 1])
            assertTrue(FocusLayout.RING_RY[i] > FocusLayout.RING_RY[i - 1])
            assertTrue(FocusLayout.RING_DEPTH[i] > FocusLayout.RING_DEPTH[i - 1])
        }
        // 所有环绕轨道（260° 弧端点最大 u）都在分析牌预留区左侧
        val cosStart = kotlin.math.cos(Math.toRadians(FocusLayout.INNER_ARC_START_DEG.toDouble())).toFloat()
        for (ring in 0..2) {
            val ringRight = FocusLayout.RING_RX[ring] * cosStart + FocusLayout.RING_MAX_TILE[ring] / 2f
            assertTrue("ring " + ring + " right edge " + ringRight + " should clear analysis zone " + zoneLeft, ringRight < zoneLeft - 0.02f)
        }
        // 整个展台（英雄、轨道、按钮、分析牌预留区）不超出头显/手持的最小视野
        val maxHorizontalDeg = 38f
        val maxVerticalDeg = 37.5f
        val analysisRight = FocusLayout.ANALYSIS_ZONE_U + FocusLayout.ANALYSIS_ZONE_HALF_W
        val maxLateral = maxOf(
            FocusLayout.RING_RX[2] + FocusLayout.RING_MAX_TILE[2] / 2f,
            heroHalfW,
            analysisRight,
            FocusLayout.BACK_BUTTON_CENTER_U * -1f + FocusLayout.BACK_BUTTON_WIDTH / 2f
        )
        val lateralDeg = Math.toDegrees(atan((maxLateral / FocusLayout.STAGE_DISTANCE).toDouble()).toDouble()).toFloat()
        assertTrue("lateral angle " + lateralDeg + " should stay inside " + maxHorizontalDeg, lateralDeg < maxHorizontalDeg)
        val maxVertical = maxOf(
            FocusLayout.RING_RY[2] + FocusLayout.RING_MAX_TILE[2] / 2f,
            heroTop,
            abs(FocusLayout.BACK_CENTER_V) + FocusLayout.BACK_BUTTON_HEIGHT / 2f,
            abs(FocusLayout.ANALYSIS_ZONE_V) + FocusLayout.ANALYSIS_ZONE_HALF_H
        )
        val verticalDeg = Math.toDegrees(atan((maxVertical / FocusLayout.STAGE_DISTANCE).toDouble()).toDouble()).toFloat()
        assertTrue("vertical angle " + verticalDeg + " should stay inside " + maxVerticalDeg, verticalDeg < maxVerticalDeg)
    }

    @Test
    fun heroIsClearlyLargerThanCappedWallCardOnScreen() {
        val wallDist = RoomSpec.WALL_HALF - RoomSpec.CARD_OFFSET
        val heroDist = FocusLayout.STAGE_DISTANCE
        fun angularDeg(size: Float, dist: Float): Float =
            (2.0 * Math.toDegrees(atan((size * 0.5 / dist).toDouble()))).toFloat()
        // 横屏 16:9：稀疏页墙面卡片会被限制到 1.60m 宽 @2.46m，中央大屏 1.42m @1.55m 视角明显更大
        val wallLand = WallLayout.limitCardSize(
            WallLayout.layoutSingleWall(listOf(16f / 9f)),
            RoomSpec.WALL_CARD_MAX_WIDTH, RoomSpec.WALL_CARD_MAX_HEIGHT,
        ).single()
        assertTrue(wallLand.width <= RoomSpec.WALL_CARD_MAX_WIDTH + eps)
        assertTrue(wallLand.height <= RoomSpec.WALL_CARD_MAX_HEIGHT + eps)
        val heroLand = FocusLayout.heroSize(16f / 9f)
        val heroLandDeg = angularDeg(heroLand[0], heroDist)
        val wallLandDeg = angularDeg(wallLand.width, wallDist)
        assertTrue("hero landscape $heroLandDeg° should clearly exceed wall $wallLandDeg°", heroLandDeg > wallLandDeg + 8f)
        // 竖屏 9:16：墙面上限 1.20m 高 @2.46m，中央大屏 1.26m 高 @1.55m 视角明显更大
        val wallPort = WallLayout.limitCardSize(
            WallLayout.layoutSingleWall(listOf(9f / 16f)),
            RoomSpec.WALL_CARD_MAX_WIDTH, RoomSpec.WALL_CARD_MAX_HEIGHT,
        ).single()
        val heroPort = FocusLayout.heroSize(9f / 16f)
        val heroPortDeg = angularDeg(heroPort[1], heroDist)
        val wallPortDeg = angularDeg(wallPort.height, wallDist)
        assertTrue("hero portrait $heroPortDeg° should clearly exceed wall $wallPortDeg°", heroPortDeg > wallPortDeg + 10f)
        // 12 项满页卡片不会被上限误缩
        val wallPage = WallLayout.limitCardSize(
            WallLayout.layoutSingleWall(List(12) { 16f / 9f }),
            RoomSpec.WALL_CARD_MAX_WIDTH, RoomSpec.WALL_CARD_MAX_HEIGHT,
        )
        assertEquals(12, wallPage.size)
        assertTrue(wallPage.all { it.width < 1.5f && it.height < 1f })
    }

    @Test
    fun morphProgress_delaysStartButAllFinishTogether() {
        // 无延迟：线性映射
        assertEquals(0f, FocusLayout.morphProgress(0f, 0f), 1e-6f)
        assertEquals(0.35f, FocusLayout.morphProgress(0.35f, 0f), 1e-6f)
        assertEquals(1f, FocusLayout.morphProgress(1f, 0f), 1e-6f)
        // 有延迟：延迟前保持 0，终点仍为 1
        val d = 0.18f
        assertEquals(0f, FocusLayout.morphProgress(0.05f, d), 1e-6f)
        assertEquals(0f, FocusLayout.morphProgress(d, d), 1e-6f)
        assertEquals(0f, FocusLayout.morphProgress(-1f, d), 1e-6f)
        assertEquals(1f, FocusLayout.morphProgress(1f, d), 1e-6f)
        assertEquals(0.5f, FocusLayout.morphProgress(0.59f, d), 1e-5f) // (0.59-0.18)/0.82
        assertTrue(FocusLayout.morphProgress(0.3f, 0f) > FocusLayout.morphProgress(0.3f, d))
        // 单调递增
        var prev = 0f
        for (i in 0..100) {
            val v = FocusLayout.morphProgress(i / 100f, d)
            assertTrue(v >= prev)
            prev = v
        }
        // 非有限与越界输入安全
        assertEquals(0f, FocusLayout.morphProgress(Float.NaN, 0.1f), 0f)
        assertEquals(1f, FocusLayout.morphProgress(1f, Float.NaN), 1e-6f)
        assertEquals(0.5f, FocusLayout.morphProgress(0.5f, -5f), 1e-6f) // 负延迟按 0
        assertEquals(0.5f, FocusLayout.morphProgress(0.95f, 5f), 1e-5f) // 延迟上限 0.9 → (0.95-0.9)/0.1
    }

    @Test
    fun orbitDelay_isDeterministicAndBounded() {
        for (ring in 0..2) {
            for (idx in 0 until 64) {
                val d = FocusLayout.orbitDelay(ring, idx)
                assertTrue("delay out of range: " + d, d >= 0.04f - 1e-6f && d <= 0.18f + 1e-6f)
                assertEquals(d, FocusLayout.orbitDelay(ring, idx), 0f)
            }
        }
        assertEquals(0f, FocusLayout.MORPH_HERO_DELAY, 0f)
        assertTrue(FocusLayout.orbitDelay(0, 0) != FocusLayout.orbitDelay(0, 1))
        assertTrue(FocusLayout.orbitDelay(0, -3) in 0.04f..0.18f)
    }

    @Test
    fun stageButtons_fiveAcrossClearRingsHeroZoneAndFov() {
        val centers = floatArrayOf(
            FocusLayout.BACK_BUTTON_CENTER_U,
            FocusLayout.PLAY_BUTTON_CENTER_U,
            FocusLayout.AUTO_CUT_BUTTON_CENTER_U,
            FocusLayout.VIEW_RENDER_BUTTON_CENTER_U,
            FocusLayout.OPEN_EDIT_BUTTON_CENTER_U,
        )
        val names = listOf("back", "play", "autoCut", "viewRender", "openEdit")
        for (i in centers.indices) {
            assertTrue(names[i] + " center order", i == 0 || centers[i] > centers[i - 1])
            val left = centers[i] - FocusLayout.STAGE_BUTTON_WIDTH / 2f
            val right = centers[i] + FocusLayout.STAGE_BUTTON_WIDTH / 2f
            if (i > 0) {
                val prevRight = centers[i - 1] + FocusLayout.STAGE_BUTTON_WIDTH / 2f
                assertTrue(names[i] + " overlaps previous button", left > prevRight + 0.005f)
            }
            val lateral = maxOf(abs(left), abs(right))
            val lateralDeg = Math.toDegrees(atan((lateral / FocusLayout.STAGE_DISTANCE).toDouble()).toDouble()).toFloat()
            assertTrue(names[i] + " lateral angle " + lateralDeg, lateralDeg < 38f)
            val top = FocusLayout.STAGE_BUTTON_ROW_V + FocusLayout.STAGE_BUTTON_HEIGHT / 2f
            val bottom = FocusLayout.STAGE_BUTTON_ROW_V - FocusLayout.STAGE_BUTTON_HEIGHT / 2f
            val zoneBottom = FocusLayout.ANALYSIS_ZONE_V - FocusLayout.ANALYSIS_ZONE_HALF_H
            assertTrue(names[i] + " overlaps analysis zone vertically", top < zoneBottom - 0.05f)
            for (ring in 0..2) {
                val ringBottom = -FocusLayout.RING_RY[ring] - FocusLayout.RING_MAX_TILE[ring] / 2f
                assertTrue(names[i] + " overlaps ring " + ring, top < ringBottom - 0.02f)
            }
            val verticalDeg = Math.toDegrees(atan((abs(bottom) / FocusLayout.STAGE_DISTANCE).toDouble()).toDouble()).toFloat()
            assertTrue(names[i] + " vertical angle " + verticalDeg, verticalDeg < 37.5f)
        }
    }

    @Test
    fun analysisCardAndStartButtonStayInsideReservedZoneAndClearOfHero() {
        val zoneLeft = FocusLayout.ANALYSIS_ZONE_U - FocusLayout.ANALYSIS_ZONE_HALF_W
        val zoneRight = FocusLayout.ANALYSIS_ZONE_U + FocusLayout.ANALYSIS_ZONE_HALF_W
        val zoneTop = FocusLayout.ANALYSIS_ZONE_V + FocusLayout.ANALYSIS_ZONE_HALF_H
        val zoneBottom = FocusLayout.ANALYSIS_ZONE_V - FocusLayout.ANALYSIS_ZONE_HALF_H
        val heroRight = FocusLayout.HERO_MAX_WIDTH / 2f
        val cardLeft = FocusLayout.ANALYSIS_CARD_CENTER_U - FocusLayout.ANALYSIS_CARD_HALF_W
        val cardRight = FocusLayout.ANALYSIS_CARD_CENTER_U + FocusLayout.ANALYSIS_CARD_HALF_W
        val cardTop = FocusLayout.ANALYSIS_CARD_CENTER_V + FocusLayout.ANALYSIS_CARD_HALF_H
        val cardBottom = FocusLayout.ANALYSIS_CARD_CENTER_V - FocusLayout.ANALYSIS_CARD_HALF_H
        assertTrue(cardLeft > heroRight + 0.04f)
        assertTrue(cardLeft >= zoneLeft - eps && cardRight <= zoneRight + eps)
        assertTrue(cardBottom >= zoneBottom - eps && cardTop <= zoneTop + eps)

        val buttonLeft = FocusLayout.ANALYSIS_BUTTON_CENTER_U - FocusLayout.ANALYSIS_BUTTON_WIDTH / 2f
        val buttonRight = FocusLayout.ANALYSIS_BUTTON_CENTER_U + FocusLayout.ANALYSIS_BUTTON_WIDTH / 2f
        val buttonTop = FocusLayout.ANALYSIS_BUTTON_CENTER_V + FocusLayout.ANALYSIS_BUTTON_HEIGHT / 2f
        val buttonBottom = FocusLayout.ANALYSIS_BUTTON_CENTER_V - FocusLayout.ANALYSIS_BUTTON_HEIGHT / 2f
        assertTrue(buttonLeft >= zoneLeft - eps && buttonRight <= zoneRight + eps)
        assertTrue(buttonBottom >= zoneBottom - eps && buttonTop <= zoneTop + eps)
        assertTrue("card/button overlap", buttonTop < cardBottom - 0.01f)
        val maxLateralDeg = Math.toDegrees(
            atan((maxOf(abs(cardLeft), abs(cardRight), abs(buttonLeft), abs(buttonRight)) / FocusLayout.STAGE_DISTANCE).toDouble())
        ).toFloat()
        assertTrue(maxLateralDeg < 38f)
    }

    @Test
    fun statusBoard_sitsBelowRecenterPlaque_andRowsFillHeaderRegion() {
        val wall = RoomSpec.STATUS_WALL
        assertEquals(1, wall)
        val boardTop = RoomSpec.STATUS_CENTER_V + RoomSpec.STATUS_HALF_H
        val boardBottom = RoomSpec.STATUS_CENTER_V - RoomSpec.STATUS_HALF_H
        val plaqueBottom = RoomSpec.PLAQUE_CENTER_V - RoomSpec.PLAQUE_HALF_H
        assertTrue("status board overlaps recenter plaque", boardTop < plaqueBottom - 0.2f)
        assertTrue(boardBottom > RoomSpec.FLOOR_Y + 0.3f)
        assertTrue(RoomSpec.STATUS_CENTER_U - RoomSpec.STATUS_HALF_W > -RoomSpec.WALL_HALF)
        assertTrue(RoomSpec.STATUS_CENTER_U + RoomSpec.STATUS_HALF_W < RoomSpec.WALL_HALF)
        for (count in 1..6) {
            val layout = RoomSpec.statusRowsLayout(count)!!
            assertTrue(layout.rowHeight > 0f)
            var prevTop = boardTop
            for (i in 0 until count) {
                val r = RoomSpec.statusRowRect(i, count)!!
                assertEquals(wall, r.wall)
                val top = r.v + r.height / 2f
                val bottom = r.v - r.height / 2f
                assertTrue("row " + i + "/" + count + " above header", top <= prevTop + eps)
                assertTrue("row " + i + "/" + count + " inside board", bottom >= boardBottom - eps)
                assertEquals(layout.rowHeight, r.height, eps)
                prevTop = bottom
            }
        }
        assertNull(RoomSpec.statusRowRect(0, 0))
        assertNull(RoomSpec.statusRowRect(2, 2))
    }
}
