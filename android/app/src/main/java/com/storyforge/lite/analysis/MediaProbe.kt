package com.storyforge.lite.analysis

import android.graphics.BitmapFactory
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMetadataRetriever
import android.util.Log
import java.io.File

data class ProbeInfo(
    val durationMs: Int?,
    val hasAudio: Boolean,
    val hasVideo: Boolean,
    val width: Int,
    val height: Int,
    val rotationDegrees: Int,
) {
    val displayWidth: Int get() = if (rotationDegrees == 90 || rotationDegrees == 270) height else width
    val displayHeight: Int get() = if (rotationDegrees == 90 || rotationDegrees == 270) width else height
}

object MediaProbe {
    private const val TAG = "StoryForgeAnalysis"

    fun probeVideo(file: File): ProbeInfo {
        var hasAudio = false
        var hasVideo = false
        var width = 0
        var height = 0
        var rotation = 0
        var durationUs = 0L
        val extractor = MediaExtractor()
        try {
            extractor.setDataSource(file.absolutePath)
            for (index in 0 until extractor.trackCount) {
                val format = extractor.getTrackFormat(index)
                val mime = format.getString(MediaFormat.KEY_MIME).orEmpty()
                if (mime.startsWith("video/") && !hasVideo) {
                    hasVideo = true
                    if (format.containsKey(MediaFormat.KEY_WIDTH)) width = format.getInteger(MediaFormat.KEY_WIDTH)
                    if (format.containsKey(MediaFormat.KEY_HEIGHT)) height = format.getInteger(MediaFormat.KEY_HEIGHT)
                    if (format.containsKey("rotation-degrees")) rotation = format.getInteger("rotation-degrees")
                    durationUs = maxOf(durationUs, formatLong(format, MediaFormat.KEY_DURATION))
                } else if (mime.startsWith("audio/") && !hasAudio) {
                    hasAudio = true
                    durationUs = maxOf(durationUs, formatLong(format, MediaFormat.KEY_DURATION))
                }
            }
        } catch (error: Exception) {
            Log.w(TAG, "MediaExtractor probe failed: " + (error.message ?: error.javaClass.simpleName))
        } finally {
            runCatching { extractor.release() }
        }
        if (durationUs <= 0L || width <= 0 || !hasVideo || !hasAudio || rotation == 0) {
            val retriever = MediaMetadataRetriever()
            try {
                retriever.setDataSource(file.absolutePath)
                val duration = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull()
                if (durationUs <= 0L && duration != null) durationUs = duration * 1000L
                if (!hasAudio) hasAudio = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_AUDIO) == "yes"
                if (!hasVideo) hasVideo = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_VIDEO) == "yes"
                if (rotation == 0) rotation = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)?.toIntOrNull() ?: 0
                if (width <= 0) width = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH)?.toIntOrNull() ?: 0
                if (height <= 0) height = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT)?.toIntOrNull() ?: 0
            } catch (error: Exception) {
                Log.w(TAG, "MediaMetadataRetriever probe failed: " + (error.message ?: error.javaClass.simpleName))
            } finally {
                runCatching { retriever.release() }
            }
        }
        val normalizedRotation = ((rotation % 360) + 360) % 360
        return ProbeInfo(
            durationMs = if (durationUs > 0L) (durationUs / 1000L).toInt() else null,
            hasAudio = hasAudio,
            hasVideo = hasVideo,
            width = width.coerceAtLeast(0),
            height = height.coerceAtLeast(0),
            rotationDegrees = normalizedRotation,
        )
    }

    fun probeImage(file: File): ProbeInfo {
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.absolutePath, options)
        if (options.outWidth <= 0 || options.outHeight <= 0) {
            throw IllegalStateException("图片无法解码或格式不支持（仅支持 PNG/JPG/WebP 等位图）")
        }
        return ProbeInfo(null, false, false, options.outWidth, options.outHeight, 0)
    }

    private fun formatLong(format: MediaFormat, key: String): Long =
        if (format.containsKey(key)) runCatching { format.getLong(key) }.getOrDefault(0L) else 0L
}
