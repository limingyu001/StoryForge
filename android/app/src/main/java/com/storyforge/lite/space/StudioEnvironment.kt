package com.storyforge.lite.space

import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * 程序化生成的工作室房间 cubemap（纯 Kotlin/JVM，无 Android 依赖、无外部美术素材、确定性）：
 * - 正面 -Z 墙保持温暖素净（素材墙）；身后 +Z 墙有门（门框、门板、把手），与 RoomSpec 的门矩形一致；
 * - 左墙 -X 有窗户（窗框/窗棂/窗帘/窗外天光与绿意），地面有阳光投影；
 * - 右墙 +X 有书桌（桌面、抽屉柜、桌腿）、台灯、书本与杯子，墙上有海报和挂钟；
 * - 左侧窗边有绿植，地面有木地板、地毯与门垫，天花板有暖白顶面。
 *
 * 六面顺序 +X, -X, +Y, -Y, +Z, -Z；第 0 行对应 t=0（OpenGL cubemap 约定）。
 */
object StudioEnvironment {
    const val SIZE = 512
    const val FACE_COUNT = 6
    const val VERSION = 1
    const val CACHE_FILE_NAME = "studio_room_v1_512.rgba"

    const val DOOR_CENTER_X = 0.35f
    const val DOOR_HALF_WIDTH = 0.46f
    const val DOOR_BOTTOM_Y = -1.6f
    const val DOOR_TOP_Y = 0.45f

    private const val SURF_WALL_X = 0
    private const val SURF_WALL_Z = 1
    private const val SURF_FLOOR = 2
    private const val SURF_CEILING = 3
    private const val INF = Float.POSITIVE_INFINITY

    fun generate(
        size: Int = SIZE,
        roomHalf: Float = 2.5f,
        floorY: Float = -1.6f,
        ceilY: Float = 1.2f,
    ): Array<ByteArray> = Array(FACE_COUNT) { face -> buildFace(face, size, roomHalf, floorY, ceilY) }

    fun generateFace(
        face: Int,
        size: Int,
        roomHalf: Float = 2.5f,
        floorY: Float = -1.6f,
        ceilY: Float = 1.2f,
    ): ByteArray {
        require(face in 0 until FACE_COUNT) { "face out of range: " + face }
        return buildFace(face, size, roomHalf, floorY, ceilY)
    }

    /** 按 OpenGL cubemap 规则从六面数据采样方向 (dx,dy,dz)，返回 [r,g,b,a]（0..255）。 */
    fun sample(faces: Array<ByteArray>, size: Int, dx: Float, dy: Float, dz: Float): IntArray? {
        if (size <= 0 || faces.size != FACE_COUNT) return null
        if (!dx.isFinite() || !dy.isFinite() || !dz.isFinite()) return null
        if (dx == 0f && dy == 0f && dz == 0f) return null
        val ax = abs(dx)
        val ay = abs(dy)
        val az = abs(dz)
        val face: Int
        val sc: Float
        val tc: Float
        if (ax >= ay && ax >= az) {
            if (dx > 0f) { face = 0; sc = -dz; tc = -dy } else { face = 1; sc = dz; tc = -dy }
        } else if (ay >= az) {
            if (dy > 0f) { face = 2; sc = dx; tc = dz } else { face = 3; sc = dx; tc = -dz }
        } else {
            if (dz > 0f) { face = 4; sc = dx; tc = -dy } else { face = 5; sc = -dx; tc = -dy }
        }
        val data = faces[face]
        if (data.size < size * size * 4) return null
        val invMa = 1f / maxOf(ax, ay, az)
        val s = (sc * invMa + 1f) * 0.5f
        val t = (tc * invMa + 1f) * 0.5f
        var col = floor(s * size).toInt()
        var row = floor(t * size).toInt()
        if (col < 0) col = 0 else if (col >= size) col = size - 1
        if (row < 0) row = 0 else if (row >= size) row = size - 1
        val idx = (row * size + col) * 4
        return intArrayOf(
            data[idx].toInt() and 0xFF,
            data[idx + 1].toInt() and 0xFF,
            data[idx + 2].toInt() and 0xFF,
            data[idx + 3].toInt() and 0xFF,
        )
    }

