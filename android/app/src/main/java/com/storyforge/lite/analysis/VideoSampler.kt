package com.storyforge.lite.analysis

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.MediaMetadataRetriever
import java.io.File
import java.io.FileOutputStream
import java.util.Locale
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sqrt

data class ScanStat(val timestampMs: Int, val diff: Double?, val std: Double, val blur: Double)
data class SegmentSpan(val segmentId: String, val span: TimeSpan)
data class SamplePoint(val timestampMs: Int, val reason: String, val signalId: String? = null)

/**
 * Lightweight local video sampling: scans one thumbnail per second, splits scenes on adaptive
 * frame-difference peaks, enforces max/min segment durations, derives visual-change signals and
 * extracts evidence frames with MediaMetadataRetriever (platform MediaCodec decoder).
 */
class VideoSampler(
    private val file: File,
    val durationMs: Int,
    private val width: Int,
    private val height: Int,
    private val rotationDegrees: Int,
) {
    private val retriever = MediaMetadataRetriever().apply { setDataSource(file.absolutePath) }
    private val displayWidth: Int = if (rotationDegrees == 90 || rotationDegrees == 270) height else width
    private val displayHeight: Int = if (rotationDegrees == 90 || rotationDegrees == 270) width else height

    fun close() {
        runCatching { retriever.release() }
    }

    fun scanStats(onProgress: (Int) -> Unit = {}): List<ScanStat> {
        val targetWidth = 160
        val targetHeight = max(2, (targetWidth * displayHeight.toFloat() / max(1, displayWidth).toFloat()).roundToInt())
        val stats = ArrayList<ScanStat>()
        var previous: IntArray? = null
        var count = 0
        var timestamp = 0
        while (timestamp < durationMs) {
            val bitmap = runCatching {
                retriever.getScaledFrameAtTime(timestamp.toLong() * 1000L, MediaMetadataRetriever.OPTION_CLOSEST, targetWidth, targetHeight)
            }.getOrNull()
            if (bitmap != null) {
                val bw = bitmap.width
                val bh = bitmap.height
                val pixels = IntArray(bw * bh)
                bitmap.getPixels(pixels, 0, bw, 0, 0, bw, bh)
                bitmap.recycle()
                val gray = IntArray(pixels.size)
                for (index in pixels.indices) {
                    val color = pixels[index]
                    gray[index] = (((color shr 16) and 0xff) * 299 + ((color shr 8) and 0xff) * 587 + (color and 0xff) * 114) / 1000
                }
                val prev = previous
                val diff = if (prev != null && prev.size == gray.size) {
                    var sum = 0L
                    for (index in gray.indices) sum += abs(gray[index] - prev[index])
                    sum.toDouble() / gray.size
                } else null
                stats.add(ScanStat(timestamp, diff, stdGray(gray), laplacianVariance(gray, bw, bh)))
                previous = gray
            }
            count += 1
            if (count % 10 == 0) onProgress(timestamp)
            timestamp += AnalysisConfig.SCAN_INTERVAL_MS
        }
        return stats
    }

    private fun stdGray(gray: IntArray): Double {
        if (gray.isEmpty()) return 0.0
        var sum = 0.0
        for (value in gray) sum += value
        val mean = sum / gray.size
        var variance = 0.0
        for (value in gray) {
            val delta = value - mean
            variance += delta * delta
        }
        return sqrt(variance / gray.size)
    }

    private fun laplacianVariance(gray: IntArray, w: Int, h: Int): Double {
        if (w < 3 || h < 3) return 0.0
        var sum = 0.0
        var sumSq = 0.0
        var count = 0
        for (y in 1 until h - 1) {
            val row = y * w
            for (x in 1 until w - 1) {
                val index = row + x
                val lap = 4 * gray[index] - gray[index - 1] - gray[index + 1] - gray[index - w] - gray[index + w]
                sum += lap
                sumSq += lap.toDouble() * lap.toDouble()
                count += 1
            }
        }
        if (count == 0) return 0.0
        val mean = sum / count
        return max(0.0, sumSq / count - mean * mean)
    }

    fun detectSegments(stats: List<ScanStat>): List<SegmentSpan> {
        val diffByTime = HashMap<Int, Double>()
        for (stat in stats) {
            if (stat.timestampMs > 0 && stat.diff != null) diffByTime[stat.timestampMs] = stat.diff
        }
        val cuts = ArrayList<Int>()
        var lastCut = 0
        for (stat in stats) {
            val timestamp = stat.timestampMs
            val diff = stat.diff ?: continue
            if (timestamp <= 0 || timestamp - lastCut < AnalysisConfig.MIN_SEGMENT_MS) continue
            val window = ArrayList<Double>()
            for (offset in -2..2) {
                if (offset == 0) continue
                diffByTime[timestamp + offset * AnalysisConfig.SCAN_INTERVAL_MS]?.let { window.add(it) }
            }
            val mean = if (window.isEmpty()) 0.0 else window.average()
            val variance = if (window.size < 2) 0.0 else window.sumOf { (it - mean) * (it - mean) } / window.size
            val threshold = max(AnalysisConfig.DIFF_CUT_THRESHOLD, mean + 3.0 * sqrt(variance))
            if (diff >= threshold) {
                cuts.add(timestamp)
                lastCut = timestamp
            }
        }
        val starts = ArrayList<Int>()
        starts.add(0)
        for (cut in cuts) if (cut > starts.last() && cut < durationMs) starts.add(cut)
        val base = ArrayList<IntArray>()
        for (index in starts.indices) {
            val start = starts[index]
            val end = if (index + 1 < starts.size) starts[index + 1] else durationMs
            if (end > start) base.add(intArrayOf(start, end))
        }
        if (base.isEmpty()) base.add(intArrayOf(0, max(1, durationMs)))

        val finalSegments = ArrayList<IntArray>()
        for (segment in base) {
            val segStart = segment[0]
            val segEnd = segment[1]
            val duration = segEnd - segStart
            if (duration <= AnalysisConfig.MAX_SEGMENT_MS) {
                finalSegments.add(segment)
                continue
            }
            val count = max(1, ceil(duration.toDouble() / AnalysisConfig.TARGET_SEGMENT_MS.toDouble()).toInt())
            val step = max(1, ceil(duration.toDouble() / count.toDouble()).toInt())
            val boundaries = ArrayList<Int>()
            boundaries.add(segStart)
            for (k in 1 until count) {
                val nominal = segStart + k * step
                val minBoundary = segStart + AnalysisConfig.MIN_SEGMENT_MS
                val maxBoundary = segEnd - AnalysisConfig.MIN_SEGMENT_MS
                if (minBoundary > maxBoundary) break
                val snapLo = max(minBoundary, nominal - AnalysisConfig.SPLIT_SNAP_WINDOW_MS)
                val snapHi = min(maxBoundary, nominal + AnalysisConfig.SPLIT_SNAP_WINDOW_MS)
                var bestTimestamp = nominal.coerceIn(minBoundary, maxBoundary)
                var bestDiff = -1.0
                if (snapLo <= snapHi) {
                    for (stat in stats) {
                        if (stat.timestampMs in snapLo..snapHi && stat.diff != null && stat.diff > bestDiff) {
                            bestDiff = stat.diff
                            bestTimestamp = stat.timestampMs
                        }
                    }
                }
                if (bestTimestamp - boundaries.last() >= AnalysisConfig.MIN_SEGMENT_MS && segEnd - bestTimestamp >= AnalysisConfig.MIN_SEGMENT_MS) {
                    boundaries.add(bestTimestamp)
                }
            }
            boundaries.add(segEnd)
            for (index in 0 until boundaries.size - 1) {
                if (boundaries[index + 1] > boundaries[index]) finalSegments.add(intArrayOf(boundaries[index], boundaries[index + 1]))
            }
        }
        return finalSegments.mapIndexed { index, span ->
            SegmentSpan(String.format(Locale.US, "scene_%04d", index + 1), TimeSpan(span[0], span[1]))
        }
    }

    fun buildSignals(stats: List<ScanStat>, segments: List<SegmentSpan>): List<ChangeSignalRecord> {
        val motion = stats.filter { it.diff != null && it.diff >= AnalysisConfig.MOTION_THRESHOLD }
        val signals = ArrayList<ChangeSignalRecord>()
        var counter = 0
        for (segment in segments) {
            val guard = AnalysisConfig.SCENE_CUT_GUARD_MS
            val candidates = motion.filter {
                it.timestampMs >= segment.span.startMs + guard &&
                    it.timestampMs < segment.span.endMs - guard &&
                    it.timestampMs < segment.span.endMs
            }.sortedByDescending { it.diff ?: 0.0 }
            val peaks = ArrayList<ScanStat>()
            for (candidate in candidates) {
                if (peaks.size >= AnalysisConfig.MAX_CHANGE_SIGNALS_PER_SEGMENT) break
                if (peaks.any { abs(it.timestampMs - candidate.timestampMs) < AnalysisConfig.CHANGE_PEAK_MIN_GAP_MS }) continue
                peaks.add(candidate)
            }
            peaks.sortBy { it.timestampMs }
            for (peak in peaks) {
                val peakMs = peak.timestampMs
                var before = max(segment.span.startMs, peakMs - AnalysisConfig.CHANGE_BEFORE_OFFSET_MS)
                var after = min(segment.span.endMs - 1, peakMs + AnalysisConfig.CHANGE_AFTER_OFFSET_MS)
                if (after - before < AnalysisConfig.CHANGE_MIN_SPAN_MS) {
                    before = max(segment.span.startMs, after - AnalysisConfig.CHANGE_MIN_SPAN_MS)
                    if (after - before < AnalysisConfig.CHANGE_MIN_SPAN_MS) {
                        after = min(segment.span.endMs - 1, before + AnalysisConfig.CHANGE_MIN_SPAN_MS)
                    }
                }
                if (after <= before) continue
                counter += 1
                signals.add(
                    ChangeSignalRecord(
                        signalId = String.format(Locale.US, "signal_%04d", counter),
                        segmentId = segment.segmentId,
                        source = "diff_peak",
                        peakMs = peakMs,
                        span = TimeSpan(before, after),
                        strength = peak.diff ?: 0.0,
                        beforeMs = before,
                        afterMs = after,
                    ),
                )
            }
        }
        return signals
    }

    @Synchronized
    fun sampleFrames(
        segment: SegmentSpan,
        signals: List<ChangeSignalRecord>,
        runDir: File,
    ): List<FrameRecord> {
        val points = selectPoints(segment, signals)
        val framesDir = File(runDir, "frames").apply { mkdirs() }
        val frames = ArrayList<FrameRecord>()
        for (point in points) {
            val timestamp = point.timestampMs
            var extractedMs = -1
            var saved = false
            for (offset in listOf(0, 200, 1000, 5000)) {
                val attemptMs = max(0, timestamp - offset)
                val bitmap = runCatching {
                    retriever.getFrameAtTime(attemptMs.toLong() * 1000L, MediaMetadataRetriever.OPTION_CLOSEST)
                }.getOrNull() ?: continue
                val target = File(framesDir, String.format(Locale.US, "%s_%08d.jpg", segment.segmentId, timestamp))
                val ok = runCatching {
                    FileOutputStream(target).use { output ->
                        bitmap.compress(Bitmap.CompressFormat.JPEG, AnalysisConfig.FRAME_EVIDENCE_JPEG_QUALITY, output)
                    }
                }.getOrDefault(false)
                bitmap.recycle()
                if (ok && target.isFile && target.length() > 0L) {
                    extractedMs = attemptMs
                    saved = true
                    break
                } else if (target.exists()) {
                    target.delete()
                }
            }
            if (!saved) {
                throw RuntimeException("抽帧失败：" + file.name + " 在 " + timestamp + " ms 没有输出画面")
            }
            frames.add(
                FrameRecord(
                    frameId = String.format(Locale.US, "f%08d", timestamp),
                    timestampMs = timestamp,
                    file = "frames/" + String.format(Locale.US, "%s_%08d.jpg", segment.segmentId, timestamp),
                    description = null,
                    reason = point.reason,
                    changeSignalId = point.signalId,
                    requestedMs = timestamp,
                    extractedMs = extractedMs,
                    approximate = abs(extractedMs - timestamp) > 1000,
                    nearDuplicateOf = null,
                ),
            )
        }
        return frames
    }

    private fun selectPoints(segment: SegmentSpan, signals: List<ChangeSignalRecord>): List<SamplePoint> {
        val cap = AnalysisConfig.MAX_FRAMES_PER_SEGMENT
        val changeCap = AnalysisConfig.MAX_CHANGE_FRAMES_PER_SEGMENT
        val ordered = signals.filter { it.segmentId == segment.segmentId }
            .sortedWith(compareByDescending<ChangeSignalRecord> { it.strength }.thenBy { it.peakMs }.thenBy { it.signalId })
            .take(min(cap, AnalysisConfig.MAX_CHANGE_SIGNALS_PER_SEGMENT))
        val changes = ArrayList<SamplePoint>()
        for (signal in ordered) {
            if (changes.size >= changeCap) break
            for (value in listOfNotNull(signal.afterMs, signal.beforeMs)) {
                if (changes.size >= changeCap) break
                if (value < segment.span.startMs || value >= segment.span.endMs) continue
                if (changes.any { abs(it.timestampMs - value) < AnalysisConfig.FRAME_DEDUP_GAP_MS }) continue
                changes.add(SamplePoint(value, "change", signal.signalId))
            }
        }
        if (changes.isEmpty() && ordered.isNotEmpty()) {
            val signal = ordered[0]
            val value = signal.afterMs ?: signal.beforeMs
            if (value != null && value >= segment.span.startMs && value < segment.span.endMs) {
                changes.add(SamplePoint(value, "change", signal.signalId))
            }
        }
        val anchorBudget = max(0, cap - changes.size)
        val anchors = ArrayList<SamplePoint>()
        if (anchorBudget > 0) {
            val duration = max(1, segment.span.endMs - segment.span.startMs)
            val interval = max(AnalysisConfig.FRAME_INTERVAL_MS, (duration + anchorBudget - 1) / anchorBudget)
            var timestamp = segment.span.startMs
            while (timestamp < segment.span.endMs && anchors.size < anchorBudget) {
                if (changes.none { abs(it.timestampMs - timestamp) < AnalysisConfig.FRAME_DEDUP_GAP_MS } &&
                    anchors.none { abs(it.timestampMs - timestamp) < AnalysisConfig.FRAME_DEDUP_GAP_MS }
                ) {
                    anchors.add(SamplePoint(timestamp, "anchor"))
                }
                timestamp += interval
            }
        }
        val points = ArrayList<SamplePoint>()
        points.addAll(changes)
        points.addAll(anchors)
        if (points.isEmpty()) points.add(SamplePoint(segment.span.startMs + (segment.span.endMs - segment.span.startMs) / 2, "representative"))

        val priority = mapOf("change" to 0, "anchor" to 1, "representative" to 2)
        val deduped = LinkedHashMap<Int, SamplePoint>()
        for (point in points) {
            val existing = deduped[point.timestampMs]
            if (existing == null || (priority[point.reason] ?: 9) < (priority[existing.reason] ?: 9)) {
                deduped[point.timestampMs] = point
            }
        }
        val result = deduped.values.sortedBy { it.timestampMs }.toMutableList()
        while (result.size > cap) {
            val removable = result.indices.filter { result[it].reason != "change" }
            if (removable.isEmpty()) break
            val middle = result.size / 2
            val removeIndex = removable.minByOrNull { abs(it - middle) } ?: break
            result.removeAt(removeIndex)
        }
        return result
    }
}

