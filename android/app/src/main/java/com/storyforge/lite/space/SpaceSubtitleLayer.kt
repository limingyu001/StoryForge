package com.storyforge.lite.space

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.opengl.GLES30

/**
 * 视野下方字幕条：AI 说的话与识别到的用户话都显示。
 * 由 Canvas 生成不透明暗底纹理，经 overlayProgram 头锁定绘制在视野下方，
 * 手持与头显双眼都可见；文本/版本变化才重绘。
 */
class SpaceSubtitleLayer(private val res: GlResources) {
    private var texture = 0
    private var textureKey = ""
    private val model = FloatArray(16)

    fun draw(
        viewProj: FloatArray,
        forward: Vec3,
        right: Vec3,
        up: Vec3,
        fitAspect: Float,
        tanHalfY: Float,
        ui: SpaceVoiceUi,
        time: Float,
    ) {
        val lines = ui.subtitleLines.takeLast(2)
        if (lines.isEmpty()) return
        ensureTexture(lines)
        if (texture == 0) return
        val f = forward.normalized()
        val r = right.normalized()
        val u = up.normalized()
        // 按当前视场自适应宽度并贴近视野下缘，手持竖屏/横屏与头显都保持底部字幕与可读字号。
        val tan = tanHalfY.coerceIn(0.20f, 2.4f)
        val tanX = (fitAspect.coerceAtLeast(0.25f) * tan).coerceAtLeast(0.25f)
        val width = minOf(1.8f, 1.5f * tanX * 1.68f)
        val height = width * TEXTURE_H / TEXTURE_W
        val center = f * 1.5f - u * (1.5f * tan * SUBTITLE_BOTTOM_FRACTION)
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
        GLES30.glUniform1f(res.overlayOpacityLoc, 1f)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, texture)
        res.quad.draw()
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
    }

    fun release() {
        if (texture != 0) GlUtil.deleteTexture(texture)
        texture = 0
        textureKey = ""
    }

    private fun ensureTexture(lines: List<SpaceSubtitleLine>) {
        val key = lines.joinToString("|") { it.id.toString() + ":" + it.speaker + ":" + it.text }
        if (texture != 0 && key == textureKey) return
        val w = TEXTURE_W
        val h = TEXTURE_H
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.TRANSPARENT)
        val panel = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = LinearGradient(
                0f, 0f, w.toFloat(), h.toFloat(),
                intArrayOf(Color.argb(226, 30, 21, 16), Color.argb(236, 18, 13, 10)),
                null, Shader.TileMode.CLAMP
            )
        }
        val rect = RectF(6f, 6f, w - 6f, h - 6f)
        canvas.drawRoundRect(rect, 34f, 34f, panel)
        val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 4f
            color = Color.argb(150, 236, 178, 78)
        }
        canvas.drawRoundRect(RectF(10f, 10f, w - 10f, h - 10f), 30f, 30f, border)

        val top = 26f
        val eachH = if (lines.size == 1) (h - 52f) else ((h - 52f) / lines.size)
        val speakerPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 34f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 40f
            color = Color.rgb(246, 238, 224)
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.NORMAL)
        }
        for ((index, line) in lines.withIndex()) {
            val blockTop = top + index * eachH
            val accent = when (line.speaker) {
                "AI" -> Color.rgb(255, 208, 126)
                "你" -> Color.rgb(122, 214, 204)
                else -> Color.rgb(244, 152, 128)
            }
            speakerPaint.color = accent
            val textX = 44f + speakerPaint.measureText(line.speaker) + 22f
            val maxWidth = w - textX - 44f
            val maxLines = if (lines.size == 1) 3 else 2
            val singleLine = lines.size == 1 && textPaint.measureText(line.text) <= maxWidth
            val baseline = if (singleLine) {
                blockTop + eachH * 0.5f + 14f
            } else {
                blockTop + 42f
            }
            canvas.drawText(line.speaker, 44f, baseline, speakerPaint)
            drawWrapped(canvas, line.text, textX, baseline, maxWidth, maxLines, 48f, textPaint)
        }
        val tex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
        bmp.recycle()
        if (texture != 0) GlUtil.deleteTexture(texture)
        texture = tex
        textureKey = key
    }

    private fun drawWrapped(
        canvas: Canvas,
        text: String,
        x: Float,
        baseline: Float,
        maxWidth: Float,
        maxLines: Int,
        lineHeight: Float,
        paint: Paint,
    ) {
        val clean = text.trim().replace(Regex("\\s+"), " ")
        if (clean.isEmpty()) return
        var start = 0
        var line = 0
        var y = baseline
        while (start < clean.length && line < maxLines) {
            var end = start + 1
            var lastFit = start
            while (end <= clean.length) {
                val candidate = clean.substring(start, end)
                if (paint.measureText(candidate) > maxWidth) break
                lastFit = end
                end += 1
            }
            if (lastFit <= start) lastFit = (start + 1).coerceAtMost(clean.length)
            var piece = clean.substring(start, lastFit).trim()
            start = lastFit
            while (start < clean.length && clean[start] == ' ') start += 1
            val isLastAllowed = line == maxLines - 1
            if (isLastAllowed && start < clean.length) {
                piece = ellipsize(piece + "…", maxWidth, paint)
                start = clean.length
            }
            canvas.drawText(piece, x, y, paint)
            y += lineHeight
            line += 1
        }
    }

    private fun ellipsize(text: String, maxWidth: Float, paint: Paint): String {
        if (paint.measureText(text) <= maxWidth) return text
        var end = text.length
        while (end > 1 && paint.measureText(text.substring(0, end)) > maxWidth) end -= 1
        return text.substring(0, end)
    }

    companion object {
        const val TEXTURE_W = 1280
        const val TEXTURE_H = 300
        private const val SUBTITLE_BOTTOM_FRACTION = 0.74f
    }
}
