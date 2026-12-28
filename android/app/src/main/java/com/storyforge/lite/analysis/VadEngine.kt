package com.storyforge.lite.analysis

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import com.storyforge.lite.data.StoryForgePaths
import java.io.BufferedInputStream
import java.io.Closeable
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.nio.FloatBuffer
import java.nio.LongBuffer
import kotlin.math.max
import kotlin.math.min

/** Pure VAD post-processing that mirrors PC storyforge/vad.py (testable on the JVM). */
object VadAlgorithms {
    fun rangesFromProbabilities(
        probs: List<Float>,
        chunkMs: Int = AnalysisConfig.VAD_CHUNK_MS,
        threshold: Double = AnalysisConfig.VAD_THRESHOLD,
        negThreshold: Double = AnalysisConfig.VAD_NEG_THRESHOLD,
        minSpeechMs: Int = AnalysisConfig.VAD_MIN_SPEECH_MS,
        minSilenceMs: Int = AnalysisConfig.VAD_MIN_SILENCE_MS,
        padMs: Int = AnalysisConfig.VAD_SPEECH_PAD_MS,
        lower: Int = 0,
        upper: Int,
    ): List<TimeSpan> {
        val ranges = ArrayList<IntArray>()
        var triggered = false
        var candidateStart = -1
        var speechStart = -1
        var silenceStart = -1
        var lastActive = -1
        for ((index, value) in probs.withIndex()) {
            val probability = value.toDouble()
            if (!triggered) {
                if (probability >= threshold) {
                    if (candidateStart < 0) candidateStart = index
                    if ((index - candidateStart + 1) * chunkMs >= minSpeechMs) {
                        triggered = true
                        speechStart = candidateStart
                        silenceStart = -1
                        lastActive = index
                    }
                } else {
                    candidateStart = -1
                }
                continue
            }
            if (probability >= negThreshold) {
                lastActive = index
                silenceStart = -1
            } else if (silenceStart < 0) {
                silenceStart = index
            }
            if (silenceStart >= 0 && (index - silenceStart + 1) * chunkMs >= minSilenceMs) {
                ranges.add(intArrayOf(speechStart, silenceStart))
                triggered = false
                candidateStart = -1
                speechStart = -1
                silenceStart = -1
                lastActive = -1
            }
        }
        if (triggered && speechStart >= 0) {
            val end = (if (lastActive >= 0) lastActive else speechStart) + 1
            ranges.add(intArrayOf(speechStart, end))
        }

        val merged = ArrayList<IntArray>()
        for (range in ranges.sortedBy { it[0] }) {
            if (merged.isNotEmpty() && range[0] * chunkMs - merged.last()[1] * chunkMs <= minSilenceMs) {
                merged.last()[1] = max(merged.last()[1], range[1])
            } else {
                merged.add(intArrayOf(range[0], range[1]))
            }
        }
        val filtered = merged.filter { (it[1] - it[0]) * chunkMs >= minSpeechMs }
        val padded = ArrayList<TimeSpan>()
        for (range in filtered) {
            val start = max(lower, lower + range[0] * chunkMs - padMs)
            val end = min(upper, lower + range[1] * chunkMs + padMs)
            if (end > start) padded.add(TimeSpan(start, end))
        }
        padded.sortBy { it.startMs }
        val combined = ArrayList<TimeSpan>()
        for (span in padded) {
            if (combined.isNotEmpty() && span.startMs <= combined.last().endMs) {
                val last = combined.removeAt(combined.size - 1)
                combined.add(TimeSpan(last.startMs, max(last.endMs, span.endMs)))
            } else {
                combined.add(span)
            }
        }
        return combined
    }
}