object FrameImages {
    /** Smaller JPEG copy used only for model upload; evidence frames stay untouched. */
    fun modelFrame(source: File, runDir: File): File {
        val stem = source.nameWithoutExtension
        val target = File(File(runDir, "frames_model").apply { mkdirs() }, stem + "_w" + AnalysisConfig.MODEL_FRAME_MAX_WIDTH + "_q" + AnalysisConfig.MODEL_FRAME_JPEG_QUALITY + ".jpg")
        if (target.isFile && target.length() > 0L) return target
        val original = runCatching { BitmapFactory.decodeFile(source.absolutePath) }.getOrNull() ?: return source
        val targetWidth = min(AnalysisConfig.MODEL_FRAME_MAX_WIDTH, original.width)
        val bitmap = if (targetWidth < original.width && original.width > 0) {
            val targetHeight = max(1, (original.height.toFloat() * targetWidth / original.width).roundToInt())
            Bitmap.createScaledBitmap(original, targetWidth, targetHeight, true)
        } else original
        val temp = File(target.parentFile, "." + target.name + ".tmp")
        val ok = runCatching {
            FileOutputStream(temp).use { output ->
                bitmap.compress(Bitmap.CompressFormat.JPEG, AnalysisConfig.MODEL_FRAME_JPEG_QUALITY, output)
            }
        }.getOrDefault(false)
        if (bitmap !== original) bitmap.recycle()
        original.recycle()
        if (!ok || !temp.isFile || temp.length() <= 0L) {
            if (temp.exists()) temp.delete()
            return source
        }
        if (target.exists()) target.delete()
        if (!temp.renameTo(target)) {
            temp.copyTo(target, overwrite = true)
            temp.delete()
        }
        return target
    }
}
