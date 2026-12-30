package com.storyforge.lite.space

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.opengl.GLES30
import kotlin.math.cos
import kotlin.math.sin

/**
 * 空间界面层（世界锚定牌位 + 头锁定视觉层）：
 * - 墙面：四面墙回正牌、素材墙翻页牌/页码牌/空状态、门牌与门高亮；
 * - 舞台：下方「返回素材墙」与「播放/暂停」按钮牌；
 * - 视野：自动校准提示条、回正 Toast、注视光标/进度环/触发脉冲。
 * 所有牌面由 Canvas 生成不透明暗金底纹理，再经 overlayProgram 绘制。
 */
class OverlayLayer(private val res: GlResources) {
    private var recenterTex = 0
    private var pagePrevTex = 0
    private var pageNextTex = 0
    private var pageLabelTex = 0
    private var pageLabelPage = -1
    private var pageLabelCount = -1
    private var pageLabelTotal = -1
    private var playTex = 0
    private var pauseTex = 0
    private var backTex = 0
    private var doorSignTex = 0
    private var calibHintTex = 0
    private var toastAutoTex = 0
    private var toastManualTex = 0
    private var emptyTex = 0
    private val model = FloatArray(16)

    private val recenterHover = FloatArray(4)
    private var pagePrevHover = 0f
    private var pageNextHover = 0f
    private var backHover = 0f
    private var playHover = 0f
    private var doorHover = 0f

    fun onSurfaceCreated() {
        release()
        val gold = Color.rgb(236, 178, 78)
        val goldLight = Color.rgb(255, 226, 150)
        val teal = Color.rgb(104, 198, 188)
        val tealLight = Color.rgb(180, 238, 228)
        val coral = Color.rgb(232, 116, 92)
        val coralLight = Color.rgb(255, 186, 156)
        recenterTex = createButtonTexture("视角回正", "注视 / 点按", gold, goldLight, 768, 256, ICON_ROTATE, 62f, 27f, 168f)
        pagePrevTex = createButtonTexture("上一页", "更早素材", teal, tealLight, 512, 272, ICON_PREV, 58f, 25f, 162f)
        pageNextTex = createButtonTexture("下一页", "更新素材", teal, tealLight, 512, 272, ICON_NEXT, 58f, 25f, 162f)
        playTex = createButtonTexture("播放", "", gold, goldLight, 840, 245, ICON_PLAY, 64f, 26f, 180f)
        pauseTex = createButtonTexture("暂停", "", gold, goldLight, 840, 245, ICON_PAUSE, 64f, 26f, 180f)
        backTex = createButtonTexture("返回素材墙", "注视 / 点按", gold, goldLight, 900, 242, ICON_BACK, 62f, 25f, 182f)
        doorSignTex = createButtonTexture("推门离开", "注视 1.3 秒 / 点按", coral, coralLight, 768, 240, ICON_DOOR, 58f, 26f, 176f)
        calibHintTex = createHintTexture()
        toastAutoTex = createToastTexture("视角已自动校准", goldLight, gold)
        toastManualTex = createToastTexture("视角已回正", goldLight, gold)
        emptyTex = createEmptyTexture()
        pageLabelTex = 0
        pageLabelPage = -1
        pageLabelCount = -1
        pageLabelTotal = -1
    }

