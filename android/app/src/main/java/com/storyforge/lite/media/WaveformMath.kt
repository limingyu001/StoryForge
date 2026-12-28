package com.storyforge.lite.media

import kotlin.math.max
import kotlin.math.min

/**
 * Pure-JVM waveform math (no Android dependencies) so it can be unit tested on the host JVM.
 * Peaks are max absolute amplitudes normalized to 0f..1f (full-scale = 1f).
 */
object WaveformMath {
    /** Fixed on-disk resolution; requests with a different point count are re-aggregated from this. */
    const val FIXED_BUCKETS = 4000
    const val DEFAULT_POINTS = 200
    const val MIN_POINTS = 1
    const val MAX_POINTS = 4000

    /** Requested point count is clamped into [MIN_POINTS, MAX_POINTS]. */
    fun normalizePoints(points: Int): Int = points.coerceIn(MIN_POINTS, MAX_POINTS)

    /** 16-bit signed PCM sample (full scale 32768) to 0f..1f. */
    fun normalizePcm16(sample: Short): Float = kotlin.math.abs(sample.toInt()) / 32768f

    /**
     * Max-pools [source] peaks into [points] buckets using proportional bucket boundaries.
     * The same routine maps decode block-maxima to [FIXED_BUCKETS] and then fixed buckets to the
     * requested point count. Non-finite values are ignored and values are clamped to 0f..1f.
     * Returns an empty list for empty input; otherwise size == normalizePoints(points).
     */
    fun aggregate(source: FloatArray, points: Int): List<Float> {
        if (source.isEmpty()) return emptyList()
        val outPoints = normalizePoints(points)
        val n = source.size
        return List(outPoints) { index ->
            val start = ((index.toLong() * n) / outPoints).toInt().coerceIn(0, n - 1)
            var end = (((index + 1).toLong() * n) / outPoints).toInt()
            if (end <= start) end = start + 1
            if (end > n) end = n
            var peak = 0f
            for (i in start until end) {
                val value = source[i]
                if (value.isFinite()) {
                    val clamped = when {
                        value <= 0f -> 0f
                        value >= 1f -> 1f
                        else -> value
                    }
                    if (clamped > peak) peak = clamped
                }
            }
            peak
        }
    }
}

/**
 * Bounded streaming peak accumulator over mono normalized (0f..1f) frames.
 * Every [initialBlockFrames] frames it records one max-abs block peak. If the block array would
 * exceed [maxBlocks], adjacent blocks are merged pairwise (framesPerBlock doubles), keeping memory
 * bounded for very long media while preserving a time-proportional envelope.
 */
class PeakAccumulator(
    initialBlockFrames: Int = DEFAULT_BLOCK_FRAMES,
    maxBlocks: Int = MAX_BLOCKS,
) {
    private var blocks = FloatArray(1024)
    private var blockCount = 0
    private var framesPerBlock = max(1, initialBlockFrames)
    private val maxBlockCount = max(2, maxBlocks)
    private var currentFrames = 0
    private var currentPeak = 0f

    /** Total frames pushed so far (mono frames, not samples across channels). */
    var totalFrames: Long = 0L
        private set

    fun push(samples: FloatArray, count: Int = samples.size) {
        val limit = min(max(0, count), samples.size)
        var index = 0
        while (index < limit) {
            val take = min(framesPerBlock - currentFrames, limit - index)
            val end = index + take
            for (i in index until end) {
                val value = samples[i]
                if (value.isFinite()) {
                    val clamped = when {
                        value <= 0f -> 0f
                        value >= 1f -> 1f
                        else -> value
                    }
                    if (clamped > currentPeak) currentPeak = clamped
                }
            }
            currentFrames += take
            totalFrames += take.toLong()
            index = end
            if (currentFrames >= framesPerBlock) flushBlock()
        }
    }

    /** Returns block maxima in chronological order, including any trailing partial block. */
    fun finish(): FloatArray {
        if (currentFrames > 0) flushBlock()
        return blocks.copyOf(blockCount)
    }

    private fun flushBlock() {
        if (blockCount >= maxBlockCount) mergeBlocks()
        if (blockCount >= blocks.size) {
            blocks = blocks.copyOf(min(maxBlockCount, max(blocks.size * 2, blockCount + 1)))
        }
        blocks[blockCount++] = if (currentPeak.isFinite()) currentPeak.coerceIn(0f, 1f) else 0f
        currentFrames = 0
        currentPeak = 0f
    }

    private fun mergeBlocks() {
        var out = 0
        var i = 0
        while (i + 1 < blockCount) {
            blocks[out++] = max(blocks[i], blocks[i + 1])
            i += 2
        }
        if (i < blockCount) blocks[out++] = blocks[i]
        blockCount = out
        framesPerBlock = if (framesPerBlock > Int.MAX_VALUE / 2) Int.MAX_VALUE else framesPerBlock * 2
    }

    companion object {
        const val DEFAULT_BLOCK_FRAMES = 512
        const val MAX_BLOCKS = 500_000
    }
}
