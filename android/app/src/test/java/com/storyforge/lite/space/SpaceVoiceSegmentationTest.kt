package com.storyforge.lite.space

import kotlin.math.sqrt
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SpaceVoiceSegmentationTest {
    private companion object {
        const val CHUNK_SAMPLES = 512
        const val SAMPLE_RATE = 16000
    }

    private fun chunk(value: Float): FloatArray = FloatArray(CHUNK_SAMPLES) { value }

    private fun durationOfChunks(chunks: Int): Int =
        chunks * CHUNK_SAMPLES * 1000 / SAMPLE_RATE

    private fun feed(
        segmenter: SpaceVoiceSegmenter,
        count: Int,
        probability: Float,
        value: Float = 0.25f,
    ): List<SpaceVoiceSegmentOutcome> {
        val data = chunk(value)
        return (0 until count).map { segmenter.accept(data, probability) }
    }

    private fun startSpeech(
        segmenter: SpaceVoiceSegmenter = SpaceVoiceSegmenter(),
        requiredChunks: Int = 5,
        probability: Float = 0.9f,
    ): SpaceVoiceSegmenter {
        val outcomes = feed(segmenter, requiredChunks, probability)
        for (i in 0 until requiredChunks - 1) {
            assertEquals("chunk $i", SpaceVoiceSegmentOutcome.None, outcomes[i])
        }
        assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, outcomes.last())
        assertTrue(segmenter.isInSpeech())
        return segmenter
    }

    private fun finishWithSilence(
        segmenter: SpaceVoiceSegmenter,
        silenceChunks: Int,
        probability: Float = 0f,
    ): SpaceVoiceSegmentOutcome.Utterance {
        val outcomes = feed(segmenter, silenceChunks, probability, value = 0f)
        for (i in 0 until silenceChunks - 1) {
            assertEquals("silence chunk $i", SpaceVoiceSegmentOutcome.None, outcomes[i])
        }
        val last = outcomes.last()
        assertTrue("expected Utterance but was $last", last is SpaceVoiceSegmentOutcome.Utterance)
        assertFalse(segmenter.isInSpeech())
        return last as SpaceVoiceSegmentOutcome.Utterance
    }

    private fun ascii(bytes: ByteArray, offset: Int, length: Int): String =
        (offset until offset + length).map { bytes[it].toInt().toChar() }.joinToString("")

    private fun readShortLE(bytes: ByteArray, offset: Int): Int {
        val lo = bytes[offset].toInt() and 0xFF
        val hi = bytes[offset + 1].toInt() and 0xFF
        return ((hi shl 8) or lo).toShort().toInt()
    }

    private fun readIntLE(bytes: ByteArray, offset: Int): Int {
        val b0 = bytes[offset].toInt() and 0xFF
        val b1 = bytes[offset + 1].toInt() and 0xFF
        val b2 = bytes[offset + 2].toInt() and 0xFF
        val b3 = bytes[offset + 3].toInt() and 0xFF
        return b0 or (b1 shl 8) or (b2 shl 16) or (b3 shl 24)
    }

    // --- 配置 ---------------------------------------------------------------

    @Test
    fun defaultAndBargeInConfigsMatchContract() {
        assertEquals(SpaceVoiceSegmentationConfig(), SpaceVoiceSegmenter.NORMAL)
        val normal = SpaceVoiceSegmenter.NORMAL
        assertEquals(0.5f, normal.speechThreshold, 0f)
        assertEquals(0.35f, normal.negThreshold, 0f)
        assertEquals(160, normal.minSpeechMs)
        assertEquals(640, normal.endSilenceMs)
        assertEquals(320, normal.preRollMs)
        assertEquals(12000, normal.maxUtteranceMs)
        assertEquals(32, normal.chunkMs)

        val bargeIn = SpaceVoiceSegmenter.BARGE_IN
        assertEquals(0.75f, bargeIn.speechThreshold, 0f)
        assertEquals(0.55f, bargeIn.negThreshold, 0f)
        assertEquals(320, bargeIn.minSpeechMs)
        assertEquals(700, bargeIn.endSilenceMs)
        assertEquals(256, bargeIn.preRollMs)
        assertEquals(8000, bargeIn.maxUtteranceMs)
        assertEquals(32, bargeIn.chunkMs)
    }

    // --- idle / 候选 / 预卷 --------------------------------------------------

    @Test
    fun speechStartsAfterMinimumSpeechChunks() {
        val segmenter = SpaceVoiceSegmenter()
        val outcomes = feed(segmenter, 5, 0.5f)
        assertEquals(
            listOf(
                SpaceVoiceSegmentOutcome.None,
                SpaceVoiceSegmentOutcome.None,
                SpaceVoiceSegmentOutcome.None,
                SpaceVoiceSegmentOutcome.None,
                SpaceVoiceSegmentOutcome.SpeechStarted,
            ),
            outcomes,
        )
        assertTrue(segmenter.isInSpeech())
    }

    @Test
    fun candidateBelowThresholdDoesNotTriggerAndResets() {
        val segmenter = SpaceVoiceSegmenter()
        // 4 个高于阈值的 chunk 不足 minSpeechMs=160ms（5 个 chunk）
        repeat(4) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(1f), 0.9f)) }
        assertFalse(segmenter.isInSpeech())

        // 低概率 chunk 将候选清零
        assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0.1f), 0.2f))
        assertFalse(segmenter.isInSpeech())

        // 重新累计 4 个仍不足
        repeat(4) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0.2f), 0.9f)) }
        assertFalse(segmenter.isInSpeech())

        // 第 5 个才进入 speech
        assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, segmenter.accept(chunk(0.3f), 0.9f))
        assertTrue(segmenter.isInSpeech())

        // 概率低于 speechThreshold 时即使接近也不会累计
        val below = SpaceVoiceSegmenter()
        repeat(10) { assertEquals(SpaceVoiceSegmentOutcome.None, below.accept(chunk(1f), 0.49f)) }
        assertFalse(below.isInSpeech())
    }

    @Test
    fun preRollChunksArePrependedWhenSpeechStarts() {
        val segmenter = SpaceVoiceSegmenter()
        // 3 个低于阈值的 chunk 进入预卷
        assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0.1f), 0.1f))
        assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0.2f), 0.2f))
        assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0.3f), 0.3f))

        // 5 个候选达到 minSpeechMs=160ms
        repeat(4) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0.6f), 0.6f)) }
        assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, segmenter.accept(chunk(0.6f), 0.6f))

        val utterance = finishWithSilence(segmenter, 20)
        // 3 预卷 + 5 候选 + 20 句尾静音
        assertEquals(28 * CHUNK_SAMPLES, utterance.samples.size)
        assertEquals(durationOfChunks(28), utterance.durationMs)
        assertEquals(896, utterance.durationMs)
        assertEquals(0.1f, utterance.samples[0], 0f)
        assertEquals(0.2f, utterance.samples[CHUNK_SAMPLES], 0f)
        assertEquals(0.3f, utterance.samples[2 * CHUNK_SAMPLES], 0f)
        assertEquals(0.6f, utterance.samples[3 * CHUNK_SAMPLES], 0f)
        assertEquals(0.6f, utterance.samples[7 * CHUNK_SAMPLES], 0f)
        assertEquals(0f, utterance.samples[8 * CHUNK_SAMPLES], 0f)
        assertEquals(0f, utterance.samples[utterance.samples.size - 1], 0f)
    }

    @Test
    fun preRollIsCappedAtConfiguredDuration() {
        val segmenter = SpaceVoiceSegmenter()
        // NORMAL preRollMs=320 / chunkMs=32 = 最多保留 10 个之前的 chunk
        for (i in 0 until 15) {
            assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk((i + 1).toFloat()), 0f))
        }
        repeat(4) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0.9f), 0.9f)) }
        assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, segmenter.accept(chunk(0.9f), 0.9f))

        val utterance = finishWithSilence(segmenter, 20)
        // 最近 10 个预卷（值 6..15）+ 5 候选 + 20 静音
        assertEquals(35 * CHUNK_SAMPLES, utterance.samples.size)
        assertEquals(6f, utterance.samples[0], 0f)
        assertEquals(15f, utterance.samples[9 * CHUNK_SAMPLES], 0f)
        assertEquals(0.9f, utterance.samples[10 * CHUNK_SAMPLES], 0f)
    }

    // --- speech / 静音结束 / 最长句 ------------------------------------------

    @Test
    fun silenceEndsUtteranceOnlyAfterEndSilenceChunks() {
        val segmenter = startSpeech()
        // 19 个静音 chunk（608ms < 640ms）尚不结束
        repeat(19) {
            assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0f), 0f))
            assertTrue(segmenter.isInSpeech())
        }
        // 第 20 个静音 chunk 达到 640ms
        val outcome = segmenter.accept(chunk(0f), 0f)
        assertTrue("expected Utterance but was $outcome", outcome is SpaceVoiceSegmentOutcome.Utterance)
        val utterance = outcome as SpaceVoiceSegmentOutcome.Utterance
        assertFalse(segmenter.isInSpeech())
        // 5 个 speech 候选 + 20 个句尾静音
        assertEquals(25 * CHUNK_SAMPLES, utterance.samples.size)
        assertEquals(durationOfChunks(25), utterance.durationMs)
        assertEquals(800, utterance.durationMs)
    }

    @Test
    fun silenceCounterResetsWhenProbabilityRecovers() {
        val segmenter = startSpeech()
        repeat(19) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0f), 0f)) }
        // 概率等于 negThreshold（0.35）不算静音，静音计数清零
        assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0f), 0.35f))
        assertTrue(segmenter.isInSpeech())
        repeat(19) {
            assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0f), 0.34f))
            assertTrue(segmenter.isInSpeech())
        }
        val outcome = segmenter.accept(chunk(0f), 0.34f)
        assertTrue("expected Utterance but was $outcome", outcome is SpaceVoiceSegmentOutcome.Utterance)
        assertFalse(segmenter.isInSpeech())
        // 5 候选 + 19 静音 + 1 恢复 + 19 静音 + 1 静音结束 = 45 chunks
        assertEquals(45 * CHUNK_SAMPLES, (outcome as SpaceVoiceSegmentOutcome.Utterance).samples.size)
        assertEquals(durationOfChunks(45), outcome.durationMs)
    }

    @Test
    fun maxUtteranceLengthForcesUtterance() {
        val segmenter = SpaceVoiceSegmenter()
        val data = chunk(0.4f)
        var finished: SpaceVoiceSegmentOutcome.Utterance? = null
        // 共 375 个 chunk（12000ms）：前 5 个进入 speech，第 375 个强制输出
        for (i in 1..375) {
            val outcome = segmenter.accept(data, 0.9f)
            when (i) {
                5 -> assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, outcome)
                375 -> {
                    assertTrue("chunk 375 should finish utterance but was $outcome", outcome is SpaceVoiceSegmentOutcome.Utterance)
                    finished = outcome as SpaceVoiceSegmentOutcome.Utterance
                }
                else -> assertEquals("chunk $i", SpaceVoiceSegmentOutcome.None, outcome)
            }
        }
        val result = finished!!
        assertEquals(375 * CHUNK_SAMPLES, result.samples.size)
        assertEquals(durationOfChunks(375), result.durationMs)
        assertEquals(12000, result.durationMs)
        assertFalse(segmenter.isInSpeech())

        // 强制输出后回到 idle，可重新触发
        val restarted = startSpeech(segmenter)
        assertTrue(restarted.isInSpeech())
    }

    // --- BARGE_IN -----------------------------------------------------------

    @Test
    fun bargeInRequiresHigherSpeechThreshold() {
        val normal = SpaceVoiceSegmenter()
        val normalOutcomes = feed(normal, 5, 0.6f)
        assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, normalOutcomes.last())

        // 0.6 < 0.75：BARGE_IN 不触发
        val bargeIn = SpaceVoiceSegmenter(SpaceVoiceSegmenter.BARGE_IN)
        repeat(12) { assertEquals(SpaceVoiceSegmentOutcome.None, bargeIn.accept(chunk(0.5f), 0.6f)) }
        assertFalse(bargeIn.isInSpeech())

        // 0.75 恰好达到阈值，但需要 320ms = 10 个连续 chunk
        val atThreshold = SpaceVoiceSegmenter(SpaceVoiceSegmenter.BARGE_IN)
        repeat(9) { assertEquals(SpaceVoiceSegmentOutcome.None, atThreshold.accept(chunk(0.5f), 0.75f)) }
        assertFalse(atThreshold.isInSpeech())
        assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, atThreshold.accept(chunk(0.5f), 0.75f))
        assertTrue(atThreshold.isInSpeech())
    }

    @Test
    fun bargeInSilenceThresholdIsHigherAndEndSilenceIsSlower() {
        val bargeIn = startSpeech(
            segmenter = SpaceVoiceSegmenter(SpaceVoiceSegmenter.BARGE_IN),
            requiredChunks = 10,
            probability = 0.8f,
        )
        // 0.5 在 BARGE_IN 里低于 negThreshold=0.55，算静音；需要 ceil(700/32)=22 个静音 chunk
        repeat(21) {
            assertEquals(SpaceVoiceSegmentOutcome.None, bargeIn.accept(chunk(0f), 0.5f))
            assertTrue(bargeIn.isInSpeech())
        }
        val outcome = bargeIn.accept(chunk(0f), 0.5f)
        assertTrue("expected Utterance but was $outcome", outcome is SpaceVoiceSegmentOutcome.Utterance)
        val utterance = outcome as SpaceVoiceSegmentOutcome.Utterance
        assertFalse(bargeIn.isInSpeech())
        assertEquals(32 * CHUNK_SAMPLES, utterance.samples.size)
        assertEquals(durationOfChunks(32), utterance.durationMs)
        assertEquals(1024, utterance.durationMs)

        // 对比 NORMAL：0.5 不低于 negThreshold=0.35，不算静音，30 个 chunk 后仍在 speech
        val normal = startSpeech(probability = 0.8f)
        repeat(30) {
            assertEquals(SpaceVoiceSegmentOutcome.None, normal.accept(chunk(0f), 0.5f))
            assertTrue(normal.isInSpeech())
        }
    }

    @Test
    fun bargeInMaxUtteranceIsEightSeconds() {
        val bargeIn = SpaceVoiceSegmenter(SpaceVoiceSegmenter.BARGE_IN)
        val data = chunk(0.3f)
        var finished: SpaceVoiceSegmentOutcome.Utterance? = null
        // 10 个候选 + 240 个 speech chunk = 250 chunks = 8000ms
        for (i in 1..250) {
            val outcome = bargeIn.accept(data, 0.8f)
            when (i) {
                10 -> assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, outcome)
                250 -> {
                    assertTrue("chunk 250 should finish utterance but was $outcome", outcome is SpaceVoiceSegmentOutcome.Utterance)
                    finished = outcome as SpaceVoiceSegmentOutcome.Utterance
                }
                else -> assertEquals("chunk $i", SpaceVoiceSegmentOutcome.None, outcome)
            }
        }
        val result = finished!!
        assertEquals(250 * CHUNK_SAMPLES, result.samples.size)
        assertEquals(durationOfChunks(250), result.durationMs)
        assertEquals(8000, result.durationMs)
        assertFalse(bargeIn.isInSpeech())
    }

    // --- reset / 鲁棒性 ------------------------------------------------------

    @Test
    fun resetClearsCandidatesPreRollAndSpeech() {
        val segmenter = SpaceVoiceSegmenter()
        // 预卷 3 个 + 候选 3 个后 reset
        repeat(3) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(7f), 0f)) }
        repeat(3) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(8f), 0.9f)) }
        segmenter.reset()
        assertFalse(segmenter.isInSpeech())

        // reset 清空候选：再喂 4 个不够，第 5 个才触发
        repeat(4) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0.5f), 0.9f)) }
        assertFalse(segmenter.isInSpeech())
        assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, segmenter.accept(chunk(0.5f), 0.9f))

        // 进入 speech 后 reset：直接回到 idle，不产生 Utterance
        segmenter.reset()
        assertFalse(segmenter.isInSpeech())
        // 旧预卷和旧候选不应残留到新句子
        repeat(4) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0.5f), 0.9f)) }
        assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, segmenter.accept(chunk(0.5f), 0.9f))
        val utterance = finishWithSilence(segmenter, 20)
        assertEquals(25 * CHUNK_SAMPLES, utterance.samples.size)
        assertEquals(0.5f, utterance.samples[0], 0f)
    }

    @Test
    fun nonFiniteProbabilityIsTreatedAsZero() {
        val segmenter = SpaceVoiceSegmenter()
        repeat(5) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(1f), Float.NaN)) }
        assertFalse(segmenter.isInSpeech())
        repeat(5) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(1f), Float.POSITIVE_INFINITY)) }
        assertFalse(segmenter.isInSpeech())
        repeat(5) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(1f), Float.NEGATIVE_INFINITY)) }
        assertFalse(segmenter.isInSpeech())

        // 非有限概率也会中断候选累计
        repeat(4) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(1f), 0.9f)) }
        assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(1f), Float.NaN))
        repeat(4) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(1f), 0.9f)) }
        assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, segmenter.accept(chunk(1f), 0.9f))

        // speech 中 NaN 视为静音
        repeat(19) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(chunk(0f), Float.NaN)) }
        val outcome = segmenter.accept(chunk(0f), Float.NaN)
        assertTrue("expected Utterance but was $outcome", outcome is SpaceVoiceSegmentOutcome.Utterance)
        assertFalse(segmenter.isInSpeech())
    }

    @Test
    fun samplesAreCopiedAndNotMutatedByCaller() {
        val segmenter = SpaceVoiceSegmenter()
        val shared = FloatArray(CHUNK_SAMPLES) { 1f }
        repeat(4) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(shared, 0.9f)) }
        assertEquals(SpaceVoiceSegmentOutcome.SpeechStarted, segmenter.accept(shared, 0.9f))

        // 调用方复用并篡改数组
        shared.fill(9f)
        val silence = FloatArray(CHUNK_SAMPLES) { 2f }
        repeat(19) { assertEquals(SpaceVoiceSegmentOutcome.None, segmenter.accept(silence, 0f)) }
        val outcome = segmenter.accept(silence, 0f)
        assertTrue("expected Utterance but was $outcome", outcome is SpaceVoiceSegmentOutcome.Utterance)
        val utterance = outcome as SpaceVoiceSegmentOutcome.Utterance
        assertEquals(25 * CHUNK_SAMPLES, utterance.samples.size)
        for (i in 0 until 5 * CHUNK_SAMPLES) {
            assertEquals("speech sample $i", 1f, utterance.samples[i], 0f)
        }
        for (i in 5 * CHUNK_SAMPLES until utterance.samples.size) {
            assertEquals("silence sample $i", 2f, utterance.samples[i], 0f)
        }
    }

    // --- SpaceVoiceWav ------------------------------------------------------

    @Test
    fun wavHeaderMatchesRiffWavePcm16Layout() {
        val wav = SpaceVoiceWav.encodePcm16(floatArrayOf(0f), 16000)
        assertEquals(46, wav.size)
        assertEquals("RIFF", ascii(wav, 0, 4))
        assertEquals(38, readIntLE(wav, 4))
        assertEquals("WAVE", ascii(wav, 8, 4))
        assertEquals("fmt ", ascii(wav, 12, 4))
        assertEquals(16, readIntLE(wav, 16))
        assertEquals(1, readShortLE(wav, 20))
        assertEquals(1, readShortLE(wav, 22))
        assertEquals(16000, readIntLE(wav, 24))
        assertEquals(32000, readIntLE(wav, 28))
        assertEquals(2, readShortLE(wav, 32))
        assertEquals(16, readShortLE(wav, 34))
        assertEquals("data", ascii(wav, 36, 4))
        assertEquals(2, readIntLE(wav, 40))
        assertEquals(0, readShortLE(wav, 44))
    }

    @Test
    fun wavEncodeHandlesEmptyInputAndCustomSampleRate() {
        val empty = SpaceVoiceWav.encodePcm16(FloatArray(0))
        assertEquals(44, empty.size)
        assertEquals(36, readIntLE(empty, 4))
        assertEquals(16000, readIntLE(empty, 24))
        assertEquals(0, readIntLE(empty, 40))

        val wav = SpaceVoiceWav.encodePcm16(FloatArray(512) { 0.25f }, 8000)
        assertEquals(44 + 512 * 2, wav.size)
        assertEquals(36 + 512 * 2, readIntLE(wav, 4))
        assertEquals(8000, readIntLE(wav, 24))
        assertEquals(16000, readIntLE(wav, 28))
        assertEquals(512 * 2, readIntLE(wav, 40))
    }

    @Test
    fun wavPcm16ClampsAndMapsNegativeFullScaleToMinShort() {
        val samples = floatArrayOf(-1f, 0f, 1f, 2f, -2f, 0.5f, -0.5f, Float.NaN)
        val wav = SpaceVoiceWav.encodePcm16(samples, 16000)
        assertEquals(44 + samples.size * 2, wav.size)
        val values = IntArray(samples.size) { i -> readShortLE(wav, 44 + i * 2) }
        assertArrayEquals(
            intArrayOf(-32768, 0, 32767, 32767, -32768, 16384, -16384, 0),
            values,
        )
        // 小端字节：-32768 = 0x8000 -> 00 80；32767 = 0x7FFF -> FF 7F
        assertEquals(0x00, wav[44].toInt() and 0xFF)
        assertEquals(0x80, wav[45].toInt() and 0xFF)
        assertEquals(0xFF, wav[48].toInt() and 0xFF)
        assertEquals(0x7F, wav[49].toInt() and 0xFF)
    }

    @Test
    fun rmsReturnsZeroForSilenceAndEmptyRange() {
        assertEquals(0f, SpaceVoiceWav.rms(FloatArray(0), 0, 0), 0f)
        assertEquals(0f, SpaceVoiceWav.rms(FloatArray(512), 0, 512), 0f)
        assertEquals(0f, SpaceVoiceWav.rms(FloatArray(512) { 1f }, 100, 100), 0f)
        // 越界范围不抛异常
        assertEquals(0f, SpaceVoiceWav.rms(FloatArray(16), 20, 30), 0f)
        assertEquals(0f, SpaceVoiceWav.rms(FloatArray(16), -5, 0), 0f)
    }

    @Test
    fun rmsMeasuresAmplitudeAndClampsToOne() {
        assertEquals(1f, SpaceVoiceWav.rms(FloatArray(512) { 1f }, 0, 512), 1e-5f)
        assertEquals(1f, SpaceVoiceWav.rms(FloatArray(512) { -1f }, 0, 512), 1e-5f)
        assertEquals(1f, SpaceVoiceWav.rms(FloatArray(512) { if (it % 2 == 0) 1f else -1f }, 0, 512), 1e-5f)
        assertEquals(0.5f, SpaceVoiceWav.rms(FloatArray(512) { 0.5f }, 0, 512), 1e-5f)
        assertEquals(1f, SpaceVoiceWav.rms(FloatArray(64) { 2f }, 0, 64), 1e-5f)

        val samples = floatArrayOf(0f, 0f, 0.6f, -0.8f, 1f, 1f)
        val subExpected = sqrt((0.36 + 0.64) / 2.0).toFloat()
        assertEquals(subExpected, SpaceVoiceWav.rms(samples, 2, 4), 1e-5f)
        val fullExpected = sqrt((0.36 + 0.64 + 1.0 + 1.0) / 6.0).toFloat()
        assertEquals(fullExpected, SpaceVoiceWav.rms(samples, 0, samples.size), 1e-5f)
        // NaN 按 0 处理，不污染结果
        assertEquals(0f, SpaceVoiceWav.rms(floatArrayOf(Float.NaN, Float.NaN), 0, 2), 0f)
    }
}