    private fun createButtonTexture(
        title: String,
        subtitle: String,
        accent: Int,
        accentLight: Int,
        width: Int,
        height: Int,
        icon: Int,
        titleSize: Float,
        subtitleSize: Float,
        textX: Float,
    ): Int {
        val w = width.toFloat()
        val h = height.toFloat()
        val bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.rgb(21, 14, 10))
        val inset = 5f
        val rect = RectF(inset, inset, w - inset, h - inset)
        val radius = h * 0.17f
        val panel = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                inset, inset, w - inset, h - inset,
                intArrayOf(Color.rgb(66, 46, 35), Color.rgb(43, 29, 21), Color.rgb(29, 19, 13)),
                floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP
            )
        }
        canvas.drawRoundRect(rect, radius, radius, panel)
        val sheen = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 4f
            shader = LinearGradient(
                0f, 0f, w, h * 0.75f,
                Color.argb(96, 255, 238, 208), Color.argb(0, 255, 238, 208), Shader.TileMode.CLAMP
            )
        }
        canvas.drawRoundRect(RectF(inset + 5f, inset + 5f, w - inset - 5f, h - inset - 5f), radius - 4f, radius - 4f, sheen)
        val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 5f
            color = accent
            alpha = 205
        }
        canvas.drawRoundRect(RectF(inset + 4f, inset + 4f, w - inset - 4f, h - inset - 4f), radius - 3f, radius - 3f, border)

        val badgeR = h * 0.20f
        val badgeCx = h * 0.40f
        val badgeCy = h * 0.48f
        val halo = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = accent
            alpha = 36
        }
        canvas.drawCircle(badgeCx, badgeCy, badgeR + 12f, halo)
        val ring = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 5f
            color = accentLight
            alpha = 130
        }
        canvas.drawCircle(badgeCx, badgeCy, badgeR + 8f, ring)
        val badge = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                badgeCx - badgeR * 0.32f, badgeCy - badgeR * 0.36f, badgeR * 1.9f,
                intArrayOf(accentLight, accent, darken(accent, 0.70f)),
                floatArrayOf(0f, 0.62f, 1f), Shader.TileMode.CLAMP
            )
        }
        canvas.drawCircle(badgeCx, badgeCy, badgeR, badge)
        val iconPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = badgeR * 0.17f
            strokeCap = Paint.Cap.ROUND
            strokeJoin = Paint.Join.ROUND
            color = Color.rgb(40, 24, 15)
        }
        drawIcon(canvas, icon, badgeCx, badgeCy, badgeR, iconPaint)

        val hasSub = subtitle.isNotBlank()
        val titleBaseline = if (hasSub) h * 0.47f else h * 0.61f
        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = titleSize
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
            setShadowLayer(6f, 0f, 3f, Color.argb(130, 0, 0, 0))
        }
        canvas.drawText(title, textX, titleBaseline, titlePaint)
        if (hasSub) {
            val subPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = Color.rgb(231, 210, 187)
                textSize = subtitleSize
                typeface = Typeface.DEFAULT
            }
            canvas.drawText(subtitle, textX + 2f, h * 0.76f, subPaint)
        }
        val tex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
        bmp.recycle()
        return tex
    }

    private fun drawIcon(canvas: Canvas, icon: Int, cx: Float, cy: Float, r: Float, paint: Paint) {
        val fill = Paint(paint).apply { style = Paint.Style.FILL }
        when (icon) {
            ICON_ROTATE -> {
                val rr = r * 0.60f
                val rect = RectF(cx - rr, cy - rr, cx + rr, cy + rr)
                canvas.drawArc(rect, 35f, 285f, false, paint)
                val theta = Math.toRadians(35.0)
                val ct = cos(theta).toFloat()
                val st = sin(theta).toFloat()
                val px = cx + rr * ct
                val py = cy + rr * st
                val tx = st
                val ty = -ct
                val rx = ct
                val ry = st
                val path = Path()
                path.moveTo(px + tx * r * 0.42f, py + ty * r * 0.42f)
                path.lineTo(px - tx * r * 0.12f + rx * r * 0.27f, py - ty * r * 0.12f + ry * r * 0.27f)
                path.lineTo(px - tx * r * 0.12f - rx * r * 0.27f, py - ty * r * 0.12f - ry * r * 0.27f)
                path.close()
                canvas.drawPath(path, fill)
            }
            ICON_PREV -> {
                val l = r * 0.52f
                canvas.drawLine(cx - l * 0.9f, cy - l * 0.75f, cx - l * 0.9f, cy + l * 0.75f, paint)
                canvas.drawLine(cx + l * 0.7f, cy - l * 0.75f, cx - l * 0.55f, cy, paint)
                canvas.drawLine(cx + l * 0.7f, cy + l * 0.75f, cx - l * 0.55f, cy, paint)
            }
            ICON_NEXT -> {
                val l = r * 0.52f
                canvas.drawLine(cx + l * 0.9f, cy - l * 0.75f, cx + l * 0.9f, cy + l * 0.75f, paint)
                canvas.drawLine(cx - l * 0.7f, cy - l * 0.75f, cx + l * 0.55f, cy, paint)
                canvas.drawLine(cx - l * 0.7f, cy + l * 0.75f, cx + l * 0.55f, cy, paint)
            }
            ICON_PLAY -> {
                val path = Path()
                path.moveTo(cx - r * 0.38f, cy - r * 0.62f)
                path.lineTo(cx + r * 0.66f, cy)
                path.lineTo(cx - r * 0.38f, cy + r * 0.62f)
                path.close()
                canvas.drawPath(path, fill)
            }
            ICON_PAUSE -> {
                val bw = r * 0.20f
                val bh = r * 0.62f
                canvas.drawRect(cx - r * 0.40f - bw, cy - bh, cx - r * 0.40f + bw, cy + bh, fill)
                canvas.drawRect(cx + r * 0.40f - bw, cy - bh, cx + r * 0.40f + bw, cy + bh, fill)
            }
            ICON_BACK -> {
                val l = r * 0.58f
                canvas.drawLine(cx - l * 0.85f, cy, cx + l * 0.95f, cy, paint)
                canvas.drawLine(cx - l * 0.85f, cy, cx - l * 0.10f, cy - l * 0.62f, paint)
                canvas.drawLine(cx - l * 0.85f, cy, cx - l * 0.10f, cy + l * 0.62f, paint)
            }
            ICON_DOOR -> {
                val l = r * 0.58f
                canvas.drawRoundRect(
                    RectF(cx - l * 0.62f, cy - l * 0.9f, cx + l * 0.52f, cy + l * 0.9f),
                    l * 0.12f, l * 0.12f, paint
                )
                canvas.drawCircle(cx + l * 0.24f, cy, l * 0.12f, fill)
            }
        }
    }

    private fun ensurePageLabelTexture(pageIndex: Int, pageCount: Int, totalItems: Int) {
        if (pageLabelTex != 0 && pageLabelPage == pageIndex && pageLabelCount == pageCount && pageLabelTotal == totalItems) return
        if (pageLabelTex != 0) GlUtil.deleteTexture(pageLabelTex)
        val width = 768
        val height = 260
        val bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        val w = width.toFloat()
        val h = height.toFloat()
        canvas.drawColor(Color.rgb(21, 14, 10))
        val rect = RectF(5f, 5f, w - 5f, h - 5f)
        val radius = h * 0.17f
        val panel = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                5f, 5f, w - 5f, h - 5f,
                intArrayOf(Color.rgb(60, 42, 31), Color.rgb(40, 27, 19), Color.rgb(29, 19, 13)),
                floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP
            )
        }
        canvas.drawRoundRect(rect, radius, radius, panel)
        val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 5f
            color = Color.rgb(104, 198, 188)
            alpha = 190
        }
        canvas.drawRoundRect(RectF(9f, 9f, w - 9f, h - 9f), radius - 4f, radius - 4f, border)
        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 64f
            textAlign = Paint.Align.CENTER
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText("第 " + (pageIndex + 1) + " / " + pageCount.coerceAtLeast(1) + " 页", w * 0.5f, h * 0.50f, titlePaint)
        val subPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(231, 210, 187)
            textSize = 27f
            textAlign = Paint.Align.CENTER
        }
        canvas.drawText("共 " + totalItems + " 项素材", w * 0.5f, h * 0.76f, subPaint)
        pageLabelTex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
        bmp.recycle()
        pageLabelPage = pageIndex
        pageLabelCount = pageCount
        pageLabelTotal = totalItems
    }

    private fun createHintTexture(): Int {
        val width = 840
        val height = 176
        val w = width.toFloat()
        val h = height.toFloat()
        val bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.rgb(21, 14, 10))
        val rect = RectF(4f, 4f, w - 4f, h - 4f)
        val radius = 34f
        val gold = Color.rgb(236, 178, 78)
        val goldLight = Color.rgb(255, 226, 150)
        val panel = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                4f, 4f, w - 4f, h - 4f,
                intArrayOf(Color.rgb(60, 42, 31), Color.rgb(40, 27, 19), Color.rgb(29, 19, 13)),
                floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP
            )
        }
        canvas.drawRoundRect(rect, radius, radius, panel)
        val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 4f
            color = gold
            alpha = 170
        }
        canvas.drawRoundRect(RectF(7f, 7f, w - 7f, h - 7f), radius - 3f, radius - 3f, border)
        val cx = 80f
        val cy = 68f
        val r = 30f
        val halo = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = gold; alpha = 34 }
        canvas.drawCircle(cx, cy, r + 12f, halo)
        val badge = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                cx - r * 0.3f, cy - r * 0.35f, r * 1.9f,
                intArrayOf(goldLight, gold, darken(gold, 0.70f)),
                floatArrayOf(0f, 0.62f, 1f), Shader.TileMode.CLAMP
            )
        }
        canvas.drawCircle(cx, cy, r, badge)
        val icon = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 5.5f
            strokeCap = Paint.Cap.ROUND
            color = Color.rgb(40, 24, 15)
        }
        canvas.drawCircle(cx, cy, r * 0.42f, icon)
        val dot = Paint(icon).apply { style = Paint.Style.FILL }
        canvas.drawCircle(cx, cy, r * 0.12f, dot)
        val tick = r * 0.60f
        val tickEnd = r * 0.82f
        canvas.drawLine(cx, cy - tick, cx, cy - tickEnd, icon)
        canvas.drawLine(cx, cy + tick, cx, cy + tickEnd, icon)
        canvas.drawLine(cx - tick, cy, cx - tickEnd, cy, icon)
        canvas.drawLine(cx + tick, cy, cx + tickEnd, cy, icon)
        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 40f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText("正在校准视角", 136f, 64f, titlePaint)
        val subPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(231, 210, 187)
            textSize = 26f
        }
        canvas.drawText("请正视前方并保持不动，约 1 秒完成", 138f, 108f, subPaint)
        val tex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
        bmp.recycle()
        return tex
    }

    private fun createToastTexture(text: String, accentLight: Int, accent: Int): Int {
        val width = 760
        val height = 150
        val w = width.toFloat()
        val h = height.toFloat()
        val bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.rgb(21, 14, 10))
        val rect = RectF(4f, 4f, w - 4f, h - 4f)
        val radius = 42f
        val panel = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                4f, 4f, w - 4f, h - 4f,
                intArrayOf(Color.rgb(62, 44, 32), Color.rgb(41, 28, 20), Color.rgb(29, 19, 13)),
                floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP
            )
        }
        canvas.drawRoundRect(rect, radius, radius, panel)
        val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 5f
            color = accent
            alpha = 210
        }
        canvas.drawRoundRect(RectF(7f, 7f, w - 7f, h - 7f), radius - 3f, radius - 3f, border)
        val badge = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(76f - 14f, h * 0.5f - 16f, 62f, intArrayOf(accentLight, accent, darken(accent, 0.7f)),
                floatArrayOf(0f, 0.62f, 1f), Shader.TileMode.CLAMP)
        }
        canvas.drawCircle(76f, h * 0.5f, 32f, badge)
        val check = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 6f
            strokeCap = Paint.Cap.ROUND
            color = Color.rgb(40, 24, 15)
        }
        canvas.drawLine(62f, h * 0.5f, 72f, h * 0.5f + 10f, check)
        canvas.drawLine(72f, h * 0.5f + 10f, 92f, h * 0.5f - 12f, check)
        val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 46f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText(text, 130f, h * 0.62f, textPaint)
        val tex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
        bmp.recycle()
        return tex
    }

    private fun createEmptyTexture(): Int {
        val width = 1024
        val height = 400
        val bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        val w = width.toFloat()
        val h = height.toFloat()
        canvas.drawColor(Color.rgb(21, 14, 10))
        val rect = RectF(6f, 6f, w - 6f, h - 6f)
        val radius = 54f
        val panel = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                6f, 6f, w - 6f, h - 6f,
                intArrayOf(Color.rgb(62, 44, 32), Color.rgb(41, 28, 20), Color.rgb(29, 19, 13)),
                floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP
            )
        }
        canvas.drawRoundRect(rect, radius, radius, panel)
        val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 6f
            color = Color.rgb(236, 178, 78)
            alpha = 190
        }
        canvas.drawRoundRect(RectF(12f, 12f, w - 12f, h - 12f), radius - 6f, radius - 6f, border)
        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 78f
            textAlign = Paint.Align.CENTER
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText("还没有素材", w * 0.5f, h * 0.44f, titlePaint)
        val subPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(231, 210, 187)
            textSize = 36f
            textAlign = Paint.Align.CENTER
        }
        canvas.drawText("先在项目中上传图片或视频，再回到这里", w * 0.5f, h * 0.66f, subPaint)
        val tex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
        bmp.recycle()
        return tex
    }

    private fun darken(color: Int, factor: Float): Int = Color.rgb(
        (Color.red(color) * factor).toInt().coerceIn(0, 255),
        (Color.green(color) * factor).toInt().coerceIn(0, 255),
        (Color.blue(color) * factor).toInt().coerceIn(0, 255)
    )

    private fun beginOverlayBatch(viewProj: FloatArray, time: Float) {
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDepthMask(false)
        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_SRC_ALPHA, GLES30.GL_ONE_MINUS_SRC_ALPHA)
        GLES30.glUseProgram(res.overlayProgram)
        GLES30.glUniformMatrix4fv(res.overlayViewProjLoc, 1, false, viewProj, 0)
        GLES30.glUniform1i(res.overlayTexLoc, 0)
        GLES30.glUniform1f(res.overlayTimeLoc, time)
    }

    private fun endOverlayBatch() {
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
    }

    private fun drawOverlayQuad(
        texId: Int,
        center: Vec3,
        right: Vec3,
        up: Vec3,
        normal: Vec3,
        halfW: Float,
        halfH: Float,
        highlight: Float,
        opacity: Float,
        progress: Float = -1f,
    ) {
        if (texId == 0) return
        Mat4.modelFromBasis(center, right, up, normal, halfW, halfH, model)
        GLES30.glUniformMatrix4fv(res.overlayModelLoc, 1, false, model, 0)
        GLES30.glUniform1f(res.overlayHighlightLoc, highlight.coerceIn(0f, 1f))
        GLES30.glUniform1f(res.overlayProgressLoc, progress)
        GLES30.glUniform1f(res.overlayOpacityLoc, opacity.coerceIn(0f, 1f))
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, texId)
        res.quad.draw()
    }

    private fun drawAura(
        viewProj: FloatArray,
        center: Vec3,
        right: Vec3,
        up: Vec3,
        normal: Vec3,
        halfW: Float,
        halfH: Float,
        r: Float,
        g: Float,
        b: Float,
        alpha: Float,
        falloff: Float,
    ) {
        if (alpha <= 0.003f) return
        Mat4.modelFromBasis(center, right, up, normal, halfW, halfH, model)
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glDepthMask(false)
        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_ONE, GLES30.GL_ONE)
        GLES30.glUseProgram(res.auraProgram)
        GLES30.glUniformMatrix4fv(res.auraViewProjLoc, 1, false, viewProj, 0)
        GLES30.glUniformMatrix4fv(res.auraModelLoc, 1, false, model, 0)
        GLES30.glUniform1f(res.auraFalloffLoc, falloff)
        GLES30.glUniform4f(res.auraColorLoc, r, g, b, alpha)
        res.quad.draw()
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
    }

    /**
     * 墙面态牌位：四面墙回正牌、正面墙翻页/页码、空状态、门牌与门高亮。
     */
    fun drawPlaques(
        viewProj: FloatArray,
        target: GazeTarget?,
        hasItems: Boolean,
        pageIndex: Int,
        pageCount: Int,
        totalItems: Int,
        dt: Float,
        time: Float,
    ) {
        val canPrev = hasItems && pageIndex > 0
        val canNext = hasItems && pageIndex < pageCount - 1
        for (wall in 0 until 4) {
            val targetOn = target is GazeTarget.Recenter && target.wall == wall
            recenterHover[wall] = Fx.approach(recenterHover[wall], if (targetOn) 1f else 0f, 12f, dt)
        }
        pagePrevHover = Fx.approach(pagePrevHover, if (target == GazeTarget.PagePrev && canPrev) 1f else 0f, 12f, dt)
        pageNextHover = Fx.approach(pageNextHover, if (target == GazeTarget.PageNext && canNext) 1f else 0f, 12f, dt)
        doorHover = Fx.approach(doorHover, if (target == GazeTarget.Door) 1f else 0f, 12f, dt)

        // 高亮柔光
        for (wall in 0 until 4) {
            val hover = recenterHover[wall]
            if (hover > 0.01f) {
                val c = RoomSpec.recenterPlaqueCenter(wall) + RoomSpec.wallNormals[wall] * 0.006f
                drawAura(
                    viewProj, c, RoomSpec.wallRights[wall], RoomSpec.wallUps[wall], RoomSpec.wallNormals[wall],
                    RoomSpec.PLAQUE_HALF_W * 1.55f, RoomSpec.PLAQUE_HALF_H * 1.75f,
                    1f, 0.72f, 0.34f, 0.42f * hover, 1.8f
                )
            }
        }
        if (hasItems) {
            if (pagePrevHover > 0.01f) {
                val c = RoomSpec.pageButtonCenter(RoomSpec.PAGE_PREV_U) + RoomSpec.wallNormals[0] * 0.006f
                drawAura(
                    viewProj, c, RoomSpec.wallRights[0], RoomSpec.wallUps[0], RoomSpec.wallNormals[0],
                    RoomSpec.PAGE_BUTTON_HALF_W * 1.6f, RoomSpec.PAGE_BUTTON_HALF_H * 1.8f,
                    0.45f, 0.82f, 0.78f, 0.40f * pagePrevHover, 1.8f
                )
            }
            if (pageNextHover > 0.01f) {
                val c = RoomSpec.pageButtonCenter(RoomSpec.PAGE_NEXT_U) + RoomSpec.wallNormals[0] * 0.006f
                drawAura(
                    viewProj, c, RoomSpec.wallRights[0], RoomSpec.wallUps[0], RoomSpec.wallNormals[0],
                    RoomSpec.PAGE_BUTTON_HALF_W * 1.6f, RoomSpec.PAGE_BUTTON_HALF_H * 1.8f,
                    0.45f, 0.82f, 0.78f, 0.40f * pageNextHover, 1.8f
                )
            }
        }
        if (doorHover > 0.01f) {
            val c = RoomSpec.DOOR_CENTER + RoomSpec.DOOR_NORMAL * 0.02f
            drawAura(
                viewProj, c, RoomSpec.DOOR_RIGHT, RoomSpec.DOOR_UP, RoomSpec.DOOR_NORMAL,
                RoomSpec.DOOR_HALF_WIDTH * 1.18f, RoomSpec.DOOR_HALF_HEIGHT * 1.06f,
                1f, 0.70f, 0.36f, 0.36f * doorHover, 0.9f
            )
        }

        beginOverlayBatch(viewProj, time)
        if (!hasItems) {
            val c = RoomSpec.wallPoint(0, 0f, -0.26f, RoomSpec.PLAQUE_OFFSET + 0.02f)
            drawOverlayQuad(
                emptyTex, c, RoomSpec.wallRights[0], RoomSpec.wallUps[0], RoomSpec.wallNormals[0],
                1.28f, 0.50f, 0f, 1f
            )
        } else {
            ensurePageLabelTexture(pageIndex, pageCount, totalItems)
            val w0 = RoomSpec.wallNormals[0]
            val r0 = RoomSpec.wallRights[0]
            val u0 = RoomSpec.wallUps[0]
            val prevC = RoomSpec.pageButtonCenter(RoomSpec.PAGE_PREV_U)
            val prevS = 1f + 0.06f * pagePrevHover
            drawOverlayQuad(
                pagePrevTex, prevC + w0 * (0.012f * pagePrevHover), r0, u0, w0,
                RoomSpec.PAGE_BUTTON_HALF_W * prevS, RoomSpec.PAGE_BUTTON_HALF_H * prevS,
                if (canPrev) pagePrevHover else 0f, if (canPrev) 1f else 0.42f
            )
            val nextC = RoomSpec.pageButtonCenter(RoomSpec.PAGE_NEXT_U)
            val nextS = 1f + 0.06f * pageNextHover
            drawOverlayQuad(
                pageNextTex, nextC + w0 * (0.012f * pageNextHover), r0, u0, w0,
                RoomSpec.PAGE_BUTTON_HALF_W * nextS, RoomSpec.PAGE_BUTTON_HALF_H * nextS,
                if (canNext) pageNextHover else 0f, if (canNext) 1f else 0.42f
            )
            val labelC = RoomSpec.pageButtonCenter(RoomSpec.PAGE_LABEL_U)
            drawOverlayQuad(
                pageLabelTex, labelC, r0, u0, w0,
                RoomSpec.PAGE_LABEL_HALF_W, RoomSpec.PAGE_LABEL_HALF_H,
                0f, 1f
            )
        }
        for (wall in 0 until 4) {
            val hover = recenterHover[wall]
            val s = 1f + 0.06f * hover
            val c = RoomSpec.recenterPlaqueCenter(wall) + RoomSpec.wallNormals[wall] * (0.012f * hover)
            drawOverlayQuad(
                recenterTex, c, RoomSpec.wallRights[wall], RoomSpec.wallUps[wall], RoomSpec.wallNormals[wall],
                RoomSpec.PLAQUE_HALF_W * s, RoomSpec.PLAQUE_HALF_H * s,
                hover, 1f
            )
        }
        // 门牌：低位贴在门板上，作为门的一部分（不是独立退出牌）
        val doorSignCenter = Vec3(RoomSpec.DOOR_CENTER_X, 0.10f, RoomSpec.WALL_HALF - 0.032f)
        val doorS = 1f + 0.05f * doorHover
        drawOverlayQuad(
            doorSignTex, doorSignCenter, RoomSpec.DOOR_RIGHT, RoomSpec.DOOR_UP, RoomSpec.DOOR_NORMAL,
            0.30f * doorS, 0.094f * doorS, doorHover, 1f
        )
        endOverlayBatch()
    }

    /**
     * 舞台下方按钮牌：播放/暂停（图片时不可用、暗显）与返回素材墙。
     */
    fun drawStageButtons(
        viewProj: FloatArray,
        panel: StagePanel,
        target: GazeTarget?,
        playIntent: Boolean,
        playAvailable: Boolean,
        dt: Float,
        time: Float,
        appear: Float,
        opacity: Float,
    ) {
        val op = opacity.coerceIn(0f, 1f)
        if (op <= 0.002f) return
        backHover = Fx.approach(backHover, if (target == GazeTarget.BackButton) 1f else 0f, 12f, dt)
        playHover = Fx.approach(playHover, if (target == GazeTarget.PlayPause && playAvailable) 1f else 0f, 12f, dt)

        val backBase = panel.origin + panel.right * panel.backCenterU + panel.up * panel.backCenterV + panel.normal * 0.012f
        val playBase = panel.origin + panel.right * panel.playCenterU + panel.up * panel.playCenterV + panel.normal * 0.012f
        if (backHover > 0.01f) {
            drawAura(
                viewProj, backBase + panel.normal * 0.002f, panel.right, panel.up, panel.normal,
                panel.backWidth * 0.5f * 1.55f, panel.backHeight * 0.5f * 1.75f,
                1f, 0.72f, 0.34f, 0.42f * backHover * op, 1.8f
            )
        }
        if (playHover > 0.01f) {
            drawAura(
                viewProj, playBase + panel.normal * 0.002f, panel.right, panel.up, panel.normal,
                panel.playWidth * 0.5f * 1.55f, panel.playHeight * 0.5f * 1.75f,
                1f, 0.72f, 0.34f, 0.42f * playHover * op, 1.8f
            )
        }
        beginOverlayBatch(viewProj, time)
        val appearClamped = appear.coerceIn(0f, 1f)
        val bScale = (1f + 0.06f * backHover) * (0.86f + 0.14f * appearClamped)
        drawOverlayQuad(
            backTex, backBase + panel.normal * (0.014f * backHover), panel.right, panel.up, panel.normal,
            panel.backWidth * 0.5f * bScale, panel.backHeight * 0.5f * bScale,
            backHover, op
        )
        val pScale = (1f + 0.06f * playHover) * (0.86f + 0.14f * appearClamped)
        val tex = if (playIntent && playAvailable) pauseTex else playTex
        drawOverlayQuad(
            tex, playBase + panel.normal * (0.014f * playHover), panel.right, panel.up, panel.normal,
            panel.playWidth * 0.5f * pScale, panel.playHeight * 0.5f * pScale,
            if (playAvailable) playHover else 0f, if (playAvailable) op else op * 0.45f
        )
        endOverlayBatch()
    }

    fun drawCalibrationHint(
        viewProj: FloatArray,
        forward: Vec3,
        right: Vec3,
        up: Vec3,
        holdProgress: Float,
        time: Float,
    ) {
        if (calibHintTex == 0) return
        val f = forward.normalized()
        val r = right.normalized()
        val u = up.normalized()
        val width = 1.22f
        val height = width * 176f / 840f
        val center = f * 1.6f - u * 0.345f
        Mat4.modelFromBasis(center, r, u, -f, width * 0.5f, height * 0.5f, model)
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDepthMask(false)
        GLES30.glUseProgram(res.overlayProgram)
        GLES30.glUniformMatrix4fv(res.overlayViewProjLoc, 1, false, viewProj, 0)
        GLES30.glUniform1i(res.overlayTexLoc, 0)
        GLES30.glUniformMatrix4fv(res.overlayModelLoc, 1, false, model, 0)
        GLES30.glUniform1f(res.overlayTimeLoc, time)
        GLES30.glUniform1f(res.overlayHighlightLoc, 0.16f + 0.10f * sin(time * 2.6f))
        GLES30.glUniform1f(res.overlayProgressLoc, holdProgress.coerceIn(0f, 1f))
        GLES30.glUniform1f(res.overlayOpacityLoc, 1f)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, calibHintTex)
        res.quad.draw()
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
    }

    fun drawToast(
        viewProj: FloatArray,
        forward: Vec3,
        right: Vec3,
        up: Vec3,
        auto: Boolean,
        opacity: Float,
        scale: Float,
        time: Float,
    ) {
        val tex = if (auto) toastAutoTex else toastManualTex
        if (tex == 0 || opacity <= 0.002f) return
        val f = forward.normalized()
        val r = right.normalized()
        val u = up.normalized()
        val s = scale.coerceIn(0.6f, 1.25f)
        val width = 0.98f * s
        val height = width * 150f / 760f
        val center = f * 1.5f - u * 0.315f
        Mat4.modelFromBasis(center, r, u, -f, width * 0.5f, height * 0.5f, model)
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_SRC_ALPHA, GLES30.GL_ONE_MINUS_SRC_ALPHA)
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDepthMask(false)
        GLES30.glUseProgram(res.overlayProgram)
        GLES30.glUniformMatrix4fv(res.overlayViewProjLoc, 1, false, viewProj, 0)
        GLES30.glUniform1i(res.overlayTexLoc, 0)
        GLES30.glUniformMatrix4fv(res.overlayModelLoc, 1, false, model, 0)
        GLES30.glUniform1f(res.overlayTimeLoc, time)
        GLES30.glUniform1f(res.overlayHighlightLoc, 0f)
        GLES30.glUniform1f(res.overlayProgressLoc, -1f)
        GLES30.glUniform1f(res.overlayOpacityLoc, opacity.coerceIn(0f, 1f))
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, tex)
        res.quad.draw()
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
    }

    fun drawCursor(
        viewProj: FloatArray,
        forward: Vec3,
        right: Vec3,
        up: Vec3,
        hitDistance: Float,
        progress: Float,
        active: Boolean,
        time: Float,
        pulse: Float,
    ) {
        val f = forward.normalized()
        val center = f * hitDistance
        val half = hitDistance * CURSOR_TAN_HALF
        Mat4.modelFromBasis(center, right, up, -f, half, half, model)
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDepthMask(false)
        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_SRC_ALPHA, GLES30.GL_ONE_MINUS_SRC_ALPHA)
        GLES30.glUseProgram(res.cursorProgram)
        GLES30.glUniformMatrix4fv(res.cursorViewProjLoc, 1, false, viewProj, 0)
        GLES30.glUniformMatrix4fv(res.cursorModelLoc, 1, false, model, 0)
        GLES30.glUniform1f(res.cursorProgressLoc, progress.coerceIn(0f, 1f))
        GLES30.glUniform1f(res.cursorActiveLoc, if (active) 1f else 0f)
        GLES30.glUniform1f(res.cursorTimeLoc, time)
        GLES30.glUniform1f(res.cursorPulseLoc, pulse.coerceIn(0f, 1f))
        res.quad.draw()
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
    }

    fun release() {
        val textures = intArrayOf(
            recenterTex, pagePrevTex, pageNextTex, pageLabelTex, playTex, pauseTex,
            backTex, doorSignTex, calibHintTex, toastAutoTex, toastManualTex, emptyTex
        )
        for (t in textures) if (t != 0) GlUtil.deleteTexture(t)
        recenterTex = 0; pagePrevTex = 0; pageNextTex = 0; pageLabelTex = 0
        pageLabelPage = -1; pageLabelCount = -1; pageLabelTotal = -1
        playTex = 0; pauseTex = 0; backTex = 0; doorSignTex = 0
        calibHintTex = 0; toastAutoTex = 0; toastManualTex = 0; emptyTex = 0
    }

    companion object {
        private const val ICON_NONE = 0
        private const val ICON_ROTATE = 1
        private const val ICON_PREV = 2
        private const val ICON_NEXT = 3
        private const val ICON_PLAY = 4
        private const val ICON_PAUSE = 5
        private const val ICON_BACK = 6
        private const val ICON_DOOR = 7
        /** 中央准星指示器视觉半角（tan）；仅影响绘制大小，命中仍按屏幕中心射线。 */
        private const val CURSOR_TAN_HALF = 0.075f
    }
}