    private fun buildFace(face: Int, size: Int, roomHalf: Float, floorY: Float, ceilY: Float): ByteArray {
        require(size in 1..4096) { "size out of range: " + size }
        require(roomHalf > 0f && floorY < 0f && ceilY > 0f) {
            "invalid room box: roomHalf=" + roomHalf + " floorY=" + floorY + " ceilY=" + ceilY
        }
        val out = ByteArray(size * size * 4)
        val invSize = 1f / size
        var o = 0
        for (row in 0 until size) {
            val v = 2f * ((row + 0.5f) * invSize) - 1f
            for (col in 0 until size) {
                val u = 2f * ((col + 0.5f) * invSize) - 1f
                val dx: Float
                val dy: Float
                val dz: Float
                when (face) {
                    0 -> { dx = 1f; dy = -v; dz = -u }
                    1 -> { dx = -1f; dy = -v; dz = u }
                    2 -> { dx = u; dy = 1f; dz = v }
                    3 -> { dx = u; dy = -1f; dz = -v }
                    4 -> { dx = u; dy = -v; dz = 1f }
                    else -> { dx = -u; dy = -v; dz = -1f }
                }
                val c = trace(dx, dy, dz, roomHalf, floorY, ceilY, col, row)
                out[o++] = ((c ushr 16) and 0xFF).toByte()
                out[o++] = ((c ushr 8) and 0xFF).toByte()
                out[o++] = (c and 0xFF).toByte()
                out[o++] = 255.toByte()
            }
        }
        return out
    }

