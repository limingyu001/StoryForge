package com.storyforge.lite.space

import kotlin.math.abs
import kotlin.math.atan
import kotlin.math.hypot
import kotlin.math.max
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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
    fun orbitTiles_ring0StaysClearOfHoloPanelSector() {
        val aspects = List(40) { 1f }
        val tiles = FocusLayout.orbitTiles(aspects, 0)
        val holoLeft = FocusLayout.HOLO_CENTER_U - FocusLayout.HOLO_WIDTH / 2f
        val maxAllowedU = FocusLayout.RING_RX[0] *
            kotlin.math.cos(Math.toRadians(FocusLayout.INNER_ARC_START_DEG.toDouble())).toFloat()
        for (t in tiles.filter { it.ring == 0 }) {
            assertTrue("ring0 tile should stay left of holo panel: u=" + t.u, t.u + t.width * 0.5f <= holoLeft + eps)
            assertTrue("ring0 tile within inner arc sector: u=" + t.u, t.u <= maxAllowedU + eps)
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
    fun stageGeometry_holoPanelAndBackButtonClearOfHeroAndRings() {
        // 全息面板在英雄照片右侧，与最大英雄宽度留有空隙
        val holoLeft = FocusLayout.HOLO_CENTER_U - FocusLayout.HOLO_WIDTH / 2f
        assertTrue(holoLeft > FocusLayout.HERO_MAX_WIDTH / 2f + 0.04f)
        // 返回按钮在英雄照片下方
        val backTop = FocusLayout.BACK_CENTER_V + FocusLayout.BACK_BUTTON_HEIGHT / 2f
        assertTrue(backTop < -FocusLayout.HERO_MAX_HEIGHT / 2f - 0.15f)
        // 内圈最大缩略图的下缘仍在返回按钮上方
        val innerRingBottom = -FocusLayout.RING_RY[0] - FocusLayout.RING_MAX_TILE[0] / 2f
        assertTrue(innerRingBottom > backTop)
        // 三条轨道按半径递增且向墙内错开
        for (i in 1 until 3) {
            assertTrue(FocusLayout.RING_RX[i] > FocusLayout.RING_RX[i - 1])
            assertTrue(FocusLayout.RING_RY[i] > FocusLayout.RING_RY[i - 1])
            assertTrue(FocusLayout.RING_DEPTH[i] > FocusLayout.RING_DEPTH[i - 1])
        }
        // 整个展台（最外圈 + 全息面板 + 返回按钮）都在舒适视野内（最小垂直半视场 37.5°）
        val maxHalfFov = 37.5f
        val outerRight = FocusLayout.RING_RX[2] + FocusLayout.RING_MAX_TILE[2] / 2f
        val holoRight = FocusLayout.HOLO_CENTER_U + FocusLayout.HOLO_WIDTH / 2f
        val outerTop = FocusLayout.RING_RY[2] + FocusLayout.RING_MAX_TILE[2] / 2f
        val backBottom = abs(FocusLayout.BACK_CENTER_V) + FocusLayout.BACK_BUTTON_HEIGHT / 2f
        for ((label, lateral, vertical) in listOf(
            Triple("ring-right", outerRight, 0f),
            Triple("holo-right", holoRight, 0f),
            Triple("ring-top", 0f, outerTop),
            Triple("back-bottom", 0f, backBottom)
        )) {
            val angle = Math.toDegrees(atan(hypot(lateral.toDouble(), vertical.toDouble()) / FocusLayout.STAGE_DISTANCE).toDouble()).toFloat()
            assertTrue(label + " angle " + angle + " should stay inside half FOV", angle < maxHalfFov)
        }
    }

    @Test
    fun holoLockPanels_areMirroredSideHuds_withLargeAreaClearingHero() {
        // 左右镜像头锁定 HUD：固定距离 1.50m、左右各偏 0.675m、上移 0.017m，半宽高 0.225×0.28125m（宽高比 0.8）
        assertEquals(1.50f, FocusLayout.HOLO_LOCK_DISTANCE, eps)
        assertEquals(-FocusLayout.HOLO_LOCK_U, FocusLayout.HOLO_LOCK_LEFT_U, eps)
        assertEquals(FocusLayout.HOLO_LOCK_U, FocusLayout.HOLO_LOCK_RIGHT_U, eps)
        assertTrue(FocusLayout.HOLO_LOCK_U > FocusLayout.HOLO_LOCK_HALF_W) // 两块面板都在中线两侧，不跨过视野中心
        assertEquals(0.8f, FocusLayout.HOLO_LOCK_HALF_W / FocusLayout.HOLO_LOCK_HALF_H, 0.002f) // 640:800 设计比例
        // 面板内缘在英雄照片左右两缘之外并留出间距（正对展台时不遮挡英雄照片）
        val inner = FocusLayout.HOLO_LOCK_U - FocusLayout.HOLO_LOCK_HALF_W
        val outer = FocusLayout.HOLO_LOCK_U + FocusLayout.HOLO_LOCK_HALF_W
        val heroHalfAtHudDistance = (FocusLayout.HERO_MAX_WIDTH / 2f) * (FocusLayout.HOLO_LOCK_DISTANCE / FocusLayout.STAGE_DISTANCE)
        assertTrue("hud inner " + inner + " should clear hero half " + heroHalfAtHudDistance, inner > heroHalfAtHudDistance + 0.03f)
        // 内缘约 16.7°、外缘约 31.0°，仍在 37.5° 最小半视场内；外上角（最远角）也在 37.5° 内
        val d = FocusLayout.HOLO_LOCK_DISTANCE
        val innerDeg = Math.toDegrees(atan((inner / d).toDouble()).toDouble()).toFloat()
        val outerDeg = Math.toDegrees(atan((outer / d).toDouble()).toDouble()).toFloat()
        val topDeg = Math.toDegrees(atan(((FocusLayout.HOLO_LOCK_V + FocusLayout.HOLO_LOCK_HALF_H) / d).toDouble()).toDouble()).toFloat()
        val cornerDeg = Math.toDegrees(
            atan(hypot((outer / d).toDouble(), ((FocusLayout.HOLO_LOCK_V + FocusLayout.HOLO_LOCK_HALF_H) / d).toDouble())).toDouble()
        ).toFloat()
        assertTrue("hud inner angle " + innerDeg, innerDeg > 16f)
        assertTrue("hud outer angle " + outerDeg, outerDeg < 32f)
        assertTrue("hud top angle " + topDeg, topDeg < 12f)
        assertTrue("holo HUD outer corner angle " + cornerDeg, cornerDeg < 37.5f)
        // 左右两块面板总宽 0.90m（单块 0.45m×0.5625m），显示面积约为旧单栏 0.414m×0.544m 的 2.25 倍
        val totalArea = 2f * (2f * FocusLayout.HOLO_LOCK_HALF_W) * (2f * FocusLayout.HOLO_LOCK_HALF_H)
        val oldLockArea = 0.414f * 0.544f
        assertTrue("two-panel area " + totalArea, totalArea > oldLockArea * 2.2f)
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
}
