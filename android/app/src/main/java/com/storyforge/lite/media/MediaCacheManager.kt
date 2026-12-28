package com.storyforge.lite.media

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.AudioFormat
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMetadataRetriever
import android.os.SystemClock
import android.util.Log
import com.storyforge.lite.data.StoryForgePaths
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.floatOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import java.io.File
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Semaphore
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.roundToInt

data class WaveformResult(
    val durationMs: Long,
    val sampleRate: Int,
    /** Max absolute amplitude per requested bucket, clamped to 0f..1f; size == requested points. */
    val peaks: List<Float>,
    /** True when the result came from the on-disk waveform cache (no media decode). */
    val cached: Boolean,
)

/**
 * Local disk cache for workbench thumbnails and audio waveform peaks.
 *
 * Layout under [StoryForgePaths.dataDir]:
 *   cache/thumbs/<key>/<height>_<bucketMs>.jpg  video frame, bucketMs aligned down to 500 ms
 *   cache/thumbs/<key>/image_<height>.jpg       image thumbnail
 *   cache/waveforms/<key>.json                  versioned fixed-resolution waveform peaks
 *
 * <key> must match [a-zA-Z0-9_-]{1,128}; other keys are folded to sha256_<hex>.
 * <height> is clamped into [MIN_THUMB_HEIGHT, MAX_THUMB_HEIGHT]. Cache hits touch the file's
 * last-modified time so [trimDiskCache] evicts least-recently-used entries first.
 * Writes use a temp file + rename; duplicate requests for the same cache entry are serialized,
 * and all decoding shares a process-wide semaphore of [MAX_CONCURRENT_DECODERS].
 */