    private fun trace(dx0: Float, dy0: Float, dz0: Float, roomHalf: Float, floorY: Float, ceilY: Float, col: Int, row: Int): Int {
        val len = sqrt(dx0 * dx0 + dy0 * dy0 + dz0 * dz0)
        if (len < 1e-8f) return rgb(0f, 0f, 0f)
        val dx = dx0 / len
        val dy = dy0 / len
        val dz = dz0 / len

        var t = INF
        var surf = SURF_WALL_X
        val tx = if (dx > 0f) roomHalf / dx else if (dx < 0f) -roomHalf / dx else INF
        if (tx < t) { t = tx; surf = SURF_WALL_X }
        val tz = if (dz > 0f) roomHalf / dz else if (dz < 0f) -roomHalf / dz else INF
        if (tz < t) { t = tz; surf = SURF_WALL_Z }
        val ty = if (dy > 0f) ceilY / dy else if (dy < 0f) floorY / dy else INF
        if (ty < t) { t = ty; surf = if (dy < 0f) SURF_FLOOR else SURF_CEILING }

        val px = dx * t
        val py = dy * t
        val pz = dz * t
        var color = when (surf) {
            SURF_FLOOR -> shadeFloor(px, pz, roomHalf)
            SURF_CEILING -> shadeCeiling(px, py, pz, roomHalf, floorY, ceilY)
            SURF_WALL_Z -> shadeWallZ(px, py, pz, roomHalf, floorY, ceilY)
            else -> shadeWallX(px, py, pz, roomHalf, floorY, ceilY)
        }

        var objT = t
        var objColor = -1
        var ht: Float

        // 物体按方向做快速剔除：只有看向右侧书桌/左侧窗边绿植的射线才做求交
        val maybeRightFurniture = dx > 0.40f && dy < 0.32f
        val maybePlant = dx < -0.30f && dz < -0.15f && dy < 0.18f

        // 书桌桌面
        if (maybeRightFurniture) {
        ht = rayBox(dx, dy, dz, 1.42f, -0.62f, -1.05f, 2.46f, -0.56f, 0.70f)
        if (ht > 0f && ht < objT) {
            val hx = dx * ht; val hy = dy * ht; val hz = dz * ht
            objT = ht
            objColor = if (hy > -0.565f) {
                val grain = hash2(floor(hx * 26f).toInt(), floor(hz * 6f).toInt())
                lerpColor(rgb(0.45f, 0.29f, 0.17f), rgb(0.56f, 0.38f, 0.23f), grain * 0.7f + 0.15f)
            } else {
                rgb(0.29f, 0.18f, 0.11f)
            }
        }
        // 抽屉柜
        ht = rayBox(dx, dy, dz, 1.64f, -1.45f, -0.48f, 2.47f, -0.62f, 0.66f)
        if (ht > 0f && ht < objT) {
            val hx = dx * ht; val hy = dy * ht
            objT = ht
            objColor = if (hx < 1.665f) {
                val rowY = ((hy + 1.45f) / 0.28f)
                val frac = rowY - floor(rowY)
                if (frac < 0.08f) rgb(0.24f, 0.15f, 0.09f) else rgb(0.42f, 0.27f, 0.16f)
            } else {
                rgb(0.28f, 0.17f, 0.10f)
            }
        }
        // 桌腿（前左与前右）
        ht = rayBox(dx, dy, dz, 1.46f, -1.6f, -1.0f, 1.55f, -0.62f, -0.91f)
        if (ht > 0f && ht < objT) { objT = ht; objColor = rgb(0.30f, 0.19f, 0.11f) }
        ht = rayBox(dx, dy, dz, 1.46f, -1.6f, 0.58f, 1.55f, -0.62f, 0.67f)
        if (ht > 0f && ht < objT) { objT = ht; objColor = rgb(0.30f, 0.19f, 0.11f) }

        // 台灯：底座、灯杆、灯罩
        ht = rayCylY(dx, dy, dz, 1.90f, -0.55f, 0.11f, -0.57f, -0.52f)
        if (ht > 0f && ht < objT) { objT = ht; objColor = rgb(0.36f, 0.26f, 0.14f) }
        ht = rayCylY(dx, dy, dz, 1.90f, -0.55f, 0.022f, -0.52f, -0.04f)
        if (ht > 0f && ht < objT) { objT = ht; objColor = rgb(0.62f, 0.47f, 0.24f) }
        ht = rayCylY(dx, dy, dz, 1.90f, -0.55f, 0.17f, -0.04f, 0.20f)
        if (ht > 0f && ht < objT) {
            val hy = dy * ht
            val k = ((hy + 0.04f) / 0.24f).coerceIn(0f, 1f)
            objT = ht
            objColor = lerpColor(rgb(1.0f, 0.86f, 0.50f), rgb(1.0f, 0.72f, 0.34f), k)
        }
        // 桌面书本与马克杯
        ht = rayBox(dx, dy, dz, 1.62f, -0.565f, -0.20f, 1.86f, -0.52f, 0.02f)
        if (ht > 0f && ht < objT) { objT = ht; objColor = rgb(0.62f, 0.24f, 0.20f) }
        ht = rayBox(dx, dy, dz, 1.65f, -0.52f, -0.16f, 1.84f, -0.485f, 0.0f)
        if (ht > 0f && ht < objT) { objT = ht; objColor = rgb(0.22f, 0.36f, 0.46f) }
        ht = rayCylY(dx, dy, dz, 1.72f, -0.34f, 0.048f, -0.565f, -0.45f)
        if (ht > 0f && ht < objT) { objT = ht; objColor = rgb(0.86f, 0.80f, 0.68f) }
        }

        // 窗边绿植：花盆 + 叶团
        if (maybePlant) {
        ht = rayCylY(dx, dy, dz, -1.82f, -1.50f, 0.18f, -1.6f, -1.02f)
        if (ht > 0f && ht < objT) {
            val hy = dy * ht
            objT = ht
            objColor = if (hy > -1.09f) rgb(0.72f, 0.44f, 0.28f) else rgb(0.64f, 0.34f, 0.20f)
        }
        for (i in LEAF_X.indices) {
            ht = raySphere(dx, dy, dz, LEAF_X[i], LEAF_Y[i], LEAF_Z[i], LEAF_R[i])
            if (ht > 0f && ht < objT) {
                objT = ht
                val shade = 0.72f + 0.34f * hash2(i * 7 + 3, floor((dy * ht) * 18f).toInt())
                objColor = if (i % 3 == 0) {
                    rgb(0.16f * shade, 0.42f * shade, 0.20f * shade)
                } else if (i % 3 == 1) {
                    rgb(0.22f * shade, 0.50f * shade, 0.24f * shade)
                } else {
                    rgb(0.28f * shade, 0.56f * shade, 0.28f * shade)
                }
            }
        }
        }

        if (objColor != -1) color = objColor
        val dither = (hash2(col + 17, row + 31) - 0.5f) * 2.2f
        return addDither(color, dither)
    }

