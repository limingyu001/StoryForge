package com.storyforge.lite.space

import kotlin.math.abs

/** 单张照片在墙面安全区内的摆放矩形（墙面局部坐标，单位米）。 */
data class PhotoRect(val wall: Int, val u: Float, val v: Float, val width: Float, val height: Float)

/**
 * 把照片按添加顺序均衡分配到四面墙，并在每面墙的安全区内自动选择卡片总面积最大的网格。
 *
 * 墙面局部坐标 (u, v) 以眼高处的墙面中心为原点：u 沿观察者面向该墙时的右方向，v 向上。
 * 每面墙安全区为 u ∈ [-SAFE_WIDTH/2, +SAFE_WIDTH/2]，
 * v ∈ [SAFE_CENTER_V - SAFE_HEIGHT/2, SAFE_CENTER_V + SAFE_HEIGHT/2]。
 */
object WallLayout {
    private const val TIE_RELATIVE_EPS = 1e-5f

    fun layout(aspects: List<Float>): List<PhotoRect> {
        val n = aspects.size
        require(n <= RoomSpec.MAX_PHOTOS) {
            "Too many photos: $n (max ${RoomSpec.MAX_PHOTOS})"
        }
        if (n == 0) return emptyList()

        val sanitized = FloatArray(n) { i -> sanitizeAspect(aspects[i]) }
        val result = ArrayList<PhotoRect>(n)
        val base = n / 4
        val extra = n % 4
        var start = 0
        for (wall in 0 until 4) {
            val count = base + if (wall < extra) 1 else 0
            if (count > 0) {
                layoutWall(
                    wall, sanitized, start, count,
                    RoomSpec.SAFE_WIDTH, RoomSpec.SAFE_HEIGHT, RoomSpec.SAFE_CENTER_V, result
                )
            }
            start += count
        }
        return result
    }

    /**
     * 单面照片墙：全部照片按添加顺序排布在 0 号墙（正面墙）的相片安全区内，
     * 使用与 [layout] 相同的“网格面积最大 + 更紧凑”策略，不重叠、不出安全区、保持宽高比。
     */
    fun layoutSingleWall(aspects: List<Float>): List<PhotoRect> {
        val n = aspects.size
        require(n <= RoomSpec.MAX_PHOTOS) {
            "Too many photos: $n (max ${RoomSpec.MAX_PHOTOS})"
        }
        if (n == 0) return emptyList()
        val sanitized = FloatArray(n) { i -> sanitizeAspect(aspects[i]) }
        val result = ArrayList<PhotoRect>(n)
        layoutWall(
            0, sanitized, 0, n,
            RoomSpec.GALLERY_SAFE_WIDTH, RoomSpec.GALLERY_SAFE_HEIGHT, RoomSpec.GALLERY_SAFE_CENTER_V, result
        )
        return result
    }

    /**
     * 在保持每张卡片中心与宽高比的前提下，按最大宽高等比缩小超出上限的墙面卡片。
     * 用于稀疏页（1–2 张素材）避免墙面卡比进入后的中央大屏还大；命中矩形与渲染共用返回结果。
     */
    fun limitCardSize(rects: List<PhotoRect>, maxWidth: Float, maxHeight: Float): List<PhotoRect> {
        if (rects.isEmpty()) return rects
        val wCap = if (maxWidth > 0f && maxWidth.isFinite()) maxWidth else Float.POSITIVE_INFINITY
        val hCap = if (maxHeight > 0f && maxHeight.isFinite()) maxHeight else Float.POSITIVE_INFINITY
        return rects.map { r ->
            if (r.width <= 0f || r.height <= 0f) {
                r
            } else {
                val scale = minOf(1f, wCap / r.width, hCap / r.height)
                if (scale < 0.9999f) r.copy(width = r.width * scale, height = r.height * scale) else r
            }
        }
    }

    /** 把宽高比限制在 [0.2, 5.0]，非法值按 1.0；供展台排布等复用。 */
    fun sanitizeAspect(aspect: Float): Float = when {
        !aspect.isFinite() || aspect <= 0f -> 1f
        aspect < 0.2f -> 0.2f
        aspect > 5f -> 5f
        else -> aspect
    }

    private fun layoutWall(
        wall: Int,
        aspects: FloatArray,
        start: Int,
        count: Int,
        safeW: Float,
        safeH: Float,
        safeCenterV: Float,
        out: MutableList<PhotoRect>
    ) {
        val gap = RoomSpec.CARD_GAP

        var bestCols = 1
        var bestRows = count
        var bestCellW = safeW
        var bestCellH = safeH
        var bestArea = -1f
        var bestEmpty = Int.MAX_VALUE

        for (cols in 1..count) {
            val rows = (count + cols - 1) / cols
            val cellW = (safeW - (cols - 1) * gap) / cols
            val cellH = (safeH - (rows - 1) * gap) / rows
            if (cellW <= 0f || cellH <= 0f) continue

            var area = 0f
            for (k in 0 until count) {
                val a = aspects[start + k]
                val w: Float
                val h: Float
                if (a >= cellW / cellH) {
                    w = cellW
                    h = cellW / a
                } else {
                    h = cellH
                    w = cellH * a
                }
                area += w * h
            }
            val empty = cols * rows - count
            val better = if (bestArea < 0f) {
                true
            } else if (approxEqual(area, bestArea)) {
                empty < bestEmpty || (empty == bestEmpty && cols < bestCols)
            } else {
                area > bestArea
            }
            if (better) {
                bestCols = cols
                bestRows = rows
                bestCellW = cellW
                bestCellH = cellH
                bestArea = area
                bestEmpty = empty
            }
        }
        check(bestRows * bestCols >= count) { "Invalid grid for wall $wall" }

        val safeLeft = -safeW / 2f
        val safeTop = safeCenterV + safeH / 2f
        for (k in 0 until count) {
            val row = k / bestCols
            val col = k % bestCols
            val centerU = safeLeft + col * (bestCellW + gap) + bestCellW / 2f
            val centerV = safeTop - row * (bestCellH + gap) - bestCellH / 2f
            val a = aspects[start + k]
            val w: Float
            val h: Float
            if (a >= bestCellW / bestCellH) {
                w = bestCellW
                h = bestCellW / a
            } else {
                h = bestCellH
                w = bestCellH * a
            }
            out.add(PhotoRect(wall, centerU, centerV, w, h))
        }
    }

    private fun approxEqual(a: Float, b: Float): Boolean {
        val scale = maxOf(abs(a), abs(b))
        return abs(a - b) < TIE_RELATIVE_EPS * scale
    }
}
