package com.storyforge.lite.render

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.media.MediaMetadataRetriever
import java.io.ByteArrayOutputStream
import java.io.File
import kotlin.math.max
import kotlin.math.min

class CoverImageException(message: String) : Exception(message)

/**
 * P14 cover pipeline: validates/normalises uploaded or project-asset images into JPEG (mirrors PC
 * rendering/covers.py), extracts a frame from the finished MP4 via MediaMetadataRetriever, and
 * centre-crops covers to the output aspect ratio before saving quality-92 JPEG.
 */
object CoverGenerator {
    const val MAX_SOURCE_EDGE = 4096
    const val MAX_UPLOAD_BYTES = 32L * 1024L * 1024L
    const val JPEG_QUALITY = 92

    data class CropPlan(val scale: Double, val srcLeft: Double, val srcTop: Double, val srcWidth: Double, val srcHeight: Double)

    /** PC ImageOps.fit geometry: scale to cover target, crop equally on both sides. */
    fun cropPlan(srcWidth: Int, srcHeight: Int, targetWidth: Int, targetHeight: Int): CropPlan {
        val sw = max(1, srcWidth).toDouble()
        val sh = max(1, srcHeight).toDouble()
        val tw = max(1, targetWidth).toDouble()
        val th = max(1, targetHeight).toDouble()
        val scale = max(tw / sw, th / sh)
        val cropW = min(sw, tw / scale)
        val cropH = min(sh, th / scale)
        return CropPlan(scale, (sw - cropW) / 2.0, (sh - cropH) / 2.0, cropW, cropH)
    }

    fun normalizeSource(bytes: ByteArray): ByteArray {
        if (bytes.isEmpty()) throw CoverImageException("封面图片为空")
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) {
            throw CoverImageException("无法识别封面图片，请使用 JPG、PNG 或 WebP")
        }
        if (bounds.outWidth < 16 || bounds.outHeight < 16) {
            throw CoverImageException("封面图片尺寸太小")
        }
        var sample = 1
        while (max(bounds.outWidth, bounds.outHeight) / sample > MAX_SOURCE_EDGE) sample *= 2
        val options = BitmapFactory.Options().apply {
            inSampleSize = sample
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }
        val decoded = try {
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options)
        } catch (_: Exception) {
            null
        } ?: throw CoverImageException("无法识别封面图片，请使用 JPG、PNG 或 WebP")
        val longest = max(decoded.width, decoded.height)
        val ready = if (longest > MAX_SOURCE_EDGE) {
            val ratio = MAX_SOURCE_EDGE.toDouble() / longest.toDouble()
            val scaled = Bitmap.createScaledBitmap(
                decoded,
                max(1, (decoded.width * ratio).toInt()),
                max(1, (decoded.height * ratio).toInt()),
                true,
            )
            if (scaled !== decoded) decoded.recycle()
            scaled
        } else {
            decoded
        }
        val flattened = flattenOnBlack(ready)
        if (flattened !== ready) ready.recycle()
        return try {
            compressJpeg(flattened)
        } finally {
            flattened.recycle()
        }
    }

    fun normalizeFile(file: File): ByteArray {
        if (!file.isFile) throw CoverImageException("封面图片不存在")
        if (file.length() > MAX_UPLOAD_BYTES) throw CoverImageException("封面图片不能超过 32 MB")
        return normalizeSource(file.readBytes())
    }

    fun fitCover(source: ByteArray, targetWidth: Int, targetHeight: Int): ByteArray {
        val decoded = try {
            BitmapFactory.decodeByteArray(source, 0, source.size, BitmapFactory.Options().apply {
                inPreferredConfig = Bitmap.Config.ARGB_8888
            })
        } catch (_: Exception) {
            null
        } ?: throw CoverImageException("无法识别封面图片，请使用 JPG、PNG 或 WebP")
        return try {
            renderFitted(decoded, targetWidth, targetHeight)
        } finally {
            decoded.recycle()
        }
    }

    fun generateFrameCover(
        videoFile: File,
        timeMs: Long,
        targetWidth: Int,
        targetHeight: Int,
    ): ByteArray {
        if (!videoFile.isFile) throw CoverImageException("成片文件不存在，无法生成封面")
        val retriever = MediaMetadataRetriever()
        try {
            retriever.setDataSource(videoFile.absolutePath)
            val offsetUs = max(0L, timeMs) * 1000L
            val frame = runCatching {
                retriever.getFrameAtTime(offsetUs, MediaMetadataRetriever.OPTION_CLOSEST)
            }.getOrNull()
                ?: runCatching {
                    retriever.getFrameAtTime(offsetUs, MediaMetadataRetriever.OPTION_CLOSEST_SYNC)
                }.getOrNull()
                ?: runCatching { retriever.frameAtTime }.getOrNull()
                ?: throw CoverImageException("无法从成片抽取封面帧")
            return try {
                renderFitted(frame, targetWidth, targetHeight)
            } finally {
                frame.recycle()
            }
        } catch (error: CoverImageException) {
            throw error
        } catch (error: Exception) {
            throw CoverImageException("无法从成片抽取封面帧：" + (error.message ?: "解码失败"))
        } finally {
            runCatching { retriever.release() }
        }
    }

    fun writeCover(file: File, bytes: ByteArray) {
        file.parentFile?.mkdirs()
        val temp = File(file.parentFile, "." + file.name + ".tmp")
        temp.writeBytes(bytes)
        if (file.exists()) file.delete()
        if (!temp.renameTo(file)) {
            temp.copyTo(file, overwrite = true)
            temp.delete()
        }
    }

    private fun renderFitted(source: Bitmap, targetWidth: Int, targetHeight: Int): ByteArray {
        val tw = max(16, targetWidth)
        val th = max(16, targetHeight)
        val plan = cropPlan(source.width, source.height, tw, th)
        val output = Bitmap.createBitmap(tw, th, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(output)
        canvas.drawColor(Color.BLACK)
        val src = Rect(
            plan.srcLeft.toInt(),
            plan.srcTop.toInt(),
            min(source.width, (plan.srcLeft + plan.srcWidth).toInt().coerceAtLeast(plan.srcLeft.toInt() + 1)),
            min(source.height, (plan.srcTop + plan.srcHeight).toInt().coerceAtLeast(plan.srcTop.toInt() + 1)),
        )
        if (src.width() <= 0 || src.height() <= 0) throw CoverImageException("封面图片尺寸太小")
        val dst = RectF(0f, 0f, tw.toFloat(), th.toFloat())
        val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        canvas.drawBitmap(source, src, dst, paint)
        return try {
            compressJpeg(output)
        } finally {
            output.recycle()
        }
    }

    private fun flattenOnBlack(source: Bitmap): Bitmap {
        val output = Bitmap.createBitmap(source.width, source.height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(output)
        canvas.drawColor(Color.BLACK)
        canvas.drawBitmap(source, 0f, 0f, Paint(Paint.FILTER_BITMAP_FLAG))
        return output
    }

    private fun compressJpeg(bitmap: Bitmap): ByteArray {
        val stream = ByteArrayOutputStream()
        if (!bitmap.compress(Bitmap.CompressFormat.JPEG, JPEG_QUALITY, stream)) {
            throw CoverImageException("封面图片编码失败")
        }
        return stream.toByteArray()
    }
}