    private fun shadeWallZ(px: Float, py: Float, pz: Float, roomHalf: Float, floorY: Float, ceilY: Float): Int {
        var c = plaster(px, py, pz, floorY, ceilY)
        if (py < floorY + 0.14f) c = trimColor(py, floorY)
        if (pz > 0f) {
            val d = doorColor(px, py, floorY)
            if (d != -1) c = d
            // 门旁电灯开关
            val sx = px + 0.62f
            val sy = py + 0.28f
            if (abs(sx) < 0.055f && abs(sy) < 0.085f) {
                c = if (abs(sx) < 0.022f && abs(sy) < 0.045f) rgb(0.90f, 0.86f, 0.76f) else rgb(0.84f, 0.80f, 0.70f)
            }
            // 门旁小相框
            val px2 = px + 1.35f
            val py2 = py - 0.22f
            if (abs(px2) < 0.22f && abs(py2) < 0.28f) {
                c = if (abs(px2) > 0.18f || abs(py2) > 0.24f) rgb(0.34f, 0.23f, 0.15f) else {
                    val inside = abs(px2) < 0.15f && abs(py2) < 0.20f
                    if (inside && py2 > 0.02f) rgb(0.70f, 0.78f, 0.80f) else rgb(0.48f, 0.62f, 0.58f)
                }
            }
        }
        return c
    }

    private fun shadeWallX(px: Float, py: Float, pz: Float, roomHalf: Float, floorY: Float, ceilY: Float): Int {
        var c = plaster(px, py, pz, floorY, ceilY)
        if (py < floorY + 0.14f) c = trimColor(py, floorY)
        if (px < 0f) {
            val w = windowColor(pz, py, floorY)
            if (w != -1) c = w
            val poster = posterColor(pz, py, 1.42f, 0.32f, 0.24f, 0.34f, 1)
            if (poster != -1) c = poster
        } else {
            val p1 = posterColor(pz, py, -0.78f, 0.30f, 0.26f, 0.36f, 0)
            if (p1 != -1) c = p1
            val p2 = posterColor(pz, py, -0.14f, 0.38f, 0.22f, 0.30f, 2)
            if (p2 != -1) c = p2
            val clock = clockColor(pz, py, 0.66f, 0.42f, 0.19f)
            if (clock != -1) c = clock
        }
        return c
    }

    private fun shadeFloor(px: Float, pz: Float, roomHalf: Float): Int {
        val plankW = 0.16f
        val pf = pz / plankW
        val row = floor(pf).toInt()
        val stagger = hash2(row, 91) * 0.9f
        val pxShift = px + stagger
        val colIndex = floor(pxShift / 1.05f).toInt()
        val tone = hash2(row * 13 + 5, colIndex * 7 + 11)
        var c = lerpColor(rgb(0.44f, 0.29f, 0.17f), rgb(0.60f, 0.42f, 0.26f), tone)
        val grain = sin(px * 38f + pz * 7f + tone * 9f) * 0.5f + 0.5f
        c = addTint(c, -0.035f + 0.07f * grain)
        val fracZ = pf - floor(pf)
        if (fracZ < 0.045f || fracZ > 0.955f) c = addTint(c, -0.16f)
        val fracX = (pxShift / 1.05f) - floor(pxShift / 1.05f)
        if (fracX < 0.012f || fracX > 0.988f) c = addTint(c, -0.13f)

        val rug = rugColor(px, pz)
        if (rug != -1) c = rug

        val mat = doormatColor(px, pz)
        if (mat != -1) c = mat

        // 左侧窗光在地面投下暖亮光斑与窗棂阴影
        val sunMask = sunPatchMask(px, pz)
        if (sunMask > 0.001f) {
            c = lerpColor(c, rgb(1.0f, 0.87f, 0.60f), sunMask * 0.55f)
        }
        // 角落压暗
        val corner = min(roomHalf - abs(px), roomHalf - abs(pz))
        if (corner < 0.25f) c = addTint(c, -(0.25f - corner) * 0.65f)
        return c
    }

    private fun shadeCeiling(px: Float, py: Float, pz: Float, roomHalf: Float, floorY: Float, ceilY: Float): Int {
        var c = rgb(0.90f, 0.87f, 0.80f)
        val n = hash2(floor(px * 12f).toInt(), floor(pz * 12f).toInt())
        c = addTint(c, (n - 0.5f) * 0.025f)
        // 顶角线
        val edge = min(roomHalf - abs(px), roomHalf - abs(pz))
        if (edge < 0.12f) c = rgb(0.82f, 0.78f, 0.70f)
        // 天花板中央吸顶灯柔光
        val d2 = px * px + pz * pz
        val glow = (1f - (d2 / 2.2f)).coerceIn(0f, 1f)
        c = lerpColor(c, rgb(1.0f, 0.95f, 0.82f), glow * 0.35f)
        return c
    }

