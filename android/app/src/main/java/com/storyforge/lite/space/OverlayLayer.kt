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
import java.util.Locale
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
    private var analysisButtonTex = 0
    private var analysisButtonLabel = ""
    private var analysisCardTex = 0
    private var analysisCardKey = ""
    private var statusBoardTex = 0
    private var statusBoardKey = ""
    private var autoCutTex = 0
    private var viewRenderTex = 0
    private var viewRenderDisabledTex = 0
    private var viewRenderActiveTex = 0
    private var editTex = 0
    private var voiceTex = 0
    private var voiceTexKey = ""
    private var confirmCardTex = 0
    private var confirmCardKey = ""
    private var confirmYesTex = 0
    private var confirmNoTex = 0
    private var voiceHover = 0f
    private var confirmYesHover = 0f
    private var confirmNoHover = 0f
    private val model = FloatArray(16)

    private val recenterHover = FloatArray(4)
    private var pagePrevHover = 0f
    private var pageNextHover = 0f
    private var backHover = 0f
    private var playHover = 0f
    private var doorHover = 0f
    private var analysisStartHover = 0f
    private var autoCutHover = 0f
    private var renderHover = 0f
    private var editHover = 0f
    private val statusRowHover = FloatArray(6)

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
        val stageW = 900
        val stageH = 310
        playTex = createButtonTexture("播放", "", gold, goldLight, stageW, stageH, ICON_PLAY, 118f, 30f, 182f)
        pauseTex = createButtonTexture("暂停", "", gold, goldLight, stageW, stageH, ICON_PAUSE, 118f, 30f, 182f)
        backTex = createButtonTexture("返回素材墙", "", gold, goldLight, stageW, stageH, ICON_BACK, 108f, 30f, 182f)
        autoCutTex = createButtonTexture("开始自动剪辑", "", teal, tealLight, stageW, stageH, ICON_SCISSOR, 104f, 30f, 182f)
        viewRenderTex = createButtonTexture("查看成片", "", gold, goldLight, stageW, stageH, ICON_FILM, 118f, 30f, 182f)
        viewRenderDisabledTex = createButtonTexture(
            "查看成片", "未导出", Color.rgb(132, 124, 116), Color.rgb(176, 168, 160), stageW, stageH, ICON_FILM, 94f, 54f, 182f,
        )
        viewRenderActiveTex = createButtonTexture("查看成片", "播放中 · 点按返回", teal, tealLight, stageW, stageH, ICON_FILM, 86f, 34f, 182f)
        editTex = createButtonTexture("打开项目编辑", "", gold, goldLight, stageW, stageH, ICON_EDIT, 104f, 30f, 182f)
        confirmYesTex = createChoiceTexture("确认", gold, goldLight, 520, 200)
        confirmNoTex = createChoiceTexture("取消", coral, coralLight, 520, 200)
        voiceTex = 0
        voiceTexKey = ""
        confirmCardTex = 0
        confirmCardKey = ""
        doorSignTex = createButtonTexture("推门离开", "注视 1.3 秒 / 点按", coral, coralLight, 768, 240, ICON_DOOR, 58f, 26f, 176f)
        calibHintTex = createHintTexture()
        toastAutoTex = createToastTexture("视角已自动校准", goldLight, gold)
        toastManualTex = createToastTexture("视角已回正", goldLight, gold)
        emptyTex = createEmptyTexture()
        analysisButtonTex = 0
        analysisButtonLabel = ""
        analysisCardTex = 0
        analysisCardKey = ""
        statusBoardTex = 0
        statusBoardKey = ""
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
            ICON_ANALYSIS -> {
                val rr = r * 0.46f
                canvas.drawCircle(cx - r * 0.12f, cy - r * 0.12f, rr, paint)
                canvas.drawLine(cx + r * 0.28f, cy + r * 0.28f, cx + r * 0.75f, cy + r * 0.75f, paint)
            }
            ICON_SCISSOR -> {
                val l = r * 0.62f
                canvas.drawLine(cx - l * 0.75f, cy - l * 0.65f, cx + l * 0.65f, cy + l * 0.55f, paint)
                canvas.drawLine(cx + l * 0.75f, cy - l * 0.65f, cx - l * 0.65f, cy + l * 0.55f, paint)
                canvas.drawCircle(cx - l * 0.62f, cy + l * 0.58f, l * 0.24f, paint)
                canvas.drawCircle(cx + l * 0.62f, cy + l * 0.58f, l * 0.24f, paint)
            }
            ICON_FILM -> {
                val l = r * 0.72f
                canvas.drawRoundRect(RectF(cx - l, cy - l * 0.66f, cx + l, cy + l * 0.66f), l * 0.16f, l * 0.16f, paint)
                val path = Path()
                path.moveTo(cx - l * 0.26f, cy - l * 0.36f)
                path.lineTo(cx + l * 0.42f, cy)
                path.lineTo(cx - l * 0.26f, cy + l * 0.36f)
                path.close()
                canvas.drawPath(path, fill)
            }
            ICON_EDIT -> {
                val l = r * 0.68f
                canvas.drawLine(cx - l * 0.75f, cy + l * 0.72f, cx + l * 0.62f, cy - l * 0.72f, paint)
                canvas.drawLine(cx + l * 0.26f, cy - l * 0.78f, cx + l * 0.78f, cy - l * 0.26f, paint)
                canvas.drawLine(cx - l * 0.82f, cy + l * 0.80f, cx - l * 0.36f, cy + l * 0.68f, paint)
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

    private fun drawWrappedText(
        canvas: Canvas,
        text: String,
        paint: Paint,
        x: Float,
        top: Float,
        maxWidth: Float,
        maxLines: Int,
        lineHeight: Float,
    ): Float {
        if (maxLines <= 0) return top
        val lines = ArrayList<String>()
        var truncated = false
        val paragraphs = text.split('\n')
        for (p in paragraphs) {
            if (lines.size >= maxLines) {
                truncated = true
                break
            }
            val trimmed = p.trim()
            if (trimmed.isEmpty()) {
                lines.add("")
                continue
            }
            var start = 0
            while (start < trimmed.length) {
                if (lines.size >= maxLines) {
                    truncated = true
                    break
                }
                var count = paint.breakText(trimmed, start, trimmed.length, true, maxWidth, null)
                if (count <= 0) count = 1
                if (count > 1 && start + count < trimmed.length && Character.isHighSurrogate(trimmed[start + count - 1])) count--
                var end = start + count
                if (end > trimmed.length) end = trimmed.length
                lines.add(trimmed.substring(start, end))
                start = end
            }
        }
        if (truncated && lines.size == maxLines && lines.isNotEmpty()) {
            var last = lines[lines.size - 1]
            while (last.isNotEmpty() && paint.measureText(last + "…") > maxWidth) {
                last = last.substring(0, last.length - 1)
            }
            lines[lines.size - 1] = last + "…"
        }
        val fm = paint.fontMetrics
        var baseline = top - fm.ascent
        for (line in lines) {
            canvas.drawText(line, x, baseline, paint)
            baseline += lineHeight
        }
        return baseline - lineHeight + fm.descent
    }

    private fun ellipsize(text: String, paint: Paint, maxWidth: Float): String {
        if (paint.measureText(text) <= maxWidth) return text
        var end = text.length
        while (end > 0 && paint.measureText(text.substring(0, end) + "…") > maxWidth) end--
        return if (end <= 0) "…" else text.substring(0, end) + "…"
    }

    private fun formatDuration(ms: Int?): String {
        if (ms == null || ms < 0) return "—"
        val totalSeconds = ms / 1000
        val minutes = totalSeconds / 60
        val seconds = totalSeconds % 60
        return String.format(Locale.US, "%02d:%02d", minutes, seconds)
    }

    private fun ensureAnalysisButtonTexture(label: String) {
        val safe = label.ifBlank { "开始分析" }
        if (analysisButtonTex != 0 && analysisButtonLabel == safe) return
        if (analysisButtonTex != 0) GlUtil.deleteTexture(analysisButtonTex)
        val gold = Color.rgb(236, 178, 78)
        val goldLight = Color.rgb(255, 226, 150)
        analysisButtonTex = createButtonTexture(
            safe, "", gold, goldLight, 700, 216, ICON_ANALYSIS, 86f, 28f, 160f,
        )
        analysisButtonLabel = safe
    }

    private fun ensureAnalysisCardTexture(
        state: SpaceAnalysisState,
        mediaName: String,
        width: Int,
        height: Int,
    ) {
        val s = state
        val key = listOf(
            s.phase.name, s.statusText, s.progress.toString(), s.canStart.toString(), s.startLabel,
            s.summary.title, s.summary.oneLine, s.summary.durationMs?.toString() ?: "",
            s.summary.sceneCount?.toString() ?: "", s.error, mediaName, width.toString(), height.toString(),
        ).joinToString("|")
        if (analysisCardTex != 0 && analysisCardKey == key) return
        if (analysisCardTex != 0) GlUtil.deleteTexture(analysisCardTex)
        val W = 760
        val H = 1040
        val bmp = Bitmap.createBitmap(W, H, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.rgb(21, 14, 10))
        val w = W.toFloat()
        val h = H.toFloat()
        val radius = 52f
        val panelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                6f, 6f, w - 6f, h - 6f,
                intArrayOf(Color.rgb(62, 44, 32), Color.rgb(40, 27, 19), Color.rgb(27, 18, 12)),
                floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP
            )
        }
        canvas.drawRoundRect(RectF(6f, 6f, w - 6f, h - 6f), radius, radius, panelPaint)
        val accent = when (s.phase) {
            SpaceAnalysisPhase.READY -> Color.rgb(104, 198, 188)
            SpaceAnalysisPhase.FAILED, SpaceAnalysisPhase.INTERRUPTED, SpaceAnalysisPhase.INDEX_FAILED -> Color.rgb(232, 116, 92)
            else -> Color.rgb(236, 178, 78)
        }
        val accentLight = when (s.phase) {
            SpaceAnalysisPhase.READY -> Color.rgb(180, 238, 228)
            SpaceAnalysisPhase.FAILED, SpaceAnalysisPhase.INTERRUPTED, SpaceAnalysisPhase.INDEX_FAILED -> Color.rgb(255, 186, 156)
            else -> Color.rgb(255, 226, 150)
        }
        val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 6f
            color = accent
            alpha = 215
        }
        canvas.drawRoundRect(RectF(13f, 13f, w - 13f, h - 13f), radius - 7f, radius - 7f, border)
        val pad = 44f
        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = accentLight
            textSize = 48f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText("分析信息", pad, 84f, titlePaint)
        val statusPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 46f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText(ellipsize(s.statusText, statusPaint, w - pad * 2f), pad, 150f, statusPaint)
        val namePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(205, 190, 172)
            textSize = 30f
        }
        canvas.drawText(ellipsize(mediaName.ifBlank { "素材" }, namePaint, w - pad * 2f), pad, 198f, namePaint)
        val divider = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(76, 255, 226, 150)
            strokeWidth = 2.5f
        }
        canvas.drawLine(pad, 226f, w - pad, 226f, divider)
        val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(210, 194, 172)
            textSize = 34f
        }
        val valuePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 42f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
            textAlign = Paint.Align.RIGHT
        }
        val rows = listOf(
            "时长" to formatDuration(s.summary.durationMs),
            "分辨率" to if (width > 0 && height > 0) width.toString() + "×" + height.toString() else "—",
            "场景数" to (s.summary.sceneCount?.toString() ?: "—"),
        )
        var y = 292f
        for ((label, value) in rows) {
            canvas.drawText(label, pad, y, labelPaint)
            canvas.drawText(value, w - pad, y, valuePaint)
            y += 60f
        }
        canvas.drawLine(pad, 446f, w - pad, 446f, divider)
        val sectionPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(210, 194, 172)
            textSize = 32f
        }
        canvas.drawText("识别到的人声 / 画面", pad, 506f, sectionPaint)
        val bodyText = when (s.phase) {
            SpaceAnalysisPhase.READY -> s.summary.oneLine.ifBlank { "暂无摘要" }
            SpaceAnalysisPhase.NOT_ANALYZED -> "尚未分析，点下方按钮开始分析。"
            SpaceAnalysisPhase.QUEUED, SpaceAnalysisPhase.RUNNING, SpaceAnalysisPhase.INDEXING -> "正在处理该素材，完成后显示摘要。"
            SpaceAnalysisPhase.FAILED, SpaceAnalysisPhase.INTERRUPTED -> {
                val err = s.error.trim()
                when {
                    err == "PROCESS_INTERRUPTED" -> "任务已中断，可重新分析。"
                    err.isNotEmpty() -> "分析失败：" + err
                    else -> "分析失败，可重新分析。"
                }
            }
            SpaceAnalysisPhase.INDEX_FAILED -> "分析已完成，但索引失败；可重新整理索引。"
        }
        val bodyPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(248, 241, 232)
            textSize = 46f
        }
        drawWrappedText(canvas, bodyText, bodyPaint, pad, 540f, w - pad * 2f, 8, 52f)
        if (s.phase == SpaceAnalysisPhase.QUEUED || s.phase == SpaceAnalysisPhase.RUNNING || s.phase == SpaceAnalysisPhase.INDEXING) {
            val barLeft = pad
            val barRight = w - pad
            val barTop = 982f
            val barBottom = 1004f
            val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.rgb(58, 44, 34) }
            canvas.drawRoundRect(RectF(barLeft, barTop, barRight, barBottom), 10f, 10f, bgPaint)
            val fillRight = barLeft + (barRight - barLeft) * (s.progress.coerceIn(0, 100) / 100f)
            if (fillRight > barLeft + 1f) {
                val barPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = accent }
                canvas.drawRoundRect(RectF(barLeft, barTop, fillRight, barBottom), 10f, 10f, barPaint)
            }
        }
        analysisCardTex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
        bmp.recycle()
        analysisCardKey = key
    }

    private fun ensureStatusBoardTexture(snapshot: SpaceSnapshot): Int {
        val visible = snapshot.visibleTasks
        val hidden = snapshot.hiddenTaskCount
        val projectCount = snapshot.processingProjectCount
        val key = buildString {
            append(projectCount).append('|').append(hidden)
            for (t in visible) {
                append('|').append(t.projectId).append(':').append(t.stage.name)
                    .append(':').append(t.progress).append(':').append(t.projectName)
            }
        }
        if (statusBoardTex != 0 && statusBoardKey == key) return statusBoardTex
        if (statusBoardTex != 0) GlUtil.deleteTexture(statusBoardTex)
        val W = 1200
        val H = 657
        val bmp = Bitmap.createBitmap(W, H, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.rgb(21, 14, 10))
        val w = W.toFloat()
        val h = H.toFloat()
        val radius = 46f
        val panel = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                6f, 6f, w - 6f, h - 6f,
                intArrayOf(Color.rgb(58, 42, 32), Color.rgb(38, 26, 19), Color.rgb(26, 17, 12)),
                floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP
            )
        }
        canvas.drawRoundRect(RectF(6f, 6f, w - 6f, h - 6f), radius, radius, panel)
        val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 5f
            color = Color.rgb(236, 178, 78)
            alpha = 200
        }
        canvas.drawRoundRect(RectF(12f, 12f, w - 12f, h - 12f), radius - 6f, radius - 6f, border)
        val headerTitle = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(255, 226, 150)
            textSize = 30f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText("任务状态", 44f, 62f, headerTitle)
        if (visible.isEmpty()) {
            val idlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = Color.WHITE
                textSize = 64f
                textAlign = Paint.Align.CENTER
                typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
            }
            canvas.drawText("空闲", w * 0.5f, h * 0.52f, idlePaint)
            val sub = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = Color.rgb(205, 188, 166)
                textSize = 30f
                textAlign = Paint.Align.CENTER
            }
            canvas.drawText("当前没有正在处理的项目", w * 0.5f, h * 0.65f, sub)
        } else {
            val headerRight = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = Color.WHITE
                textSize = 32f
                textAlign = Paint.Align.RIGHT
                typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
            }
            canvas.drawText("正在处理 " + projectCount + " 个项目", w - 44f, 62f, headerRight)
            if (hidden > 0) {
                val more = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                    color = Color.rgb(205, 188, 166)
                    textSize = 22f
                    textAlign = Paint.Align.RIGHT
                }
                canvas.drawText("另有 " + hidden + " 项任务未显示", w - 44f, 96f, more)
            }
            val layout = RoomSpec.statusRowsLayout(visible.size)
            if (layout != null) {
                val boardTop = RoomSpec.STATUS_CENTER_V + RoomSpec.STATUS_HALF_H
                val boardH = RoomSpec.STATUS_HALF_H * 2f
                val rowNamePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                    color = Color.WHITE
                    textSize = 29f
                    typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                }
                val rowBg = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.argb(90, 88, 64, 46) }
                val barBg = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.rgb(58, 44, 34) }
                for (i in visible.indices) {
                    val item = visible[i]
                    val centerV = layout.firstCenterV - layout.rowHeight * i
                    val rowTopV = centerV + layout.rowHeight * 0.5f
                    val yTop = (boardTop - rowTopV) / boardH * h
                    val rowPx = layout.rowHeight / boardH * h
                    val insetY = rowPx * 0.08f
                    canvas.drawRoundRect(RectF(22f, yTop + insetY, w - 22f, yTop + rowPx - insetY), 14f, 14f, rowBg)
                    val stageColor = when (item.stage) {
                        SpaceTaskStage.ANALYSIS -> Color.rgb(255, 226, 150)
                        SpaceTaskStage.EDITING -> Color.rgb(180, 238, 228)
                        SpaceTaskStage.EXPORTING -> Color.rgb(255, 186, 156)
                    }
                    val baseline = yTop + rowPx * 0.40f
                    canvas.drawText(ellipsize(item.projectName, rowNamePaint, w * 0.50f), 48f, baseline, rowNamePaint)
                    val rightPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        color = stageColor
                        textSize = 27f
                        textAlign = Paint.Align.RIGHT
                        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                    }
                    canvas.drawText(item.stage.label + " " + item.progress.coerceIn(0, 100) + "%", w - 48f, baseline, rightPaint)
                    val barTop = yTop + rowPx * 0.60f
                    val barBottom = barTop + 10f
                    canvas.drawRoundRect(RectF(48f, barTop, w - 48f, barBottom), 5f, 5f, barBg)
                    val fillRight = 48f + (w - 96f) * (item.progress.coerceIn(0, 100) / 100f)
                    if (fillRight > 49f) {
                        val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = stageColor }
                        canvas.drawRoundRect(RectF(48f, barTop, fillRight, barBottom), 5f, 5f, fillPaint)
                    }
                }
            }
        }
        statusBoardTex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
        bmp.recycle()
        statusBoardKey = key
        return statusBoardTex
    }

    private fun createChoiceTexture(label: String, accent: Int, accentLight: Int, width: Int, height: Int): Int {
        val w = width.toFloat()
        val h = height.toFloat()
        val bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.rgb(21, 14, 10))
        val rect = RectF(5f, 5f, w - 5f, h - 5f)
        val radius = h * 0.20f
        val panel = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                5f, 5f, w - 5f, h - 5f,
                intArrayOf(Color.rgb(74, 52, 38), Color.rgb(46, 31, 22), Color.rgb(30, 20, 14)),
                floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP
            )
        }
        canvas.drawRoundRect(rect, radius, radius, panel)
        val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 6f
            color = accent
            alpha = 220
        }
        canvas.drawRoundRect(RectF(10f, 10f, w - 10f, h - 10f), radius - 4f, radius - 4f, border)
        val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = h * 0.46f
            color = accentLight
            textAlign = Paint.Align.CENTER
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText(label, w * 0.5f, h * 0.5f - (textPaint.ascent() + textPaint.descent()) * 0.5f, textPaint)
        val tex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
        bmp.recycle()
        return tex
    }

    private fun ensureVoiceTexture(voice: SpaceVoiceUi) {
        val key = voice.toggleLabel + "|" + (if (voice.toggleWarning) "w" else "n") + "|" + (if (voice.enabled) "1" else "0")
        if (voiceTex != 0 && key == voiceTexKey) return
        val width = 816
        val height = 240
        val w = width.toFloat()
        val h = height.toFloat()
        val accent = when {
            voice.toggleWarning -> Color.rgb(232, 116, 92)
            voice.enabled -> Color.rgb(104, 198, 188)
            else -> Color.rgb(236, 178, 78)
        }
        val accentLight = when {
            voice.toggleWarning -> Color.rgb(255, 196, 168)
            voice.enabled -> Color.rgb(188, 242, 232)
            else -> Color.rgb(255, 226, 150)
        }
        val bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.rgb(21, 14, 10))
        val rect = RectF(5f, 5f, w - 5f, h - 5f)
        val radius = h * 0.17f
        val panel = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                5f, 5f, w - 5f, h - 5f,
                intArrayOf(Color.rgb(66, 46, 35), Color.rgb(43, 29, 21), Color.rgb(29, 19, 13)),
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
        canvas.drawRoundRect(RectF(9f, 9f, w - 9f, h - 9f), radius - 3f, radius - 3f, border)
        val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 86f
            color = accentLight
            textAlign = Paint.Align.CENTER
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        var label = voice.toggleLabel
        while (label.length > 1 && labelPaint.measureText(label) > w - 70f) label = label.dropLast(2) + "…"
        canvas.drawText(label, w * 0.5f, h * 0.5f - (labelPaint.ascent() + labelPaint.descent()) * 0.5f, labelPaint)
        val tex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
        bmp.recycle()
        if (voiceTex != 0) GlUtil.deleteTexture(voiceTex)
        voiceTex = tex
        voiceTexKey = key
    }

    private fun ensureConfirmCardTexture(request: SpaceConfirmRequest) {
        val key = request.userText + "|" + request.actionText
        if (confirmCardTex != 0 && key == confirmCardKey) return
        val width = 1240
        val height = 640
        val w = width.toFloat()
        val h = height.toFloat()
        val bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.rgb(21, 14, 10))
        val panel = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                5f, 5f, w - 5f, h - 5f,
                intArrayOf(Color.rgb(64, 45, 34), Color.rgb(42, 29, 21), Color.rgb(27, 18, 13)),
                floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP
            )
        }
        canvas.drawRoundRect(RectF(6f, 6f, w - 6f, h - 6f), 44f, 44f, panel)
        val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 7f
            color = Color.rgb(236, 178, 78)
            alpha = 220
        }
        canvas.drawRoundRect(RectF(12f, 12f, w - 12f, h - 12f), 38f, 38f, border)

        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 58f
            color = Color.rgb(255, 224, 150)
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText("确认执行？", 56f, 88f, titlePaint)

        val tagPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 36f
            color = Color.rgb(160, 220, 212)
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val bodyPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 44f
            color = Color.rgb(246, 238, 224)
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.NORMAL)
        }
        val actionPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 48f
            color = Color.rgb(255, 214, 140)
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText("识别到的话", 56f, 152f, tagPaint)
        val userLines = wrapLines(request.userText, bodyPaint, w - 112f, 2)
        var y = 210f
        for (line in userLines) {
            canvas.drawText(line, 56f, y, bodyPaint)
            y += 56f
        }
        val actionTop = maxOf(y + 34f, 330f)
        canvas.drawText("AI 理解要做的事", 56f, actionTop, tagPaint)
        val actionLines = wrapLines(request.actionText, actionPaint, w - 112f, 2)
        y = actionTop + 62f
        for (line in actionLines) {
            canvas.drawText(line, 56f, y, actionPaint)
            y += 60f
        }
        val hintPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 27f
            color = Color.rgb(196, 184, 168)
            textAlign = Paint.Align.RIGHT
        }
        canvas.drawText("注视确认 1.3 秒 / 移开放弃 · 手持点按", w - 56f, 82f, hintPaint)
        val tex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
        bmp.recycle()
        if (confirmCardTex != 0) GlUtil.deleteTexture(confirmCardTex)
        confirmCardTex = tex
        confirmCardKey = key
    }

    private fun wrapLines(text: String, paint: Paint, maxWidth: Float, maxLines: Int): List<String> {
        val clean = text.trim().replace(Regex("\\s+"), " ")
        if (clean.isEmpty()) return emptyList()
        val result = ArrayList<String>()
        var start = 0
        while (start < clean.length && result.size < maxLines) {
            var end = start + 1
            var lastFit = start + 1
            while (end <= clean.length) {
                if (paint.measureText(clean.substring(start, end)) > maxWidth) break
                lastFit = end
                end += 1
            }
            lastFit = lastFit.coerceAtMost(clean.length)
            var piece = clean.substring(start, lastFit).trim()
            start = lastFit
            while (start < clean.length && clean[start] == ' ') start += 1
            if (result.size == maxLines - 1 && start < clean.length) {
                while (piece.length > 1 && paint.measureText(piece + "…") > maxWidth) piece = piece.dropLast(1)
                piece += "…"
                start = clean.length
            }
            if (piece.isNotEmpty()) result.add(piece)
        }
        return result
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
        voice: SpaceVoiceUi,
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
        voiceHover = Fx.approach(voiceHover, if (target == GazeTarget.VoiceToggle) 1f else 0f, 12f, dt)
        ensureVoiceTexture(voice)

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
        if (voiceHover > 0.01f) {
            val c = RoomSpec.voicePlateCenter() + RoomSpec.wallNormals[0] * 0.006f
            drawAura(
                viewProj, c, RoomSpec.wallRights[0], RoomSpec.wallUps[0], RoomSpec.wallNormals[0],
                RoomSpec.VOICE_HALF_W * 1.55f, RoomSpec.VOICE_HALF_H * 1.85f,
                0.55f, 0.85f, 0.78f, 0.40f * voiceHover, 1.8f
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
        run {
            val hover = voiceHover
            val s = 1f + 0.06f * hover
            val c = RoomSpec.voicePlateCenter() + RoomSpec.wallNormals[0] * (0.012f * hover)
            drawOverlayQuad(
                voiceTex, c, RoomSpec.wallRights[0], RoomSpec.wallUps[0], RoomSpec.wallNormals[0],
                RoomSpec.VOICE_HALF_W * s, RoomSpec.VOICE_HALF_H * s,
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
     * 舞台覆盖层：右侧分析信息牌与「开始分析」按钮、下方 5 个按钮牌（返回素材墙 / 播放暂停 /
     * 开始自动剪辑 / 查看成片 / 打开项目编辑）。
     */
    fun drawStage(
        viewProj: FloatArray,
        panel: StagePanel,
        target: GazeTarget?,
        playIntent: Boolean,
        playAvailable: Boolean,
        analysis: SpaceAnalysisState,
        mediaName: String,
        mediaWidth: Int,
        mediaHeight: Int,
        renderAvailable: Boolean,
        renderShowing: Boolean,
        dt: Float,
        time: Float,
        appear: Float,
        opacity: Float,
        voice: SpaceVoiceUi = SpaceVoiceUi(),
    ) {
        val op = opacity.coerceIn(0f, 1f)
        if (op <= 0.002f) return
        val renderEnabled = renderAvailable || renderShowing
        ensureVoiceTexture(voice)
        backHover = Fx.approach(backHover, if (target == GazeTarget.BackButton) 1f else 0f, 12f, dt)
        playHover = Fx.approach(playHover, if (target == GazeTarget.PlayPause && playAvailable) 1f else 0f, 12f, dt)
        analysisStartHover = Fx.approach(
            analysisStartHover, if (target == GazeTarget.StartAnalysis && analysis.canStart) 1f else 0f, 12f, dt
        )
        autoCutHover = Fx.approach(autoCutHover, if (target == GazeTarget.AutoCutButton) 1f else 0f, 12f, dt)
        renderHover = Fx.approach(
            renderHover, if (target == GazeTarget.ViewRenderButton && renderEnabled) 1f else 0f, 12f, dt
        )
        editHover = Fx.approach(editHover, if (target == GazeTarget.OpenEditButton) 1f else 0f, 12f, dt)
        voiceHover = Fx.approach(voiceHover, if (target == GazeTarget.VoiceToggle) 1f else 0f, 12f, dt)

        fun stagePoint(u: Float, v: Float, lift: Float): Vec3 =
            panel.origin + panel.right * u + panel.up * v + panel.normal * lift

        ensureAnalysisCardTexture(analysis, mediaName, mediaWidth, mediaHeight)
        val cardCenter = stagePoint(FocusLayout.ANALYSIS_CARD_CENTER_U, FocusLayout.ANALYSIS_CARD_CENTER_V, 0.010f)
        val analysisButtonCenter = stagePoint(
            FocusLayout.ANALYSIS_BUTTON_CENTER_U, FocusLayout.ANALYSIS_BUTTON_CENTER_V, 0.012f
        )
        if (analysis.canStart) ensureAnalysisButtonTexture(analysis.startLabel)
        if (analysisStartHover > 0.01f && analysis.canStart) {
            drawAura(
                viewProj, analysisButtonCenter + panel.normal * 0.002f, panel.right, panel.up, panel.normal,
                FocusLayout.ANALYSIS_BUTTON_WIDTH * 0.5f * 1.55f,
                FocusLayout.ANALYSIS_BUTTON_HEIGHT * 0.5f * 1.75f,
                1f, 0.72f, 0.34f, 0.42f * analysisStartHover * op, 1.8f
            )
        }

        val bw = FocusLayout.STAGE_BUTTON_WIDTH
        val bh = FocusLayout.STAGE_BUTTON_HEIGHT
        val backBase = stagePoint(FocusLayout.BACK_BUTTON_CENTER_U, FocusLayout.STAGE_BUTTON_ROW_V, 0.012f)
        val playBase = stagePoint(FocusLayout.PLAY_BUTTON_CENTER_U, FocusLayout.STAGE_BUTTON_ROW_V, 0.012f)
        val autoBase = stagePoint(FocusLayout.AUTO_CUT_BUTTON_CENTER_U, FocusLayout.STAGE_BUTTON_ROW_V, 0.012f)
        val renderBase = stagePoint(FocusLayout.VIEW_RENDER_BUTTON_CENTER_U, FocusLayout.STAGE_BUTTON_ROW_V, 0.012f)
        val editBase = stagePoint(FocusLayout.OPEN_EDIT_BUTTON_CENTER_U, FocusLayout.STAGE_BUTTON_ROW_V, 0.012f)
        val buttons = listOf(
            Pair(backBase, backHover),
            Pair(playBase, if (playAvailable) playHover else 0f),
            Pair(autoBase, autoCutHover),
            Pair(renderBase, if (renderEnabled) renderHover else 0f),
            Pair(editBase, editHover),
        )
        val voiceBase = stagePoint(FocusLayout.VOICE_BUTTON_CENTER_U, FocusLayout.VOICE_BUTTON_CENTER_V, 0.012f)
        for ((center, hover) in buttons) {
            if (hover > 0.01f) {
                drawAura(
                    viewProj, center + panel.normal * 0.002f, panel.right, panel.up, panel.normal,
                    bw * 0.5f * 1.55f, bh * 0.5f * 1.75f,
                    1f, 0.72f, 0.34f, 0.42f * hover * op, 1.8f
                )
            }
        }
        if (voiceHover > 0.01f) {
            drawAura(
                viewProj, voiceBase + panel.normal * 0.002f, panel.right, panel.up, panel.normal,
                FocusLayout.VOICE_BUTTON_WIDTH * 0.5f * 1.55f, FocusLayout.VOICE_BUTTON_HEIGHT * 0.5f * 1.90f,
                0.55f, 0.85f, 0.78f, 0.42f * voiceHover * op, 1.8f
            )
        }
        beginOverlayBatch(viewProj, time)
        val appearClamped = appear.coerceIn(0f, 1f)
        val appearScale = 0.86f + 0.14f * appearClamped
        drawOverlayQuad(
            analysisCardTex, cardCenter, panel.right, panel.up, panel.normal,
            FocusLayout.ANALYSIS_CARD_HALF_W, FocusLayout.ANALYSIS_CARD_HALF_H,
            0f, op * appearClamped
        )
        if (analysis.canStart) {
            val s = (1f + 0.06f * analysisStartHover) * appearScale
            drawOverlayQuad(
                analysisButtonTex, analysisButtonCenter + panel.normal * (0.014f * analysisStartHover),
                panel.right, panel.up, panel.normal,
                FocusLayout.ANALYSIS_BUTTON_WIDTH * 0.5f * s,
                FocusLayout.ANALYSIS_BUTTON_HEIGHT * 0.5f * s,
                analysisStartHover, op
            )
        }
        val bScale = (1f + 0.06f * backHover) * appearScale
        drawOverlayQuad(
            backTex, backBase + panel.normal * (0.014f * backHover), panel.right, panel.up, panel.normal,
            bw * 0.5f * bScale, bh * 0.5f * bScale, backHover, op
        )
        val pScale = (1f + 0.06f * playHover) * appearScale
        val playTexNow = if (playIntent && playAvailable) pauseTex else playTex
        drawOverlayQuad(
            playTexNow, playBase + panel.normal * (0.014f * playHover), panel.right, panel.up, panel.normal,
            bw * 0.5f * pScale, bh * 0.5f * pScale,
            if (playAvailable) playHover else 0f, if (playAvailable) op else op * 0.45f
        )
        val aScale = (1f + 0.06f * autoCutHover) * appearScale
        drawOverlayQuad(
            autoCutTex, autoBase + panel.normal * (0.014f * autoCutHover), panel.right, panel.up, panel.normal,
            bw * 0.5f * aScale, bh * 0.5f * aScale, autoCutHover, op
        )
        val renderTexNow = when {
            !renderEnabled -> viewRenderDisabledTex
            renderShowing -> viewRenderActiveTex
            else -> viewRenderTex
        }
        val rScale = (1f + 0.06f * renderHover) * appearScale
        drawOverlayQuad(
            renderTexNow, renderBase + panel.normal * (0.014f * renderHover), panel.right, panel.up, panel.normal,
            bw * 0.5f * rScale, bh * 0.5f * rScale,
            if (renderEnabled) renderHover else 0f, if (renderEnabled) op else op * 0.60f
        )
        val eScale = (1f + 0.06f * editHover) * appearScale
        drawOverlayQuad(
            editTex, editBase + panel.normal * (0.014f * editHover), panel.right, panel.up, panel.normal,
            bw * 0.5f * eScale, bh * 0.5f * eScale, editHover, op
        )
        val vScale = (1f + 0.06f * voiceHover) * appearScale
        drawOverlayQuad(
            voiceTex, voiceBase + panel.normal * (0.014f * voiceHover), panel.right, panel.up, panel.normal,
            FocusLayout.VOICE_BUTTON_WIDTH * 0.5f * vScale,
            FocusLayout.VOICE_BUTTON_HEIGHT * 0.5f * vScale,
            voiceHover, op
        )
        endOverlayBatch()
    }

    /** 侧墙状态板：空闲/正在处理 N 个项目与任务行（项目名/阶段/进度），行悬停柔光。 */
    fun drawStatusBoard(
        viewProj: FloatArray,
        snapshot: SpaceSnapshot,
        target: GazeTarget?,
        dt: Float,
        time: Float,
    ) {
        val visible = snapshot.visibleTasks
        val targetProject = (target as? GazeTarget.StatusRow)?.projectId
        for (i in 0 until 6) {
            val pid = visible.getOrNull(i)?.projectId
            val on = pid != null && pid == targetProject
            statusRowHover[i] = Fx.approach(statusRowHover[i], if (on) 1f else 0f, 12f, dt)
        }
        val wall = RoomSpec.STATUS_WALL
        val center = RoomSpec.statusBoardCenter()
        for (i in visible.indices) {
            val hover = statusRowHover[i]
            if (hover > 0.01f) {
                val rect = RoomSpec.statusRowRect(i, visible.size) ?: continue
                val rowCenter = RoomSpec.statusRowCenter(rect)
                drawAura(
                    viewProj, rowCenter, RoomSpec.wallRights[wall], RoomSpec.wallUps[wall], RoomSpec.wallNormals[wall],
                    rect.width * 0.5f * 1.04f, rect.height * 0.5f * 1.30f,
                    1f, 0.72f, 0.34f, 0.38f * hover, 1.6f
                )
            }
        }
        val tex = ensureStatusBoardTexture(snapshot)
        beginOverlayBatch(viewProj, time)
        drawOverlayQuad(
            tex, center, RoomSpec.wallRights[wall], RoomSpec.wallUps[wall], RoomSpec.wallNormals[wall],
            RoomSpec.STATUS_HALF_W, RoomSpec.STATUS_HALF_H,
            0f, 1f
        )
        endOverlayBatch()
    }

    /** 干活确认卡：识别到的话 + AI 理解要做的事 + 确认/取消按钮（注视进度条沿用 overlay 进度）。 */
    fun drawConfirmCard(
        viewProj: FloatArray,
        panel: ConfirmPanel,
        target: GazeTarget?,
        progress: Float,
        request: SpaceConfirmRequest,
        dt: Float,
        time: Float,
    ) {
        ensureConfirmCardTexture(request)
        confirmYesHover = Fx.approach(confirmYesHover, if (target == GazeTarget.ConfirmAction) 1f else 0f, 12f, dt)
        confirmNoHover = Fx.approach(confirmNoHover, if (target == GazeTarget.CancelAction) 1f else 0f, 12f, dt)

        fun p(u: Float, v: Float, lift: Float): Vec3 =
            panel.origin + panel.right * u + panel.up * v + panel.normal * lift

        val yesCenter = p(FocusLayout.CONFIRM_CONFIRM_U, FocusLayout.CONFIRM_BUTTON_V, 0.010f)
        val noCenter = p(FocusLayout.CONFIRM_CANCEL_U, FocusLayout.CONFIRM_BUTTON_V, 0.010f)
        if (confirmYesHover > 0.01f) {
            drawAura(
                viewProj, yesCenter, panel.right, panel.up, panel.normal,
                FocusLayout.CONFIRM_BUTTON_HALF_W * 1.35f, FocusLayout.CONFIRM_BUTTON_HALF_H * 1.65f,
                1f, 0.78f, 0.40f, 0.46f * confirmYesHover, 1.8f
            )
        }
        if (confirmNoHover > 0.01f) {
            drawAura(
                viewProj, noCenter, panel.right, panel.up, panel.normal,
                FocusLayout.CONFIRM_BUTTON_HALF_W * 1.35f, FocusLayout.CONFIRM_BUTTON_HALF_H * 1.65f,
                1f, 0.55f, 0.42f, 0.40f * confirmNoHover, 1.8f
            )
        }
        beginOverlayBatch(viewProj, time)
        drawOverlayQuad(
            confirmCardTex, panel.origin, panel.right, panel.up, panel.normal,
            FocusLayout.CONFIRM_CARD_HALF_W, FocusLayout.CONFIRM_CARD_HALF_H,
            0f, 1f
        )
        val yesScale = 1f + 0.06f * confirmYesHover
        drawOverlayQuad(
            confirmYesTex, yesCenter, panel.right, panel.up, panel.normal,
            FocusLayout.CONFIRM_BUTTON_HALF_W * yesScale, FocusLayout.CONFIRM_BUTTON_HALF_H * yesScale,
            confirmYesHover, 1f,
            if (target == GazeTarget.ConfirmAction) progress else -1f
        )
        val noScale = 1f + 0.06f * confirmNoHover
        drawOverlayQuad(
            confirmNoTex, noCenter, panel.right, panel.up, panel.normal,
            FocusLayout.CONFIRM_BUTTON_HALF_W * noScale, FocusLayout.CONFIRM_BUTTON_HALF_H * noScale,
            confirmNoHover, 1f,
            if (target == GazeTarget.CancelAction) progress else -1f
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
            backTex, doorSignTex, calibHintTex, toastAutoTex, toastManualTex, emptyTex,
            autoCutTex, viewRenderTex, viewRenderDisabledTex, viewRenderActiveTex, editTex,
            analysisButtonTex, analysisCardTex, statusBoardTex,
            voiceTex, confirmCardTex, confirmYesTex, confirmNoTex
        )
        for (t in textures) if (t != 0) GlUtil.deleteTexture(t)
        recenterTex = 0; pagePrevTex = 0; pageNextTex = 0; pageLabelTex = 0
        pageLabelPage = -1; pageLabelCount = -1; pageLabelTotal = -1
        playTex = 0; pauseTex = 0; backTex = 0; doorSignTex = 0
        calibHintTex = 0; toastAutoTex = 0; toastManualTex = 0; emptyTex = 0
        autoCutTex = 0; viewRenderTex = 0; viewRenderDisabledTex = 0; viewRenderActiveTex = 0; editTex = 0
        analysisButtonTex = 0; analysisButtonLabel = ""
        analysisCardTex = 0; analysisCardKey = ""
        statusBoardTex = 0; statusBoardKey = ""
        voiceTex = 0; voiceTexKey = ""
        confirmCardTex = 0; confirmCardKey = ""
        confirmYesTex = 0; confirmNoTex = 0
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
        private const val ICON_ANALYSIS = 8
        private const val ICON_SCISSOR = 9
        private const val ICON_FILM = 10
        private const val ICON_EDIT = 11
        /** 中央准星指示器视觉半角（tan）；仅影响绘制大小，命中仍按屏幕中心射线。 */
        private const val CURSOR_TAN_HALF = 0.075f
    }
}
