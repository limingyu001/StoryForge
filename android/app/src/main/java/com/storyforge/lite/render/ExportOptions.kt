package com.storyforge.lite.render

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.round

class RenderOptionsException(message: String) : Exception(message)

data class CoverSpec(val mode: String, val timeMs: Int? = null, val coverId: String? = null)

data class RenderOptions(
    val quality: String = "standard",
    val width: Int? = null,
    val height: Int? = null,
    val fps: Int? = null,
    val videoBitrateKbps: Int? = null,
    val startMs: Int? = null,
    val endMs: Int? = null,
    val cover: CoverSpec? = null,
)

data class ResolvedRenderOptions(
    val width: Int,
    val height: Int,
    val fps: Int,
    val videoBitrateKbps: Int,
    val quality: String,
    val startMs: Int,
    val endMs: Int,
    val timelineDurationMs: Int,
    val cover: CoverSpec?,
)

/**
 * Android-side export option parsing/validation mirroring PC rendering/service.py and
 * schemas/editing.py RenderCreateRequest. Pure Kotlin so it can be unit tested off-device.
 */
object ExportOptions {
    const val AUDIO_BITRATE_KBPS = 192
    val COVER_ID_PATTERN = Regex("^cvr_[a-f0-9]{12}$")

    private const val ASPECT_RATIO_TOLERANCE = 0.005
    private const val MIN_DIMENSION = 16
    private const val MAX_DIMENSION = 8192
    private const val MIN_FPS = 1
    private const val MAX_FPS = 120
    private const val MIN_VIDEO_BITRATE_KBPS = 100
    private const val MAX_VIDEO_BITRATE_KBPS = 100_000

    private val QUALITIES = setOf("standard", "high")

    /** PC default_video_bitrate_kbps(): ~0.10 bits per pixel per frame, rounded to 500 kbps. */
    fun defaultVideoBitrateKbps(width: Int, height: Int, fps: Int): Int {
        val pixelsPerSecond = max(1, width).toLong() * max(1, height).toLong() * max(1, fps).toLong()
        val bitrate = (round(pixelsPerSecond * 0.10 / 1000.0 / 500.0).toLong()) * 500L
        return bitrate.coerceIn(2000L, 40_000L).toInt()
    }

    /** PC estimate_size_bytes(): (video + audio) bitrate * duration / 8, plus 3% container overhead. */
    fun estimateSizeBytes(
        durationMs: Int,
        videoBitrateKbps: Int,
        audioBitrateKbps: Int = AUDIO_BITRATE_KBPS,
    ): Long {
        val seconds = max(0, durationMs) / 1000.0
        val bits = (videoBitrateKbps + audioBitrateKbps).toDouble() * 1000.0 * seconds
        return (bits / 8.0 * 1.03).toLong()
    }

    private fun JsonObject.provided(key: String): JsonElement? {
        val element = this[key]
        return if (element == null || element is JsonNull) null else element
    }

    private fun JsonObject.optionalInt(key: String, errorMessage: String): Int? {
        val element = provided(key) ?: return null
        val primitive = element as? JsonPrimitive
        if (primitive == null || primitive.isString) throw RenderOptionsException(errorMessage)
        return primitive.content.toIntOrNull() ?: throw RenderOptionsException(errorMessage)
    }

    fun parse(body: JsonObject): RenderOptions {
        val qualityElement = body.provided("quality")
        val quality = if (qualityElement == null) {
            "standard"
        } else {
            val primitive = qualityElement as? JsonPrimitive
            val value = primitive?.takeIf { it.isString }?.content
            if (value == null || value !in QUALITIES) throw RenderOptionsException("不支持的导出画质")
            value
        }

        val hasWidth = body.provided("width") != null
        val hasHeight = body.provided("height") != null
        if (hasWidth != hasHeight) throw RenderOptionsException("导出分辨率需要同时提供宽和高")
        var width: Int? = null
        var height: Int? = null
        if (hasWidth && hasHeight) {
            width = body.optionalInt("width", "导出分辨率需要在 16-8192 像素之间")
            height = body.optionalInt("height", "导出分辨率需要在 16-8192 像素之间")
            if (width!! !in MIN_DIMENSION..MAX_DIMENSION || height!! !in MIN_DIMENSION..MAX_DIMENSION) {
                throw RenderOptionsException("导出分辨率需要在 16-8192 像素之间")
            }
            if (width % 2 != 0 || height % 2 != 0) throw RenderOptionsException("导出宽高必须是偶数")
        }

        val fps = body.optionalInt("fps", "导出帧率需要在 1-120 fps 之间")
        if (fps != null && fps !in MIN_FPS..MAX_FPS) throw RenderOptionsException("导出帧率需要在 1-120 fps 之间")

        val videoBitrate = body.optionalInt("video_bitrate_kbps", "导出码率需要在 100-100000 kbps 之间")
        if (videoBitrate != null && videoBitrate !in MIN_VIDEO_BITRATE_KBPS..MAX_VIDEO_BITRATE_KBPS) {
            throw RenderOptionsException("导出码率需要在 100-100000 kbps 之间")
        }

        val startMs = body.optionalInt("start_ms", "导出开始时间不能小于 0")
        if (startMs != null && startMs < 0) throw RenderOptionsException("导出开始时间不能小于 0")
        val endMs = body.optionalInt("end_ms", "导出结束时间必须大于 0")
        if (endMs != null && endMs <= 0) throw RenderOptionsException("导出结束时间必须大于 0")
        if (startMs != null && endMs != null && endMs <= startMs) {
            throw RenderOptionsException("导出区间的结束时间必须大于开始时间")
        }

        val cover = parseCover(body.provided("cover"))

        return RenderOptions(
            quality = quality,
            width = width,
            height = height,
            fps = fps,
            videoBitrateKbps = videoBitrate,
            startMs = startMs,
            endMs = endMs,
            cover = cover,
        )
    }