    private fun plaster(px: Float, py: Float, pz: Float, floorY: Float, ceilY: Float): Int {
        val n = hash2(floor(px * 46f).toInt() + floor(pz * 46f).toInt() * 3, floor(py * 46f).toInt())
        var r = 0.86f; var g = 0.82f; var b = 0.74f
        val tint = (n - 0.5f) * 0.035f
        r += tint; g += tint; b += tint
        // 上方略亮
        val up = ((py - floorY) / (ceilY - floorY)).coerceIn(0f, 1f)
        val lift = (up - 0.5f) * 0.05f
        r += lift; g += lift; b += lift
        // 靠地略暗
        if (py < floorY + 0.5f) {
            val ao = (floorY + 0.5f - py) / 0.5f
            val k = ao * 0.10f
            r -= k; g -= k; b -= k
        }
        return rgb(r, g, b)
    }

    private fun trimColor(py: Float, floorY: Float): Int {
        val topEdge = py > floorY + 0.125f
        return if (topEdge) rgb(0.90f, 0.86f, 0.78f) else rgb(0.78f, 0.72f, 0.62f)
    }

    private fun doorColor(px: Float, py: Float, floorY: Float): Int {
        val cx = DOOR_CENTER_X
        val hw = DOOR_HALF_WIDTH
        val bot = DOOR_BOTTOM_Y
        val top = DOOR_TOP_Y
        val frame = 0.075f
        if (py < bot || py > top + frame) return -1
        val ax = abs(px - cx)
        if (ax > hw + frame) return -1
        if (ax > hw || py > top) {
            val edge = min((hw + frame) - ax, if (py > top) (top + frame) - py else 1f)
            return if (edge < 0.018f) rgb(0.24f, 0.15f, 0.09f) else rgb(0.34f, 0.22f, 0.13f)
        }
        // 门板木纹
        val grain = hash2(floor(px * 70f).toInt(), floor(py * 5f).toInt())
        var c = lerpColor(rgb(0.46f, 0.30f, 0.17f), rgb(0.56f, 0.37f, 0.21f), grain)
        val panelX = hw - 0.11f
        val upperMin = -0.26f
        val upperMax = top - 0.10f
        val lowerMin = bot + 0.18f
        val lowerMax = -0.40f
        if (ax < panelX && ((py > upperMin && py < upperMax) || (py > lowerMin && py < lowerMax))) {
            c = addTint(c, 0.05f)
            val bx = panelX - ax
            val by = min(min(py - upperMin, upperMax - py), min(py - lowerMin, lowerMax - py))
            if (bx < 0.022f || by < 0.022f) c = addTint(c, -0.14f)
            else if (bx < 0.045f || by < 0.045f) c = addTint(c, 0.05f)
        }
        // 把手与底座
        val kx = px - (cx + hw - 0.12f)
        val ky = py + 0.62f
        val kr2 = kx * kx + ky * ky
        if (kr2 < 0.046f * 0.046f) c = rgb(0.88f, 0.70f, 0.36f)
        else if (kr2 < 0.082f * 0.082f) c = rgb(0.38f, 0.25f, 0.15f)
        return c
    }