class MediaCacheManager(
    @Suppress("unused") private val context: Context,
    private val paths: StoryForgePaths,
) {
    private val cacheRoot = File(paths.dataDir, "cache")
    private val thumbsRoot = File(cacheRoot, "thumbs")
    private val waveformsRoot = File(cacheRoot, "waveforms")
    private val keyLocks = ConcurrentHashMap<String, Any>()
    private val trimLock = Any()

    @Volatile
    private var lastTrimAt: Long = 0L

    /**
     * Returns a cached/generated JPEG thumbnail for [sourceFile], or null on failure.
     * mediaType is "video", "image" (or "audio", which currently returns null).
     * [timeMs] only affects video and is snapshotted to a 500 ms bucket; [heightPx] is clamped to
     * 160..240. A disk-cache hit returns the File without decoding.
     */
    fun thumbnail(sourceFile: File, cacheKey: String, mediaType: String, timeMs: Long, heightPx: Int): File? {
        val type = mediaType.trim().lowercase(Locale.US)
        if (type != "video" && type != "image") return null
        return try {
            val height = heightPx.coerceIn(MIN_THUMB_HEIGHT, MAX_THUMB_HEIGHT)
            val safeKey = sanitizeKey(cacheKey)
            val bucketMs = if (type == "video") (timeMs.coerceAtLeast(0L) / TIME_BUCKET_MS) * TIME_BUCKET_MS else 0L
            val fileName = if (type == "video") height.toString() + "_" + bucketMs + ".jpg" else "image_" + height + ".jpg"
            val target = File(File(thumbsRoot, safeKey), fileName)
            synchronized(lockFor("thumb:" + safeKey + ":" + fileName)) {
                if (isUsableCacheFile(target)) {
                    touch(target)
                    return target
                }
                if (!sourceFile.isFile || sourceFile.length() <= 0L) return null
                val generated = withDecodePermit {
                    if (type == "video") {
                        generateVideoThumbnail(sourceFile, bucketMs, height, target)
                    } else {
                        generateImageThumbnail(sourceFile, height, target)
                    }
                }
                if (generated != null) maybeTrim()
                generated
            }
        } catch (error: Exception) {
            Log.w(TAG, "thumbnail failed: " + (error.message ?: error.javaClass.simpleName))
            null
        } catch (error: OutOfMemoryError) {
            Log.w(TAG, "thumbnail out of memory: " + sourceFile.name)
            null
        }
    }

    /**
     * Returns waveform peaks for [sourceFile], decoding the first audio track on a cache miss.
     * The fixed-resolution peaks are cached to disk; [points] (clamped to 1..4000) are re-aggregated
     * from the cached fixed buckets without decoding again. Returns null when the file is missing,
     * has no audio track, or decoding fails.
     */
    fun waveform(sourceFile: File, cacheKey: String, points: Int): WaveformResult? {
        return try {
            val wanted = WaveformMath.normalizePoints(points)
            val safeKey = sanitizeKey(cacheKey)
            val target = File(waveformsRoot, safeKey + ".json")
            synchronized(lockFor("wave:" + safeKey)) {
                val cached = readWaveformCache(target)
                if (cached != null) {
                    touch(target)
                    val peaks = WaveformMath.aggregate(cached.peaks, wanted)
                    if (peaks.isEmpty()) return null
                    return WaveformResult(cached.durationMs, cached.sampleRate, peaks, cached = true)
                }
                if (!sourceFile.isFile || sourceFile.length() <= 0L) return null
                val decoded = withDecodePermit { decodeWaveform(sourceFile) } ?: return null
                val written = runCatching { writeWaveformCache(target, decoded) }.isSuccess && isUsableCacheFile(target)
                if (written) maybeTrim()
                val peaks = WaveformMath.aggregate(decoded.peaks, wanted)
                if (peaks.isEmpty()) return null
                WaveformResult(decoded.durationMs, decoded.sampleRate, peaks, cached = false)
            }
        } catch (error: Exception) {
            Log.w(TAG, "waveform failed: " + (error.message ?: error.javaClass.simpleName))
            null
        }
    }

    /**
     * Evicts cache files from oldest to newest last-modified time until the total is within
     * [maxBytes]. Temp files and files touched within the protected window (recently returned cache
     * hits / fresh writes) are kept. Delete failures are ignored.
     */
    fun trimDiskCache(maxBytes: Long = 256L * 1024 * 1024) {
        synchronized(trimLock) {
            trimLocked(maxBytes)
        }
    }

    private fun maybeTrim() {
        val now = System.currentTimeMillis()
        if (now - lastTrimAt < TRIM_INTERVAL_MS) return
        synchronized(trimLock) {
            if (System.currentTimeMillis() - lastTrimAt < TRIM_INTERVAL_MS) return
            trimLocked(DEFAULT_MAX_CACHE_BYTES)
        }
    }

    private fun trimLocked(maxBytes: Long) {
        lastTrimAt = System.currentTimeMillis()
        runCatching {
            val quota = maxBytes.coerceAtLeast(0L)
            val now = System.currentTimeMillis()
            val files = ArrayList<File>()
            collectCacheFiles(thumbsRoot, files)
            collectCacheFiles(waveformsRoot, files)
            var total = 0L
            val candidates = ArrayList<File>()
            for (file in files) {
                val length = file.length()
                total += length
                if (now - file.lastModified() >= PROTECTED_AGE_MS) candidates.add(file)
            }
            if (total > quota) {
                candidates.sortBy { it.lastModified() }
                for (file in candidates) {
                    if (total <= quota) break
                    val length = file.length()
                    if (runCatching { file.delete() }.getOrDefault(false)) {
                        total -= length
                        pruneEmptyDirs(file.parentFile)
                    }
                }
            }
        }
    }

    private fun collectCacheFiles(dir: File, out: MutableList<File>) {
        val children = runCatching { dir.listFiles() }.getOrNull() ?: return
        for (child in children) {
            if (child.isDirectory) {
                collectCacheFiles(child, out)
            } else if (child.isFile) {
                val name = child.name
                if (name.startsWith(".") || name.endsWith(".tmp")) continue
                out.add(child)
            }
        }
    }

    private fun pruneEmptyDirs(start: File?) {
        var dir = start
        var guard = 0
        while (dir != null && guard < 8) {
            guard += 1
            val path = runCatching { dir.canonicalPath }.getOrNull() ?: return
            val thumbsPath = runCatching { thumbsRoot.canonicalPath }.getOrNull()
            val waveformsPath = runCatching { waveformsRoot.canonicalPath }.getOrNull()
            val underRoot = (thumbsPath != null && path.startsWith(thumbsPath + File.separator)) ||
                (waveformsPath != null && path.startsWith(waveformsPath + File.separator))
            if (!underRoot) return
            val children = runCatching { dir.listFiles() }.getOrNull() ?: return
            if (children.isNotEmpty()) return
            if (!runCatching { dir.delete() }.getOrDefault(false)) return
            dir = dir.parentFile
        }
    }

    // ---------------------------------------------------------------- thumbnails

    private fun generateVideoThumbnail(source: File, bucketMs: Long, height: Int, target: File): File? {
        val retriever = MediaMetadataRetriever()
        try {
            retriever.setDataSource(source.absolutePath)
            val rawWidth = metadataInt(retriever, MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH)
            val rawHeight = metadataInt(retriever, MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT)
            val rotation = metadataInt(retriever, MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)
            val swapped = rotation == 90 || rotation == 270
            val displayWidth = if (swapped) rawHeight else rawWidth
            val displayHeight = if (swapped) rawWidth else rawHeight
            val targetHeight = height
            val targetWidth = if (displayWidth > 0 && displayHeight > 0) {
                ((targetHeight.toLong() * displayWidth) / displayHeight).coerceIn(1L, MAX_THUMB_WIDTH.toLong()).toInt()
            } else {
                targetHeight
            }
            val timeUs = bucketMs * 1000L
            val frame = runCatching {
                retriever.getScaledFrameAtTime(timeUs, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, targetWidth, targetHeight)
            }.getOrNull() ?: runCatching {
                retriever.getScaledFrameAtTime(timeUs, MediaMetadataRetriever.OPTION_CLOSEST, targetWidth, targetHeight)
            }.getOrNull() ?: return null
            var scaled: Bitmap? = null
            try {
                val output = fitToHeight(frame, height) ?: return null
                if (output !== frame) scaled = output
                return writeJpegAtomically(output, target)
            } finally {
                runCatching { scaled?.recycle() }
                runCatching { frame.recycle() }
            }
        } finally {
            runCatching { retriever.release() }
        }
    }

    private fun generateImageThumbnail(source: File, height: Int, target: File): File? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(source.absolutePath, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
        var sampleSize = 1
        while (sampleSize < 16 && bounds.outHeight / (sampleSize * 2) >= height) sampleSize *= 2
        val options = BitmapFactory.Options().apply {
            inSampleSize = sampleSize
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }
        val decoded = runCatching { BitmapFactory.decodeFile(source.absolutePath, options) }.getOrNull() ?: return null
        var scaled: Bitmap? = null
        try {
            val output = fitToHeight(decoded, height) ?: return null
            if (output !== decoded) scaled = output
            return writeJpegAtomically(output, target)
        } finally {
            runCatching { scaled?.recycle() }
            runCatching { decoded.recycle() }
        }
    }

    /** Downsizes decoded images/scaled frames whose height exceeds [maxHeight]; never upscales. */
    private fun fitToHeight(decoded: Bitmap, maxHeight: Int): Bitmap? {
        if (decoded.width <= 0 || decoded.height <= 0) return null
        if (decoded.height <= maxHeight) return decoded
        val targetWidth = max(1, (decoded.width.toLong() * maxHeight / decoded.height).toInt())
        return runCatching { Bitmap.createScaledBitmap(decoded, targetWidth, maxHeight, true) }.getOrNull()
    }

    private fun metadataInt(retriever: MediaMetadataRetriever, key: Int): Int =
        runCatching { retriever.extractMetadata(key)?.toIntOrNull() ?: 0 }.getOrDefault(0)

    private fun writeJpegAtomically(bitmap: Bitmap, target: File): File? {
        val parent = target.parentFile ?: return null
        if (!parent.isDirectory && !parent.mkdirs() && !parent.isDirectory) return null
        val temp = File(parent, "." + target.name + "." + randomToken() + ".tmp")
        try {
            val ok = runCatching {
                FileOutputStream(temp).use { output ->
                    val compressed = bitmap.compress(Bitmap.CompressFormat.JPEG, THUMB_JPEG_QUALITY, output)
                    output.flush()
                    output.fd.sync()
                    compressed
                }
            }.getOrDefault(false)
            if (!ok || !temp.isFile || temp.length() <= 0L) return null
            if (target.exists()) target.delete()
            if (!temp.renameTo(target)) {
                temp.copyTo(target, overwrite = true)
                temp.delete()
            }
            return if (isUsableCacheFile(target)) target else null
        } catch (error: Exception) {
            return null
        } finally {
            if (temp.exists()) runCatching { temp.delete() }
        }
    }

    // ---------------------------------------------------------------- waveform

    private data class WaveformCache(
        val durationMs: Long,
        val sampleRate: Int,
        val peaks: FloatArray,
    )

    private fun readWaveformCache(file: File): WaveformCache? {
        if (!file.isFile || file.length() <= 0L || file.length() > MAX_WAVEFORM_CACHE_BYTES) return null
        return try {
            parseWaveformCache(file.readText(Charsets.UTF_8))
        } catch (error: Exception) {
            null
        }
    }

    private fun parseWaveformCache(text: String): WaveformCache? {
        val root = Json.parseToJsonElement(text) as? JsonObject ?: return null
        val version = (root["version"] as? JsonPrimitive)?.intOrNull ?: return null
        if (version != WAVEFORM_CACHE_VERSION) return null
        val durationMs = (root["durationMs"] as? JsonPrimitive)?.longOrNull ?: 0L
        val sampleRate = (root["sampleRate"] as? JsonPrimitive)?.intOrNull ?: 0
        if (sampleRate <= 0) return null
        val array = root["peaks"] as? JsonArray ?: return null
        if (array.isEmpty() || array.size > WaveformMath.MAX_POINTS * 2) return null
        val peaks = FloatArray(array.size)
        for (index in array.indices) {
            val primitive = array[index] as? JsonPrimitive ?: continue
            val value = primitive.floatOrNull ?: 0f
            peaks[index] = if (value.isFinite()) value.coerceIn(0f, 1f) else 0f
        }
        return WaveformCache(durationMs.coerceAtLeast(0L), sampleRate, peaks)
    }

    private fun writeWaveformCache(target: File, cache: WaveformCache) {
        val root = buildJsonObject {
            put("version", WAVEFORM_CACHE_VERSION)
            put("durationMs", cache.durationMs)
            put("sampleRate", cache.sampleRate)
            put("buckets", cache.peaks.size)
            put("peaks", buildJsonArray {
                for (peak in cache.peaks) add(JsonPrimitive(roundForCache(peak)))
            })
        }
        atomicWriteBytes(target, root.toString().toByteArray(Charsets.UTF_8))
    }

    private fun roundForCache(value: Float): Float {
        val clamped = if (value.isFinite()) value.coerceIn(0f, 1f) else 0f
        return (clamped * 10000f).roundToInt() / 10000f
    }

    /**
     * Decodes the first audio track with MediaExtractor + MediaCodec into a streaming bounded
     * peak accumulator (no temp WAV/PCM file). Returns null when there is no audio track, no
     * samples were produced, or decoding times out/fails. Codec and extractor are always released.
     */
    private fun decodeWaveform(source: File): WaveformCache? {
        val extractor = MediaExtractor()
        var codec: MediaCodec? = null
        try {
            runCatching { extractor.setDataSource(source.absolutePath) }.getOrElse { return null }
            val trackCount = runCatching { extractor.trackCount }.getOrDefault(0)
            var audioTrack = -1
            var format: MediaFormat? = null
            for (index in 0 until trackCount) {
                val candidate = runCatching { extractor.getTrackFormat(index) }.getOrNull() ?: continue
                val mime = candidate.getString(MediaFormat.KEY_MIME).orEmpty()
                if (mime.startsWith("audio/")) {
                    audioTrack = index
                    format = candidate
                    break
                }
            }
            if (audioTrack < 0 || format == null) return null
            runCatching { extractor.selectTrack(audioTrack) }.getOrElse { return null }
            val mime = format.getString(MediaFormat.KEY_MIME) ?: return null
            val decoder = runCatching { MediaCodec.createDecoderByType(mime) }.getOrNull() ?: return null
            codec = decoder
            val formatDurationUs = if (format.containsKey(MediaFormat.KEY_DURATION)) {
                runCatching { format.getLong(MediaFormat.KEY_DURATION) }.getOrDefault(0L)
            } else 0L
            var sampleRate = runCatching { format.getInteger(MediaFormat.KEY_SAMPLE_RATE) }.getOrDefault(0)
            var channels = runCatching { format.getInteger(MediaFormat.KEY_CHANNEL_COUNT) }.getOrDefault(1).coerceAtLeast(1)
            runCatching { format.setInteger(MediaFormat.KEY_PCM_ENCODING, AudioFormat.ENCODING_PCM_16BIT) }
            runCatching { decoder.configure(format, null, null, 0) }.getOrElse { return null }
            runCatching { decoder.start() }.getOrElse { return null }

            var encoding = AudioFormat.ENCODING_PCM_16BIT
            val accumulator = PeakAccumulator()
            val info = MediaCodec.BufferInfo()
            var inputDone = false
            var outputDone = false
            val startedAt = SystemClock.elapsedRealtime()
            var lastProgressAt = startedAt
            while (!outputDone) {
                val now = SystemClock.elapsedRealtime()
                if (now - startedAt > DECODE_TIMEOUT_MS || now - lastProgressAt > DECODE_IDLE_TIMEOUT_MS) return null
                var progressed = false
                if (!inputDone) {
                    val inputIndex = decoder.dequeueInputBuffer(DEQUEUE_TIMEOUT_US)
                    if (inputIndex >= 0) {
                        val inputBuffer = decoder.getInputBuffer(inputIndex)
                        if (inputBuffer != null) {
                            inputBuffer.clear()
                            val sampleSize = runCatching { extractor.readSampleData(inputBuffer, 0) }.getOrDefault(-1)
                            if (sampleSize < 0) {
                                decoder.queueInputBuffer(inputIndex, 0, 0, 0L, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                                inputDone = true
                            } else {
                                val pts = runCatching { extractor.sampleTime }.getOrDefault(0L).coerceAtLeast(0L)
                                decoder.queueInputBuffer(inputIndex, 0, sampleSize, pts, 0)
                                runCatching { extractor.advance() }
                            }
                            progressed = true
                        }
                    }
                }
                val outputIndex = decoder.dequeueOutputBuffer(info, DEQUEUE_TIMEOUT_US)
                when {
                    outputIndex == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                        val outFormat = decoder.outputFormat
                        val newRate = runCatching { outFormat.getInteger(MediaFormat.KEY_SAMPLE_RATE) }.getOrDefault(sampleRate)
                        val newChannels = runCatching { outFormat.getInteger(MediaFormat.KEY_CHANNEL_COUNT) }.getOrDefault(channels)
                        if (newRate > 0) sampleRate = newRate
                        if (newChannels > 0) channels = newChannels
                        encoding = runCatching { outFormat.getInteger(MediaFormat.KEY_PCM_ENCODING) }.getOrDefault(encoding)
                        progressed = true
                    }
                    outputIndex >= 0 -> {
                        val outputBuffer = decoder.getOutputBuffer(outputIndex)
                        if (outputBuffer != null && info.size > 0) {
                            pushPcm(outputBuffer, info.offset, info.size, encoding, channels, accumulator)
                        }
                        decoder.releaseOutputBuffer(outputIndex, false)
                        if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) outputDone = true
                        progressed = true
                    }
                    else -> Unit
                }
                if (progressed) lastProgressAt = SystemClock.elapsedRealtime()
            }

            val blockPeaks = accumulator.finish()
            if (blockPeaks.isEmpty()) return null
            val fixedPeaks = WaveformMath.aggregate(blockPeaks, WaveformMath.FIXED_BUCKETS).toFloatArray()
            if (fixedPeaks.isEmpty()) return null
            val effectiveRate = if (sampleRate > 0) sampleRate else FALLBACK_SAMPLE_RATE
            val durationMs = if (formatDurationUs > 0L) {
                formatDurationUs / 1000L
            } else if (sampleRate > 0) {
                accumulator.totalFrames * 1000L / sampleRate
            } else {
                0L
            }
            return WaveformCache(durationMs.coerceAtLeast(0L), effectiveRate, fixedPeaks)
        } catch (error: Exception) {
            return null
        } finally {
            runCatching { codec?.stop() }
            runCatching { codec?.release() }
            runCatching { extractor.release() }
        }
    }

    /**
     * Parses one decoded output buffer into mono frame peaks and pushes them into [accumulator].
     * 16-bit PCM is read explicitly as little-endian bytes; float and 8-bit PCM are also handled.
     * Multi-channel frames collapse to their max absolute channel amplitude.
     */
    private fun pushPcm(
        buffer: ByteBuffer,
        offset: Int,
        size: Int,
        encoding: Int,
        channels: Int,
        accumulator: PeakAccumulator,
    ) {
        val channelCount = channels.coerceAtLeast(1)
        val limit = buffer.limit()
        val start = offset.coerceAtLeast(0)
        val end = (offset + size).coerceAtMost(limit)
        if (end <= start) return
        when (encoding) {
            AudioFormat.ENCODING_PCM_FLOAT -> {
                val frameBytes = 4 * channelCount
                val frames = (end - start) / frameBytes
                if (frames <= 0) return
                val mono = FloatArray(frames)
                for (frame in 0 until frames) {
                    var peak = 0f
                    for (channel in 0 until channelCount) {
                        val base = start + frame * frameBytes + channel * 4
                        val bits = (buffer.get(base).toInt() and 0xff) or
                            ((buffer.get(base + 1).toInt() and 0xff) shl 8) or
                            ((buffer.get(base + 2).toInt() and 0xff) shl 16) or
                            ((buffer.get(base + 3).toInt() and 0xff) shl 24)
                        val value = java.lang.Float.intBitsToFloat(bits)
                        if (value.isFinite()) {
                            val amplitude = abs(value).coerceIn(0f, 1f)
                            if (amplitude > peak) peak = amplitude
                        }
                    }
                    mono[frame] = peak
                }
                accumulator.push(mono, frames)
            }
            AudioFormat.ENCODING_PCM_8BIT -> {
                val frames = (end - start) / channelCount
                if (frames <= 0) return
                val mono = FloatArray(frames)
                for (frame in 0 until frames) {
                    var peak = 0f
                    for (channel in 0 until channelCount) {
                        val unsigned = buffer.get(start + frame * channelCount + channel).toInt() and 0xff
                        val amplitude = abs(unsigned - 128) / 128f
                        if (amplitude > peak) peak = amplitude
                    }
                    mono[frame] = peak.coerceIn(0f, 1f)
                }
                accumulator.push(mono, frames)
            }
            else -> {
                val frameBytes = 2 * channelCount
                val frames = (end - start) / frameBytes
                if (frames <= 0) return
                val mono = FloatArray(frames)
                for (frame in 0 until frames) {
                    var peak = 0f
                    for (channel in 0 until channelCount) {
                        val base = start + frame * frameBytes + channel * 2
                        val lo = buffer.get(base).toInt() and 0xff
                        val hi = buffer.get(base + 1).toInt() and 0xff
                        val sample = ((hi shl 8) or lo).toShort().toInt()
                        val amplitude = abs(sample) / 32768f
                        if (amplitude > peak) peak = amplitude
                    }
                    mono[frame] = peak
                }
                accumulator.push(mono, frames)
            }
        }
    }

    // ---------------------------------------------------------------- shared helpers

    private fun <T> withDecodePermit(block: () -> T): T {
        DECODE_SEMAPHORE.acquireUninterruptibly()
        return try {
            block()
        } finally {
            DECODE_SEMAPHORE.release()
        }
    }

    private fun lockFor(key: String): Any = keyLocks.computeIfAbsent(key) { Any() }

    private fun sanitizeKey(cacheKey: String): String {
        val valid = cacheKey.isNotEmpty() && cacheKey.length <= MAX_KEY_LENGTH && cacheKey.all { ch ->
            ch in 'a'..'z' || ch in 'A'..'Z' || ch in '0'..'9' || ch == '_' || ch == '-'
        }
        if (valid) return cacheKey
        val digest = MessageDigest.getInstance("SHA-256").digest(cacheKey.toByteArray(Charsets.UTF_8))
        val hex = digest.joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }
        return "sha256_" + hex
    }

    private fun isUsableCacheFile(file: File): Boolean = file.isFile && file.length() > 0L

    private fun touch(file: File) {
        runCatching { file.setLastModified(System.currentTimeMillis()) }
    }

    private fun randomToken(): String = UUID.randomUUID().toString().replace("-", "")

    private fun atomicWriteBytes(target: File, bytes: ByteArray) {
        val parent = target.parentFile ?: throw IllegalStateException("cache target has no parent directory")
        if (!parent.isDirectory && !parent.mkdirs() && !parent.isDirectory) {
            throw IllegalStateException("cannot create cache directory")
        }
        val temp = File(parent, "." + target.name + "." + randomToken() + ".tmp")
        try {
            FileOutputStream(temp).use { output ->
                output.write(bytes)
                output.flush()
                output.fd.sync()
            }
            if (target.exists()) target.delete()
            if (!temp.renameTo(target)) {
                temp.copyTo(target, overwrite = true)
                temp.delete()
            }
        } finally {
            if (temp.exists()) runCatching { temp.delete() }
        }
    }

    companion object {
        private const val TAG = "StoryForgeMediaCache"
        private const val TIME_BUCKET_MS = 500L
        private const val MIN_THUMB_HEIGHT = 160
        private const val MAX_THUMB_HEIGHT = 240
        private const val MAX_THUMB_WIDTH = 1920
        private const val THUMB_JPEG_QUALITY = 80
        private const val WAVEFORM_CACHE_VERSION = 1
        private const val MAX_KEY_LENGTH = 128
        private const val MAX_WAVEFORM_CACHE_BYTES = 4L * 1024 * 1024
        private const val DEFAULT_MAX_CACHE_BYTES = 256L * 1024 * 1024
        private const val PROTECTED_AGE_MS = 30_000L
        private const val TRIM_INTERVAL_MS = 60_000L
        private const val DEQUEUE_TIMEOUT_US = 10_000L
        private const val DECODE_TIMEOUT_MS = 120_000L
        private const val DECODE_IDLE_TIMEOUT_MS = 5_000L
        private const val FALLBACK_SAMPLE_RATE = 16000
        private const val MAX_CONCURRENT_DECODERS = 2
        private val DECODE_SEMAPHORE = Semaphore(MAX_CONCURRENT_DECODERS, true)
    }
}