/** Silero VAD via ONNX Runtime Android (same 512-sample/32ms contract as the PC engine). */
class SileroVadEngine(private val context: Context, private val paths: StoryForgePaths) {
    fun detect(wavFile: File): List<TimeSpan> {
        val modelFile = ensureModel()
        val env = OrtEnvironment.getEnvironment()
        val options = OrtSession.SessionOptions()
        var session: OrtSession? = null
        try {
            options.setIntraOpNumThreads(1)
            options.setInterOpNumThreads(1)
            options.setOptimizationLevel(OrtSession.SessionOptions.OptLevel.BASIC_OPT)
            val created = env.createSession(modelFile.absolutePath, options)
            session = created
            val srShape = (created.inputInfo["sr"]?.info as? ai.onnxruntime.TensorInfo)?.shape
            val state = FloatArray(2 * 128)
            val prevContext = FloatArray(AnalysisConfig.VAD_CONTEXT_SAMPLES)
            val probs = ArrayList<Float>()
            var realSamples = 0L
            val chunk = FloatArray(AnalysisConfig.VAD_CHUNK_SAMPLES)
            val input = FloatArray(AnalysisConfig.VAD_CONTEXT_SAMPLES + AnalysisConfig.VAD_CHUNK_SAMPLES)
            val outputNames = created.outputNames
            WavReader(wavFile).use { reader ->
                while (true) {
                    val read = reader.readSamples(chunk, AnalysisConfig.VAD_CHUNK_SAMPLES)
                    if (read <= 0) break
                    realSamples += read
                    for (index in read until AnalysisConfig.VAD_CHUNK_SAMPLES) chunk[index] = 0f
                    System.arraycopy(prevContext, 0, input, 0, AnalysisConfig.VAD_CONTEXT_SAMPLES)
                    System.arraycopy(chunk, 0, input, AnalysisConfig.VAD_CONTEXT_SAMPLES, AnalysisConfig.VAD_CHUNK_SAMPLES)
                    val inputTensor = OnnxTensor.createTensor(env, FloatBuffer.wrap(input), longArrayOf(1, input.size.toLong()))
                    val stateTensor = OnnxTensor.createTensor(env, FloatBuffer.wrap(state), longArrayOf(2, 1, 128))
                    val srTensor = if (srShape == null || srShape.isEmpty()) {
                        OnnxTensor.createTensor(env, LongBuffer.wrap(longArrayOf(16000L)), longArrayOf())
                    } else {
                        OnnxTensor.createTensor(env, LongBuffer.wrap(longArrayOf(16000L)), longArrayOf(1))
                    }
                    try {
                        created.run(
                            mapOf("input" to inputTensor, "state" to stateTensor, "sr" to srTensor),
                            outputNames,
                        ).use { result ->
                            val output = result.get(0) as OnnxTensor
                            val buffer = output.floatBuffer
                            if (buffer.hasRemaining()) probs.add(buffer.get(0))
                            val nextState = result.get(1) as OnnxTensor
                            nextState.floatBuffer.get(state, 0, state.size)
                        }
                    } finally {
                        inputTensor.close()
                        stateTensor.close()
                        srTensor.close()
                    }
                    System.arraycopy(chunk, AnalysisConfig.VAD_CHUNK_SAMPLES - AnalysisConfig.VAD_CONTEXT_SAMPLES, prevContext, 0, AnalysisConfig.VAD_CONTEXT_SAMPLES)
                    if (read < AnalysisConfig.VAD_CHUNK_SAMPLES) break
                }
                if (probs.isEmpty() || realSamples < AnalysisConfig.VAD_CHUNK_SAMPLES) return emptyList()
                return VadAlgorithms.rangesFromProbabilities(probs, upper = reader.durationMs)
            }
        } finally {
            runCatching { session?.close() }
            runCatching { options.close() }
        }
    }