    private fun parseCover(element: JsonElement?): CoverSpec? {
        if (element == null) return null
        val obj = element as? JsonObject ?: throw RenderOptionsException("不支持的封面类型")
        val mode = (obj["mode"] as? JsonPrimitive)?.takeIf { it.isString }?.content
        return when (mode) {
            "frame" -> {
                val timeElement = obj["time_ms"]
                val primitive = timeElement as? JsonPrimitive
                val timeMs = if (primitive != null && !primitive.isString) {
                    primitive.content.toIntOrNull()
                } else {
                    null
                }
                if (timeMs == null || timeMs < 0) throw RenderOptionsException("封面截帧时间不能小于 0")
                CoverSpec(mode = "frame", timeMs = timeMs)
            }
            "image" -> {
                val coverId = (obj["cover_id"] as? JsonPrimitive)?.takeIf { it.isString }?.content
                if (coverId == null || !COVER_ID_PATTERN.matches(coverId)) {
                    throw RenderOptionsException("封面图片编号无效")
                }
                CoverSpec(mode = "image", coverId = coverId)
            }
            else -> throw RenderOptionsException("不支持的封面类型")
        }
    }

    fun resolve(
        options: RenderOptions,
        targetWidth: Int,
        targetHeight: Int,
        defaultFps: Int,
        timelineDurationMs: Int,
    ): ResolvedRenderOptions {
        if (timelineDurationMs <= 0) throw RenderOptionsException("时间线为空，无法导出")
        if (options.quality !in QUALITIES) throw RenderOptionsException("不支持的导出画质")

        val outWidth = options.width ?: targetWidth
        val outHeight = options.height ?: targetHeight
        if (outWidth !in MIN_DIMENSION..MAX_DIMENSION || outHeight !in MIN_DIMENSION..MAX_DIMENSION) {
            throw RenderOptionsException("导出分辨率需要在 16-8192 像素之间")
        }
        if (outWidth % 2 != 0 || outHeight % 2 != 0) throw RenderOptionsException("导出宽高必须是偶数")

        val targetRatio = targetWidth.toDouble() / targetHeight.toDouble()
        val outRatio = outWidth.toDouble() / outHeight.toDouble()
        if (!targetRatio.isFinite() || targetRatio <= 0.0 ||
            abs(outRatio - targetRatio) / targetRatio > ASPECT_RATIO_TOLERANCE
        ) {
            throw RenderOptionsException("导出宽高比需要与工程比例一致")
        }

        val outFps = options.fps ?: defaultFps
        if (outFps !in MIN_FPS..MAX_FPS) throw RenderOptionsException("导出帧率需要在 1-120 fps 之间")

        val explicitBitrate = options.videoBitrateKbps
        val outBitrate = if (explicitBitrate != null) {
            if (explicitBitrate !in MIN_VIDEO_BITRATE_KBPS..MAX_VIDEO_BITRATE_KBPS) {
                throw RenderOptionsException("导出码率需要在 100-100000 kbps 之间")
            }
            explicitBitrate
        } else {
            val base = defaultVideoBitrateKbps(outWidth, outHeight, outFps)
            if (options.quality == "high") (base * 1.25).toInt() else base
        }

        val rangeStart = (options.startMs ?: 0).coerceIn(0, timelineDurationMs)
        val rangeEnd = options.endMs?.coerceIn(0, timelineDurationMs) ?: timelineDurationMs
        if (rangeEnd <= rangeStart) throw RenderOptionsException("导出区间为空或超出时间线")

        return ResolvedRenderOptions(
            width = outWidth,
            height = outHeight,
            fps = outFps,
            videoBitrateKbps = outBitrate,
            quality = options.quality,
            startMs = rangeStart,
            endMs = rangeEnd,
            timelineDurationMs = timelineDurationMs,
            cover = options.cover,
        )
    }
}