    private fun windowColor(pz: Float, py: Float, floorY: Float): Int {
        val zc = -0.55f
        val yc = 0.0f
        val dz = pz - zc
        val dy = py - yc
        if (abs(dz) > 1.0f || dy < -0.86f || dy > 0.86f) return -1
        // 两侧窗帘
        if (abs(dz) in 0.76f..0.99f && dy > -0.84f && dy < 0.84f) {
            val fold = sin(pz * 48f) * 0.5f + 0.5f
            val edge = (1f - (abs(dz) - 0.76f) / 0.23f).coerceIn(0f, 1f)
            return lerpColor(rgb(0.74f, 0.66f, 0.55f), rgb(0.86f, 0.79f, 0.68f), fold * 0.6f + 0.2f * edge)
        }
        // 窗框
        if (abs(dz) <= 0.86f && dy >= -0.74f && dy <= 0.76f) {
            val inner = abs(dz) < 0.70f && dy > -0.60f && dy < 0.62f
            if (!inner) {
                if (dy <= -0.70f) return rgb(0.82f, 0.77f, 0.68f) // 窗台
                val edge = min(0.86f - abs(dz), 0.76f - dy)
                return if (edge < 0.02f) rgb(0.70f, 0.64f, 0.54f) else rgb(0.89f, 0.85f, 0.77f)
            }
            // 窗棂
            if (abs(dz) < 0.032f || abs(dy) < 0.030f) {
                return if (abs(dz) < 0.015f || abs(dy) < 0.015f) rgb(0.76f, 0.71f, 0.62f) else rgb(0.90f, 0.86f, 0.78f)
            }
            // 窗外：天空、云、远处绿意
            val v = ((dy + 0.60f) / 1.22f).coerceIn(0f, 1f)
            var c = lerpColor(rgb(0.96f, 0.90f, 0.78f), rgb(0.48f, 0.70f, 0.90f), v)
            val cloud = sin(dz * 9f + dy * 5f) * 0.5f + 0.5f
            if (v > 0.45f && cloud > 0.62f) c = lerpColor(c, rgb(0.98f, 0.97f, 0.94f), 0.55f)
            if (dy < -0.26f) {
                val leaf = sin(dz * 26f + dy * 14f) * 0.5f + 0.5f
                c = lerpColor(rgb(0.24f, 0.42f, 0.24f), rgb(0.42f, 0.60f, 0.32f), leaf)
            }
            if (abs(dz) < 0.10f && dy > 0.1f) c = lerpColor(c, rgb(1f, 1f, 1f), 0.18f)
            return c
        }
        return -1
    }

    private fun posterColor(pz: Float, py: Float, cz: Float, cy: Float, hw: Float, hh: Float, style: Int): Int {
        val u = pz - cz
        val v = py - cy
        if (abs(u) > hw || abs(v) > hh) return -1
        if (abs(u) > hw - 0.03f || abs(v) > hh - 0.03f) return rgb(0.90f, 0.86f, 0.76f)
        val nx = (u + hw) / (2f * hw)
        val ny = (v + hh) / (2f * hh)
        return when (style) {
            0 -> {
                var c = rgb(0.16f, 0.30f, 0.34f)
                val sun = (nx - 0.62f) * (nx - 0.62f) + (ny - 0.62f) * (ny - 0.62f)
                if (sun < 0.055f) c = rgb(0.92f, 0.72f, 0.36f)
                if (ny < 0.32f && ny > 0.16f) c = rgb(0.78f, 0.36f, 0.26f)
                if (nx < 0.24f && ny > 0.55f) c = rgb(0.82f, 0.78f, 0.64f)
                c
            }
            1 -> {
                var c = rgb(0.84f, 0.78f, 0.64f)
                val stripe = (nx * 4f)
                if (stripe - floor(stripe) < 0.35f) c = rgb(0.72f, 0.34f, 0.24f)
                if (ny > 0.72f) c = rgb(0.22f, 0.34f, 0.38f)
                c
            }
            else -> {
                var c = rgb(0.78f, 0.48f, 0.26f)
                val dx = nx - 0.5f
                val dy = ny - 0.5f
                if (abs(dx) + abs(dy) < 0.34f) c = rgb(0.94f, 0.88f, 0.72f)
                if (abs(dx) + abs(dy) < 0.20f) c = rgb(0.24f, 0.38f, 0.40f)
                c
            }
        }
    }

    private fun clockColor(pz: Float, py: Float, cz: Float, cy: Float, r: Float): Int {
        val dx = pz - cz
        val dy = py - cy
        val d = sqrt(dx * dx + dy * dy)
        if (d > r) return -1
        if (d > r - 0.028f) {
            val shine = ((dx + dy) / r) * 0.5f + 0.5f
            return lerpColor(rgb(0.26f, 0.17f, 0.10f), rgb(0.42f, 0.28f, 0.15f), shine)
        }
        if (d > r - 0.036f) return rgb(0.18f, 0.12f, 0.08f)
        // 表盘
        val ang = kotlin.math.atan2(dy.toDouble(), dx.toDouble()).toFloat()
        val tick = ((ang + Math.PI.toFloat()) / (2f * Math.PI.toFloat()) * 12f)
        if (d > r * 0.78f && (tick - floor(tick)) < 0.12f) return rgb(0.30f, 0.22f, 0.15f)
        // 指针（10:10 姿态的近似）
        val hourAng = -1.85f
        val minAng = 0.9f
        if (isOnHand(dx, dy, hourAng, r * 0.42f, 0.012f)) return rgb(0.18f, 0.12f, 0.08f)
        if (isOnHand(dx, dy, minAng, r * 0.62f, 0.008f)) return rgb(0.18f, 0.12f, 0.08f)
        if (d < 0.018f) return rgb(0.20f, 0.13f, 0.09f)
        return rgb(0.94f, 0.90f, 0.80f)
    }