    private fun ensureModel(): File {
        val target = File(paths.dataDir, "models/silero_vad.onnx")
        if (target.isFile && target.length() > 1_000_000L) return target
        target.parentFile?.mkdirs()
        val temp = File(target.parentFile, target.name + ".tmp")
        try {
            context.assets.open("models/silero_vad.onnx").use { input ->
                FileOutputStream(temp).use { output ->
                    input.copyTo(output)
                    output.flush()
                    output.fd.sync()
                }
            }
            if (target.exists()) target.delete()
            if (!temp.renameTo(target)) {
                temp.copyTo(target, overwrite = true)
                temp.delete()
            }
        } finally {
            if (temp.exists()) temp.delete()
        }
        return target
    }

    private class WavReader(file: File) : Closeable {
        private val input = BufferedInputStream(FileInputStream(file), 64 * 1024)
        private var remaining = 0L
        val durationMs: Int

        init {
            val riff = ByteArray(12)
            readFully(riff, 12)
            require(String(riff, 0, 4, Charsets.US_ASCII) == "RIFF" && String(riff, 8, 4, Charsets.US_ASCII) == "WAVE") { "Silero VAD requires a WAV file" }
            var channels = 0
            var rate = 0
            var bits = 0
            var dataSize = 0L
            while (true) {
                val header = ByteArray(8)
                val got = readUpTo(header, 8)
                if (got < 8) break
                val id = String(header, 0, 4, Charsets.US_ASCII)
                val size = leInt(header, 4).toLong() and 0xffffffffL
                if (id == "fmt ") {
                    val fmt = ByteArray(size.toInt().coerceAtMost(64))
                    readFully(fmt, fmt.size)
                    if (size > fmt.size) skip(size - fmt.size)
                    channels = leShort(fmt, 2)
                    rate = leInt(fmt, 4)
                    bits = leShort(fmt, 14)
                } else if (id == "data") {
                    dataSize = size
                    break
                } else {
                    skip(size + (size and 1L))
                }
            }
            require(channels == 1 && bits == 16 && rate == 16000) { "Silero VAD requires mono 16-bit 16 kHz WAV" }
            remaining = if (dataSize > 0) dataSize else Long.MAX_VALUE
            durationMs = if (dataSize > 0) (dataSize / 2L * 1000L / 16000L).toInt() else 0
        }

        fun readSamples(dst: FloatArray, maxCount: Int): Int {
            val bytes = ByteArray(maxCount * 2)
            val want = minOf(bytes.size.toLong(), remaining).toInt()
            if (want < 2) return 0
            val got = readUpTo(bytes, want)
            remaining -= got
            val samples = got / 2
            for (index in 0 until samples) {
                val raw = (bytes[index * 2].toInt() and 0xff) or (bytes[index * 2 + 1].toInt() shl 8)
                dst[index] = raw.toShort() / 32768f
            }
            return samples
        }

        private fun readUpTo(buffer: ByteArray, count: Int): Int {
            var total = 0
            while (total < count) {
                val read = input.read(buffer, total, count - total)
                if (read < 0) break
                total += read
            }
            return total
        }

        private fun readFully(buffer: ByteArray, count: Int) {
            val got = readUpTo(buffer, count)
            require(got == count) { "WAV 文件不完整" }
        }

        private fun skip(count: Long) {
            var left = count
            while (left > 0) {
                val skipped = input.skip(left)
                if (skipped <= 0) {
                    if (input.read() < 0) break
                    left -= 1
                } else {
                    left -= skipped
                }
            }
        }

        private fun leInt(buffer: ByteArray, offset: Int): Int =
            (buffer[offset].toInt() and 0xff) or
                ((buffer[offset + 1].toInt() and 0xff) shl 8) or
                ((buffer[offset + 2].toInt() and 0xff) shl 16) or
                ((buffer[offset + 3].toInt() and 0xff) shl 24)

        private fun leShort(buffer: ByteArray, offset: Int): Int =
            (buffer[offset].toInt() and 0xff) or ((buffer[offset + 1].toInt() and 0xff) shl 8)

        override fun close() {
            runCatching { input.close() }
        }
    }
}
