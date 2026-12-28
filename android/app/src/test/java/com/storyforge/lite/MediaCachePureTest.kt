package com.storyforge.lite

import com.storyforge.lite.media.PeakAccumulator
import com.storyforge.lite.media.WaveformMath
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class MediaCachePureTest {
    @Test
    fun aggregateHandlesPointCountBoundsAndLength() {
        val source = FloatArray(4000) { index -> (index % 100) / 100f }
        assertEquals(1, WaveformMath.aggregate(source, 0).size)
        assertEquals(1, WaveformMath.aggregate(source, -10).size)
        assertEquals(4000, WaveformMath.aggregate(source, 1_000_000).size)
        assertEquals(200, WaveformMath.aggregate(source, 200).size)
        assertEquals(1, WaveformMath.normalizePoints(0))
        assertEquals(4000, WaveformMath.normalizePoints(99_999))
        assertEquals(200, WaveformMath.normalizePoints(200))
    }

    @Test
    fun aggregateMaxPoolsProportionalBuckets() {
        val source = floatArrayOf(0f, 0.25f, 0.5f, 0.75f, 1f, 0.1f, 0.2f, 0.3f)
        assertEquals(listOf(0.25f, 0.75f, 1f, 0.3f), WaveformMath.aggregate(source, 4))

        // Upsampling a short source still yields the requested count within the same range.
        val upsampled = WaveformMath.aggregate(floatArrayOf(0.2f, 0.9f), 9)
        assertEquals(9, upsampled.size)
        assertEquals(0.2f, upsampled.first(), 0.0001f)
        assertEquals(0.9f, upsampled.last(), 0.0001f)
        assertTrue(upsampled.all { it >= 0f && it <= 1f })
    }

    @Test
    fun aggregateClampsOutOfRangeAndHandlesEmptyInput() {
        val source = floatArrayOf(-2f, 3f, Float.NaN, 0.5f, Float.POSITIVE_INFINITY, 0.25f)
        val result = WaveformMath.aggregate(source, 3)
        assertEquals(listOf(1f, 0.5f, 0.25f), result)
        assertTrue(result.all { it >= 0f && it <= 1f })
        assertTrue(WaveformMath.aggregate(FloatArray(0), 100).isEmpty())
        assertEquals(1f, WaveformMath.normalizePcm16(Short.MIN_VALUE), 0.0001f)
        assertEquals(0f, WaveformMath.normalizePcm16(0), 0.0001f)
    }

    @Test
    fun peakAccumulatorBuildsBlockMaximaAndMergesWhenBounded() {
        val accumulator = PeakAccumulator(initialBlockFrames = 2, maxBlocks = 4)
        accumulator.push(floatArrayOf(0.1f, 0.9f, 0.2f, 0.3f, 0.8f, 0.1f, 0.4f, 0.5f))
        assertEquals(8L, accumulator.totalFrames)
        // Fifth block forces a pairwise merge of blocks [0.9, 0.3, 0.8, 0.5] -> [0.9, 0.8].
        accumulator.push(floatArrayOf(0.6f, 0.7f))
        assertArrayEquals(floatArrayOf(0.9f, 0.8f, 0.7f), accumulator.finish(), 0.0001f)
        assertEquals(10L, accumulator.totalFrames)

        // Trailing partial block is flushed; out-of-range values clamp to 0..1.
        val partial = PeakAccumulator(initialBlockFrames = 4, maxBlocks = 8)
        partial.push(floatArrayOf(0.3f, 1.5f, -1f, 0.2f, 0.4f))
        assertArrayEquals(floatArrayOf(1f, 0.4f), partial.finish(), 0.0001f)
    }
}