    private fun isOnHand(dx: Float, dy: Float, angle: Float, length: Float, halfWidth: Float): Boolean {
        val cx = cosF(angle)
        val sy = sinF(angle)
        val along = dx * cx + dy * sy
        if (along < 0f || along > length) return false
        val perp = abs(-dx * sy + dy * cx)
        return perp < halfWidth
    }

    private fun rugColor(px: Float, pz: Float): Int {
        val cx = 0.10f
        val cz = -0.15f
        val hw = 0.95f
        val hd = 0.78f
        val u = px - cx
        val v = pz - cz
        if (abs(u) > hw || abs(v) > hd) return -1
        if (abs(u) > hw - 0.075f || abs(v) > hd - 0.075f) {
            val stripe = (u * 20f + v * 20f)
            return if (stripe - floor(stripe) < 0.5f) rgb(0.62f, 0.32f, 0.24f) else rgb(0.86f, 0.78f, 0.62f)
        }
        if (abs(u) > hw - 0.14f || abs(v) > hd - 0.14f) return rgb(0.22f, 0.34f, 0.34f)
        // 中央菱形纹样
        val diamond = abs(u) / 0.62f + abs(v) / 0.50f
        var c = rgb(0.68f, 0.40f, 0.29f)
        if (diamond < 0.34f) c = rgb(0.84f, 0.76f, 0.60f)
        else if (diamond < 0.46f) c = rgb(0.22f, 0.34f, 0.34f)
        else if (diamond > 0.86f && diamond < 0.94f) c = rgb(0.84f, 0.76f, 0.60f)
        val weave = hash2(floor(px * 90f).toInt(), floor(pz * 90f).toInt())
        return addTint(c, (weave - 0.5f) * 0.05f)
    }

    private fun doormatColor(px: Float, pz: Float): Int {
        val cx = DOOR_CENTER_X
        val u = abs(px - cx)
        if (u > 0.62f) return -1
        if (pz < 2.02f || pz > 2.46f) return -1
        if (u > 0.55f || pz < 2.08f || pz > 2.42f) return rgb(0.34f, 0.24f, 0.16f)
        val rib = floor(pz * 55f).toInt() % 2 == 0
        return if (rib) rgb(0.42f, 0.30f, 0.20f) else rgb(0.36f, 0.25f, 0.16f)
    }

    private fun sunPatchMask(px: Float, pz: Float): Float {
        if (px > -0.95f || px < -2.2f || pz < -1.05f || pz > 0.55f) return 0f
        val ex = min(px + 2.2f, -0.95f - px)
        val ez = min(pz + 1.05f, 0.55f - pz)
        var m = min(1f, min(ex / 0.10f, ez / 0.12f))
        val u = (px + 2.2f) / 1.25f
        val v = (pz + 1.05f) / 1.60f
        if (abs(u - 0.5f) < 0.055f || abs(v - 0.5f) < 0.05f) m *= 0.25f
        return m.coerceIn(0f, 1f)
    }

    private fun rayBox(
        dx: Float, dy: Float, dz: Float,
        minX: Float, minY: Float, minZ: Float,
        maxX: Float, maxY: Float, maxZ: Float,
    ): Float {
        var tmin = 1e-5f
        var tmax = INF
        // X
        if (abs(dx) < 1e-7f) {
            if (minX > 0f || maxX < 0f) return -1f
        } else {
            var t1 = minX / dx
            var t2 = maxX / dx
            if (t1 > t2) { val s = t1; t1 = t2; t2 = s }
            if (t1 > tmin) tmin = t1
            if (t2 < tmax) tmax = t2
        }
        // Y
        if (abs(dy) < 1e-7f) {
            if (minY > 0f || maxY < 0f) return -1f
        } else {
            var t1 = minY / dy
            var t2 = maxY / dy
            if (t1 > t2) { val s = t1; t1 = t2; t2 = s }
            if (t1 > tmin) tmin = t1
            if (t2 < tmax) tmax = t2
        }
        // Z
        if (abs(dz) < 1e-7f) {
            if (minZ > 0f || maxZ < 0f) return -1f
        } else {
            var t1 = minZ / dz
            var t2 = maxZ / dz
            if (t1 > t2) { val s = t1; t1 = t2; t2 = s }
            if (t1 > tmin) tmin = t1
            if (t2 < tmax) tmax = t2
        }
        if (tmin > tmax) return -1f
        return if (tmin > 0f) tmin else -1f
    }

    private fun rayCylY(
        dx: Float, dy: Float, dz: Float,
        cx: Float, cz: Float, radius: Float,
        yMin: Float, yMax: Float,
    ): Float {
        val a = dx * dx + dz * dz
        if (a < 1e-8f) return -1f
        val b = -2f * (dx * cx + dz * cz)
        val c = cx * cx + cz * cz - radius * radius
        val disc = b * b - 4f * a * c
        if (disc < 0f) return -1f
        val sd = sqrt(disc)
        val inv = 1f / (2f * a)
        val t1 = (-b - sd) * inv
        val t2 = (-b + sd) * inv
        for (tt in floatArrayOf(t1, t2)) {
            if (tt > 1e-5f) {
                val y = dy * tt
                if (y in yMin..yMax) return tt
            }
        }
        return -1f
    }

    private fun raySphere(
        dx: Float, dy: Float, dz: Float,
        cx: Float, cy: Float, cz: Float, radius: Float,
    ): Float {
        val b = -2f * (dx * cx + dy * cy + dz * cz)
        val c = cx * cx + cy * cy + cz * cz - radius * radius
        val disc = b * b - 4f * c
        if (disc < 0f) return -1f
        val t = (-b - sqrt(disc)) * 0.5f
        return if (t > 1e-5f) t else -1f
    }

    private fun cosF(x: Float): Float = kotlin.math.cos(x.toDouble()).toFloat()
    private fun sinF(x: Float): Float = kotlin.math.sin(x.toDouble()).toFloat()

    private fun hash2(ix: Int, iy: Int): Float {
        var h = ix * 374761393 + iy * 668265263
        h = (h xor (h ushr 13)) * 1274126177
        h = h xor (h ushr 16)
        return (h and 0x7FFFFFFF) / 2147483648f
    }

    private fun rgb(r: Float, g: Float, b: Float): Int {
        val ri = (r.coerceIn(0f, 1f) * 255f + 0.5f).toInt()
        val gi = (g.coerceIn(0f, 1f) * 255f + 0.5f).toInt()
        val bi = (b.coerceIn(0f, 1f) * 255f + 0.5f).toInt()
        return (ri shl 16) or (gi shl 8) or bi
    }

    private fun lerpColor(a: Int, b: Int, t: Float): Int {
        val k = t.coerceIn(0f, 1f)
        val ar = ((a ushr 16) and 0xFF).toFloat()
        val ag = ((a ushr 8) and 0xFF).toFloat()
        val ab = (a and 0xFF).toFloat()
        val br = ((b ushr 16) and 0xFF).toFloat()
        val bg = ((b ushr 8) and 0xFF).toFloat()
        val bb = (b and 0xFF).toFloat()
        val r = (ar + (br - ar) * k + 0.5f).toInt().coerceIn(0, 255)
        val g = (ag + (bg - ag) * k + 0.5f).toInt().coerceIn(0, 255)
        val bl = (ab + (bb - ab) * k + 0.5f).toInt().coerceIn(0, 255)
        return (r shl 16) or (g shl 8) or bl
    }

    private fun addTint(c: Int, delta: Float): Int {
        val d = (delta * 255f).toInt()
        val r = (((c ushr 16) and 0xFF) + d).coerceIn(0, 255)
        val g = (((c ushr 8) and 0xFF) + d).coerceIn(0, 255)
        val b = ((c and 0xFF) + d).coerceIn(0, 255)
        return (r shl 16) or (g shl 8) or b
    }

    private fun addDither(c: Int, d: Float): Int = addTint(c, d / 255f)

    private val LEAF_X = floatArrayOf(-1.66f, -1.94f, -1.72f, -2.02f, -1.88f, -1.58f, -1.80f)
    private val LEAF_Y = floatArrayOf(-0.88f, -0.80f, -0.54f, -0.56f, -0.26f, -0.38f, -0.10f)
    private val LEAF_Z = floatArrayOf(-1.40f, -1.45f, -1.59f, -1.65f, -1.47f, -1.63f, -1.54f)
    private val LEAF_R = floatArrayOf(0.16f, 0.15f, 0.17f, 0.14f, 0.18f, 0.13f, 0.15f)
}
